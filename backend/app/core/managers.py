"""Sonarr and Radarr v3. Only opted-in replacements can submit a manager-selected release."""
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException
import httpx

from app.config import get_settings
from app.core.plex_settings import absolute_path


def endpoint(service):
    configured = getattr(get_settings(), service + "_url").strip().rstrip("/")
    try:
        parsed = urlsplit(configured)
        if (parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment or "\\" in configured
                or any(ord(c) < 33 for c in configured) or parsed.port == 0):
            return None
    except ValueError:
        return None
    return configured


def binding(base):
    return sha256(base.encode()).hexdigest()


class Manager:
    def __init__(self, service, base, token):
        self.service = service
        self.base = base
        self.key = token

    async def get(self, route, **params):
        return await self._request("GET", route, params)

    async def request_release(self, indexer_id, guid):
        # Only a reference to a manager-cached result. Never supply URLs, override flags or a client.
        return await self._request("POST", "release", {}, {"indexerId": positive(indexer_id), "guid": guid})

    async def _request(self, method, route, params, body=None):
        try:
            async with asyncio.timeout(45), httpx.AsyncClient(timeout=40 if route == "release" else 10, trust_env=False,
                    follow_redirects=False, headers={"X-Api-Key": self.key, "Accept": "application/json"}) as client:
                async with client.stream(method, self.base + "/api/v3/" + route, params=params, json=body) as response:
                    if response.status_code != 200:
                        raise ValueError
                    content = bytearray()
                    async for block in response.aiter_bytes(65536):
                        if len(content) + len(block) > 32 * 1024 * 1024:
                            raise ValueError
                        content.extend(block)
                    return json.loads(content)
        except (httpx.HTTPError, ValueError, TypeError, TimeoutError, OSError, UnicodeError):
            raise HTTPException(502, "Manager unavailable. Check the configured URL, API key and server access.") from None

    async def verify(self):
        status = await self.get("system/status")
        if not isinstance(status, dict) or str(status.get("appName", "")).lower() != self.service:
            raise HTTPException(502, "The configured service did not identify itself as the expected manager.")

    async def title(self, link, root, folder, paths):
        television = self.service == "sonarr"
        route = "series" if television else "movie"
        field = "tvdbId" if television else "tmdbId"
        try:
            # Exact mapped paths establish the first association. Afterwards
            # the stable provider ID and external ID must still agree.
            if link:
                title = await self.get(route + "/" + str(link.remote_id))
                if (title["id"] != link.remote_id or link.external_id and title.get(field) != link.external_id):
                    raise HTTPException(409, "The managed identity changed. Review the server and folder mapping.")
            else:
                titles = await self.get(route)
                matches = []
                for item in titles:
                    if not item.get("path"):
                        continue
                    directory = mapped_path(item["path"], root, folder)
                    if directory and any(path.is_relative_to(directory) for path in paths):
                        matches.append(item)
                if len(matches) != 1:
                    raise HTTPException(409, "No unique managed folder matched. Check the library root in Settings.")
                title = matches[0]
            remote_id = positive(title["id"])
            external = positive(title[field]) if title.get(field) else None
            directory = mapped_path(title["path"], root, folder)
            if not directory or not any(path.is_relative_to(directory) for path in paths):
                raise HTTPException(409, "This managed folder no longer matches the title.")
            param = "seriesId" if television else "movieId"
            files = await self.get("episodefile" if television else "moviefile", **{param: remote_id})
            matches = {}
            used = set()
            for row in files:
                if row.get(param) != remote_id:
                    continue
                path = mapped_path(row.get("path") or title["path"].rstrip("/\\") + "/" + row["relativePath"], root, folder)
                if path not in paths or not path.is_relative_to(directory):
                    continue
                file_id = positive(row["id"])
                if file_id in matches or path in used:
                    raise HTTPException(409, "Conflicting managed file IDs. Check the provider library.")
                if not television and title.get("movieFileId") and title["movieFileId"] != file_id:
                    continue
                quality = ((row.get("quality") or {}).get("quality") or {}).get("name")
                matches[file_id] = dict(manager_file_id=file_id, path=str(path),
                                        quality=str(quality or "Unknown")[:100], episodes=[])
                used.add(path)
            if not matches:
                raise HTTPException(409, "No managed files matched exactly. Check your path mapping and rescan.")
            snapshot = dict(files=list(matches.values()))
            if television:
                episodes = await self.get("episode", seriesId=remote_id)
                expected, missing = 0, []
                now = datetime.now(timezone.utc)
                for ep in episodes:
                    if ep.get("seriesId") != remote_id:
                        continue
                    label = f"S{int(ep['seasonNumber']):02}E{int(ep['episodeNumber']):02}"
                    if ep.get("episodeFileId") in matches:
                        matches[ep["episodeFileId"]]["episodes"].append(label)
                    air = ep.get("airDateUtc")
                    if not ep.get("monitored") or not air or datetime.fromisoformat(air.replace("Z", "+00:00")) > now:
                        continue
                    expected += 1
                    if not ep.get("hasFile") and not ep.get("episodeFileId"):
                        missing.append(label)
                snapshot.update(expected=expected, missing=sorted(missing))
            return remote_id, external, snapshot
        except (TypeError, ValueError, AttributeError, KeyError, OverflowError):
            raise HTTPException(502, "The manager returned incomplete identity or episode information.") from None


def positive(value):
    if type(value) is not int or not 0 < value < 2**31:
        raise ValueError
    return value


def mapped_path(value, root, folder):
    try:
        path = absolute_path(value)
    except (AttributeError, ValueError):
        return None
    if path == root:
        return Path(folder)
    if not path.startswith(root + "/"):
        return None
    suffix = path[len(root) + 1:]
    if ":" in suffix:
        return None
    return Path(folder).joinpath(*suffix.split("/"))
