"""Listen to generated cues through the API without changing the catalog or file."""
import asyncio
from array import array
import shutil
import subprocess
import sys
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api import settings
from app.api.auth import get_current_user
from app.config import get_settings
from app.core import audio_preview, scanner
from app.models.entities import InstanceSettings, Job, MediaFile, ScanLocation
from test_jobs import database, queue
from test_verified_languages import scanned

POLICY = "/api/settings/audio-previews"
pytestmark = pytest.mark.asyncio


async def setup_preview(queue, monkeypatch):
    queue.app.include_router(settings.router, prefix="/api/settings")
    monkeypatch.setattr(audio_preview, "MEDIA_ROOT", queue.source.parent)
    async with queue.sessions() as db:
        db.add(InstanceSettings(id=1, owner_user_id=queue.user.id))
        await db.commit()
    file, selection = await scanned(queue)
    return file + "/tracks/", dict(start=0, expected_last_scanned=selection["expected_last_scanned"])


@pytest.mark.skipif(not all(shutil.which(s) for s in ("ffmpeg", "ffprobe")), reason="native tools")
async def test_access(queue, monkeypatch):
    base, body = await setup_preview(queue, monkeypatch)
    url = base + "0/sample"
    client = queue.client
    assert (await client.get(POLICY)).json() == {"enabled": False, "can_manage": True}
    assert (await client.post(url, json=body)).status_code == 403
    assert (await client.put(POLICY, json={"enabled": True})).is_success
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert (await client.put(POLICY, json={"enabled": False})).status_code == 403
    assert (await client.post(url, json=body)).status_code == 404
    queue.app.dependency_overrides.pop(get_current_user)
    assert (await client.post(base + "1/sample", json=body)).status_code == 404
    assert (await client.post(url, json=dict(body, start=-1))).status_code == 422
    assert (await client.post(url, json=dict(body, start=20))).status_code == 422
    assert (await client.post(url, json=dict(body, expected_last_scanned="2020-01-01T00:00:00"))).status_code == 409
    with monkeypatch.context() as changed:
        changed.setattr(audio_preview, "MEDIA_ROOT", queue.source.parent / "other")
        assert (await client.post(url, json=body)).status_code == 409
    with monkeypatch.context() as changed:
        probe = AsyncMock(return_value=b'{"streams":[]}')
        changed.setattr(audio_preview, "_run", probe)
        assert (await client.post(url, json=body)).status_code == 409
        assert probe.await_count == 1
    assert (await client.post(url, json=body)).status_code == 422  # invalid media
    async with queue.sessions() as db:
        loc = await db.get(ScanLocation, queue.location.id)
        loc.enabled = False
        await db.commit()
    assert (await client.post(url, json=body)).status_code == 409
    async with queue.sessions() as db:
        (await db.get(InstanceSettings, 1)).auth_required = True
        await db.commit()
    assert (await client.post(url, json=body)).status_code == 401


@pytest.mark.parametrize("disable_folder", [False, True])
async def test_disabling_while_rendering_withholds_clip(queue, monkeypatch, disable_folder):
    base, body = await setup_preview(queue, monkeypatch)
    await queue.client.put(POLICY, json={"enabled": True})

    async def render(*args):
        if disable_folder:
            async with queue.sessions() as db:
                (await db.get(ScanLocation, queue.location.id)).enabled = False
                await db.commit()
        else:
            response = await queue.client.put(POLICY, json={"enabled": False})
            assert response.is_success
        return b"private audio"

    monkeypatch.setattr(audio_preview, "excerpt", render)
    result = await queue.client.post(base + "0/sample", json=body)
    assert result.status_code == (409 if disable_folder else 403)
    assert b"private audio" not in result.content


