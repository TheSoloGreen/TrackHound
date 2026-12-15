"""Exercise read-only provider APIs with disposable credentials and no network access."""
import httpx
import pytest
from sqlalchemy import select

from app.api import managers
from app.api.auth import get_current_user
from app.config import get_settings
from app.core import managers as provider
from app.models.entities import ManagerConnection, Show, ScanLocation, MediaFile, InstanceSettings
from test_jobs import database, queue, execute_next, enqueue_scan

KEY = "syntheticmanagerkey"
URL = "/api/settings/managers"


def mock_api(monkeypatch, service, requests):
    television = service == "sonarr"
    endpoint = "http://manager.invalid/prefix"
    monkeypatch.setattr(get_settings(), service + "_url", endpoint)
    def route(request):
        requests.append(request)
        assert request.method == "GET" and request.headers["X-Api-Key"] == KEY
        assert KEY not in str(request.url)
        assert str(request.url).startswith(endpoint + "/api/v3/")
        path = request.url.path.split("v3/")[-1]
        title = dict(id=42, tvdbId=91, tmdbId=90, movieFileId=3, path="/library/Title")
        if path == "system/status":
            data = dict(appName=service.capitalize())
        elif path == "rootfolder":
            data = [dict(path="/library"), dict(path="/other")]
        elif path == ("series" if television else "movie"):
            data = [title, dict(id=93, path="/library/Title 2")]
        elif path == ("series/42" if television else "movie/42"):
            data = title
        else:
            assert request.url.params["seriesId" if television else "movieId"] == "42"
            if path == "episode":
                ep = dict(seriesId=42, seasonNumber=1, monitored=True, airDateUtc="2021-01-01T00:00:00Z")
                data = [dict(ep, episodeNumber=1, hasFile=True, episodeFileId=3),
                        dict(ep, episodeNumber=2, hasFile=False), dict(ep, episodeNumber=3, monitored=False),
                        dict(ep, episodeNumber=4, airDateUtc="2999-01-01T00:00:00Z")]
            else:
                assert path == ("episodefile" if television else "moviefile")
                data = [dict(id=3, seriesId=42, movieId=42, relativePath="episode.mkv",
                             quality={"quality": {"name": "WEB-1080p"}})]
        return httpx.Response(200, json=data)
    monkeypatch.setattr(provider, "ManagerTransport", lambda **kw: httpx.MockTransport(route))


@pytest.mark.parametrize("service", ["sonarr", "radarr"])
@pytest.mark.asyncio
async def test_only_read_requests_bound_key_and_managed_file_evidence(queue, monkeypatch, service):
    queue.app.include_router(managers.router, prefix="/api/settings")
    folder = queue.source.parent / "Title"
    folder.mkdir()
    queue.source.rename(folder / "episode.mkv")
    if service == "sonarr":
        async with queue.sessions() as db:
            (await db.get(ScanLocation, queue.location.id)).media_type = "tv"
            await db.commit()
    await enqueue_scan(queue)
    await execute_next(queue)
    async with queue.sessions() as db:
        title_id = await db.scalar(select(Show.id))
        file_id = await db.scalar(select(MediaFile.id))
    requests = []
    mock_api(monkeypatch, service, requests)
    config = dict(api_key=KEY, root="/library", location_id=queue.location.id)
    url = URL + "/" + service
    assert (await queue.client.put(url, json=dict(config, location_id=404))).status_code == 404
    assert not requests
    saved = await queue.client.put(url, json=config)
    assert saved.status_code == 200 and KEY not in saved.text
    async with queue.sessions() as db:
        credential = (await db.scalar(select(ManagerConnection))).credential
        assert credential.startswith("enc::") and KEY not in credential
    assert KEY not in (await queue.client.get(URL)).text
    show = URL + "/title/" + str(title_id)
    for _ in range(2):
        response = await queue.client.post(show + "/refresh")
        assert response.status_code == 200, response.text
    assert sum(r.url.path.endswith("/42") for r in requests) == 1
    context = (await queue.client.get(show)).json()
    assert context["remote_id"] == 42 and context["external_id"] == (91 if service == "sonarr" else 90)
    row, = context["files"]
    assert row["manager_file_id"] == 3 and row["file_id"] == file_id and row["quality"] == "WEB-1080p"
    if service == "sonarr":
        assert context["expected"] == 2 and context["missing"] == ["S01E02"] and row["episodes"] == ["S01E01"]
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert (await queue.client.get(show)).status_code == 404
    assert all(not section["connected"] for section in (await queue.client.get(URL)).json())
    queue.app.dependency_overrides[get_current_user] = lambda: queue.user
    monkeypatch.setattr(get_settings(), service + "_url", "http://changed.invalid")
    previous = len(requests)
    assert (await queue.client.post(show + "/refresh")).status_code == 409
    assert len(requests) == previous
    assert (await queue.client.delete(url)).status_code == 200
    assert (await queue.client.get(show)).json() is None


@pytest.mark.asyncio
async def test_manager_redirect_does_not_forward_credentials(queue, monkeypatch):
    requests = []
    def redirect(request):
        requests.append(request)
        return httpx.Response(302, headers={"location": "https://other.invalid"}, text=KEY)
    monkeypatch.setattr(get_settings(), "sonarr_url", "http://first.invalid")
    monkeypatch.setattr(provider, "ManagerTransport", lambda **kw: httpx.MockTransport(redirect))
    queue.app.include_router(managers.router, prefix="/api/settings")
    response = await queue.client.put(URL + "/sonarr",
        json=dict(api_key=KEY, root="/library", location_id=queue.location.id))
    assert len(requests) == 1 and response.status_code == 502
    assert KEY not in response.text and "first.invalid" not in response.text


