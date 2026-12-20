"""Bounded, read-only audio excerpts. Never expose paths or FFmpeg diagnostics."""
import asyncio
import json
import os
import sys
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select

from app.core.instance import instance_settings
from app.core.verification import file_identity, require_unchanged
from app.models.entities import UserPreference
from app.models.schemas import MEDIA_ROOT

KEY = "audio_previews"
TIMEOUT = 25
_slots = asyncio.Semaphore(2)
_INPUT = ("-protocol_whitelist", "file", "-format_whitelist",
          "matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,avi,mpeg,mpegts,asf,flv,ogg")


async def policy(db, user_id):
    config = await instance_settings(db)
    if not config:
        return {"enabled": False, "can_manage": False}
    value = await db.scalar(select(UserPreference.value).where(
        UserPreference.user_id == config.owner_user_id, UserPreference.key == KEY))
    return {"enabled": value == "true", "can_manage": config.owner_user_id == user_id}


def checked_path(file, roots):
    path = Path(file.file_path)
    try:
        if (path.is_absolute() and path.is_relative_to(MEDIA_ROOT) and path.resolve(strict=True) == path
                and any(path.is_relative_to(Path(root)) for root in roots)):
            require_unchanged(file)
            return str(path)
    except (ValueError, OSError, RuntimeError):
        pass
    raise HTTPException(409, "Check the library folder and rescan this file.")


async def _run(*args, limit, **options):
    proc = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, **options)
    try:
        data = bytearray()
        while chunk := await proc.stdout.read(32768):
            data.extend(chunk)
            if len(data) > limit:
                raise ValueError("Output too large")
        if await proc.wait() or not data:
            raise ValueError("No playable audio")
        return bytes(data)
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.communicate()


async def _render(file, roots, index, start):
    path = await asyncio.to_thread(checked_path, file, roots)
    # Keep a single source open across probing and playback. In the Linux
    # container both children reopen that inode even if the path is replaced.
    with await asyncio.to_thread(open, path, "rb") as source:
        fd = source.fileno()
        if file_identity(os.fstat(fd)) != file.source_identity:
            raise HTTPException(409, "The file changed. Rescan before listening.")
        options = {}
        if sys.platform == "linux":
            path = f"/proc/self/fd/{fd}"
            options["pass_fds"] = (fd,)
        return await _convert(path, file, index, start, options)


async def _convert(path, file, index, start, options):
    info = await _run("ffprobe", "-v", "error", *_INPUT, "-select_streams", "a",
                      "-show_entries", "stream=index,channels", "-of", "json", path, limit=65536, **options)
    streams = json.loads(info).get("streams", [])
    tracks = sorted(file.audio_tracks, key=lambda t: t.track_index)
    if (len(streams) != len(tracks) or any(
            t.track_index != n or (t.channels and t.channels != streams[n].get("channels"))
            for n, t in enumerate(tracks))):
        raise HTTPException(409, "Audio tracks do not match the catalog. Rescan this file.")
    clip = await _run("ffmpeg", "-v", "error", "-nostdin", "-threads", "1",
                      "-ss", str(start), *_INPUT, "-i", path, "-map", f"0:a:{index}",
                      "-map_metadata", "-1", "-map_chapters", "-1", "-t", "15",
                      "-af", "aresample=async=1:first_pts=0",
                      "-ac", "2", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "128k",
                      "-f", "mp3", "pipe:1", limit=300000, **options)
    if len(clip) < 400:
        raise ValueError("Empty excerpt")
    return clip


async def excerpt(file, roots, index, start, request):
    if start and (not file.duration_ms or start * 1000 >= file.duration_ms):
        raise HTTPException(422, "Choose a position inside the file.")
    if _slots.locked():
        raise HTTPException(503, "Audio previews are busy. Try again shortly.")
    async with _slots:
        task = asyncio.create_task(_render(file, roots, index, start))
        try:
            async with asyncio.timeout(TIMEOUT):
                while not task.done():
                    if await request.is_disconnected():
                        raise HTTPException(499, "Playback cancelled.")
                    await asyncio.wait([task], timeout=0.25)
                return task.result()
        except TimeoutError as exc:
            raise HTTPException(504, "Audio preview timed out. Try another scene.") from exc
        except (OSError, ValueError) as exc:
            raise HTTPException(422, "Could not play this audio track. Try another scene.") from exc
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