@pytest.mark.skipif(sys.platform != "linux", reason="Linux container descriptor passing")
async def test_children_read_same_inode_during_replacement(queue, monkeypatch):
    base, body = await setup_preview(queue, monkeypatch)
    await queue.client.put(POLICY, json={"enabled": True})
    saved = queue.source.with_suffix(".original")
    original = queue.source.read_bytes()

    async def run(tool, *args, pass_fds, limit):
        from pathlib import Path
        path = Path(f"/proc/self/fd/{pass_fds[0]}")
        assert str(path) in args
        if tool == "ffprobe":
            queue.source.rename(saved)
            queue.source.write_bytes(b"new media")
            return b'{"streams":[{"index":0}]}'
        assert path.read_bytes() == original
        saved.replace(queue.source)
        return b"a" * 500

    monkeypatch.setattr(audio_preview, "_run", run)
    assert (await queue.client.post(base + "0/sample", json=body)).is_success


@pytest.mark.skipif(not all(shutil.which(s) for s in ("ffmpeg", "ffprobe")), reason="native tools")
async def test_audio_tracks(queue, monkeypatch):
    monkeypatch.setattr(get_settings(), "media_writes_enabled", True)
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", lambda *_: {
        "container": "Matroska", "duration_ms": 20000,
        "audio_tracks": [{"index": i, "language": lang, "channels": 1}
                         for i, lang in enumerate(("en", "ja"))]})
    subs = queue.source.with_suffix(".srt")
    subs.write_text("1\n00:00:01,000 --> 00:00:02,000\nTest\n")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=s=32x32:r=2:d=20",
                    "-f", "lavfi", "-i", "sine=440:d=20", "-itsoffset", "3", "-f", "lavfi", "-i", "sine=880:d=17",
                    "-i", str(subs), "-map", "0", "-map", "1", "-map", "3", "-map", "2",
                    "-c:a", "pcm_s16le", "-c:v", "mpeg4",
                    str(queue.source)], check=True)
    base, body = await setup_preview(queue, monkeypatch)
    client = queue.client
    await client.put(POLICY, json={"enabled": True})
    original = queue.source.read_bytes(), queue.source.stat().st_mtime_ns
    for index, start, duration in [(1, 0, 15), (1, 4, 15), (0, 18, 2)]:
        result = await client.post(base + str(index) + "/sample", json=dict(body, start=start))
        assert result.is_success, result.text
        assert result.headers["content-type"] == "audio/mpeg"
        assert "no-store" in result.headers["cache-control"]
        samples = array("h", subprocess.check_output(["ffmpeg", "-v", "error", "-i", "pipe:0",
            "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"], input=result.content))
        assert abs(len(samples) / 8000 - duration) < 0.15
        if start == 0:
            assert max(map(abs, samples[:22000])) < 10
        offset = 26000 if start == 0 else 2000
        cue = samples[offset:offset + 8000]
        assert abs(sum(a <= 0 < b for a, b in zip(cue, cue[1:])) - (index + 1) * 440) < 5
    assert (queue.source.read_bytes(), queue.source.stat().st_mtime_ns) == original
    async with queue.sessions() as db:
        assert not (await db.scalar(select(MediaFile))).language_reviews
        assert len((await db.scalars(select(Job))).all()) == 1
    queue.source.write_bytes(b"replaced")
    assert (await client.post(base + "0/sample", json=body)).status_code == 409
    await client.put(POLICY, json={"enabled": False})
    assert (await client.post(base + "0/sample", json=body)).status_code == 403


async def test_disconnect_releases_slot(monkeypatch):
    monkeypatch.setattr(audio_preview, "_render", lambda *_: asyncio.sleep(60))
    request = AsyncMock()
    request.is_disconnected.return_value = True
    with pytest.raises(HTTPException) as error:
        await audio_preview.excerpt(None, [], 0, 0, request)
    assert error.value.status_code == 499
    request.is_disconnected.return_value = False
    monkeypatch.setattr(audio_preview, "TIMEOUT", 0.02)
    with pytest.raises(HTTPException) as error:
        await audio_preview.excerpt(None, [], 0, 0, request)
    assert error.value.status_code == 504
    async with audio_preview._slots, audio_preview._slots:
        with pytest.raises(HTTPException) as error:
            await audio_preview.excerpt(None, [], 0, 0, request)
        assert error.value.status_code == 503
    monkeypatch.setattr(audio_preview, "TIMEOUT", 25)
    monkeypatch.setattr(audio_preview, "_render", AsyncMock(return_value=b"clip"))
    assert await audio_preview.excerpt(None, [], 0, 0, request) == b"clip"