@pytest.mark.asyncio
async def test_changing_title_type_replaces_only_its_previous_manager_link(queue, monkeypatch):
    queue.app.include_router(managers.router, prefix="/api/settings")
    folder = queue.source.parent / "Title"
    folder.mkdir()
    queue.source.rename(folder / "episode.mkv")
    await enqueue_scan(queue)
    await execute_next(queue)
    async with queue.sessions() as db:
        title_id = await db.scalar(select(Show.id))
    show = URL + "/title/" + str(title_id)
    config = dict(api_key=KEY, root="/library", location_id=queue.location.id)
    for service, category, external in (("radarr", "movie", 90), ("sonarr", "tv", 91)):
        async with queue.sessions() as db:
            (await db.get(Show, title_id)).base_media_type = category
            await db.commit()
        with monkeypatch.context() as scope:
            requests = []
            mock_api(scope, service, requests)
            assert (await queue.client.put(URL + "/" + service, json=config)).status_code == 200
            assert (await queue.client.get(show)).json() == {"service": service}
            assert (await queue.client.post(show + "/refresh")).status_code == 200
            assert (await queue.client.get(show)).json()["external_id"] == external
            assert not any(r.url.path.endswith("/42") for r in requests)


@pytest.mark.asyncio
@pytest.mark.parametrize("service", ["sonarr", "radarr"])
async def test_settings_managed_server_and_independent_folder_consent(queue, monkeypatch, service):
    queue.app.include_router(managers.router, prefix="/api/settings")
    async with queue.sessions() as db:
        db.add(InstanceSettings(id=1, owner_user_id=queue.user.id, auth_required=False))
        other = ScanLocation(user_id=queue.user.id, path=str(queue.source.parent.parent / "another"),
                             label="Second", media_type="movie")
        db.add(other)
        await db.commit()
    requests = []
    mock_api(monkeypatch, service, requests)
    monkeypatch.setattr(get_settings(), service + "_url", "")
    monkeypatch.setattr(get_settings(), "replacement_requests_enabled", False)
    base = URL + "/" + service
    server = dict(host="manager.invalid", port=80, ssl=False, url_base="/prefix")
    secret = dict(server, api_key=KEY)
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert (await queue.client.post(base + "/test", json=secret)).status_code == 403
    queue.app.dependency_overrides[get_current_user] = lambda: queue.user
    for host in ("169.254.169.254", "127.0.0.1", "user@host", "host:8888/path", "file:///tmp"):
        assert (await queue.client.post(base + "/test", json=dict(secret, host=host))).status_code == 400
    assert not requests
    response = await queue.client.post(base + "/test", json=secret)
    assert response.json() == {"roots": ["/library", "/other"]}
    assert not any(m["connected"] for m in (await queue.client.get(URL)).json())
    mappings = [dict(root="/library", location_id=queue.location.id), dict(root="/other", location_id=other.id)]
    config = dict(secret, name="My server", mappings=mappings)
    save = base + "/server"
    assert (await queue.client.put(save, json=config)).status_code == 200
    assert KEY not in (await queue.client.get(URL)).text
    count = len(requests)
    assert (await queue.client.post(base + "/test", json=dict(server, host="changed.invalid"))).status_code == 409
    assert len(requests) == count
    assert (await queue.client.post(base + "/test", json=server)).status_code == 200
    automation = base + "/replacements"
    params = {"location_id": other.id}
    assert (await queue.client.get(automation, params=params)).status_code == 403
    config.pop("api_key")
    config["allow_requests"] = True
    assert (await queue.client.put(save, json=config)).status_code == 200
    assert (await queue.client.get(automation)).status_code == 409
    preview = (await queue.client.get(automation, params=params)).json()
    approval = dict(enabled=True, confirmation=preview["confirmation"])
    assert (await queue.client.put(automation, params={"location_id":queue.location.id}, json=approval)).status_code == 409
    assert (await queue.client.put(automation, params=params, json=approval)).status_code == 200
    assert (await queue.client.put(save, json=dict(config, mappings=[mappings[0]]*2))).status_code == 400
    assert (await queue.client.put(save, json=dict(config, name="New name"))).status_code == 200
    saved = next(m for m in (await queue.client.get(URL)).json() if m["service"] == service)
    assert saved["name"] == "New name"
    assert [m["automated"] for m in saved["mappings"]] == [False, True]
    assert (await queue.client.put(save, json=dict(config, allow_requests=False))).status_code == 200
    assert (await queue.client.get(automation, params=params)).status_code == 403
    assert (await queue.client.delete(base)).status_code == 200
    assert not any(m["connected"] for m in (await queue.client.get(URL)).json())


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked", ["127.0.0.1", "::1", "169.254.1.1", "::ffff:127.0.0.1", None])
async def test_manager_pins_checked_address_and_preserves_tls_name(monkeypatch, blocked):
    import asyncio
    from fastapi import HTTPException
    calls = []
    async def answers(host, port, **kwargs):
        ips = ["10.1.2.3"] + ([blocked] if blocked else [])
        return [(None, None, None, None, (ip, port)) for ip in ips]
    async def send(self, request):
        calls.append((request.url.host, request.headers["host"], request.extensions["sni_hostname"]))
        return httpx.Response(200, json={"ok": True})
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", answers)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    client = provider.Manager("sonarr", "https://sonarr:8989", KEY)
    if blocked:
        with pytest.raises(HTTPException):
            await client.get("system/status")
        assert not calls
    else:
        assert await client.get("system/status") == {"ok": True}
        assert calls == [("10.1.2.3", "sonarr:8989", "sonarr")]
