"""Language overrides do not write media. Physical tag changes use the edit journal."""
import shutil
import subprocess

import pytest
from sqlalchemy import select

from app.api.auth import get_current_user
from app.config import get_settings
from app.core import media_access, scanner
from app.models.entities import MediaFile
from test_jobs import database, queue, enqueue_scan, execute_next, REAL_ANALYZE


async def scanned(queue):
    await enqueue_scan(queue)
    scan = await execute_next(queue)
    assert scan.status == "completed", scan.error or scan.progress
    async with queue.sessions() as db:
        mf = await db.scalar(select(MediaFile))
        return f"/api/media/files/{mf.id}", dict(language="ja", previous=None, confirm=True,
                                                  expected_last_scanned=mf.last_scanned.isoformat())


@pytest.mark.asyncio
async def test_catalog_review_tracks_evidence_and_staleness(queue, monkeypatch):
    monkeypatch.setattr(get_settings(), "media_writes_enabled", False)
    file, selection = await scanned(queue)
    url = file + "/tracks/0"
    original = queue.source.read_bytes()
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert (await queue.client.put(url + "/verification", json=selection)).status_code == 404
    queue.app.dependency_overrides[get_current_user] = lambda: queue.user
    result = await queue.client.put(url + "/verification", json=selection)
    assert result.status_code == 200, result.text
    data = result.json()
    track = data["audio_tracks"][0]
    assert track["measured_language"] == "en" and track["verified_language"] == track["language"] == "ja"
    assert data["language_reviews"][0]["reviewer"] == queue.user.id
    assert data["dub_status"] == "missing"
    assert (await queue.client.put(url + "/verification", json=selection)).status_code == 409
    assert (await queue.client.get(url + "/tag-preview")).status_code == 403
    assert queue.source.read_bytes() == original
    clear = dict(selection, previous="ja", language=None)
    cleared = (await queue.client.put(url + "/verification", json=clear)).json()
    assert cleared["dub_status"] == "available" and cleared["language_reviews"][0]["status"] == "cleared"
    assert (await queue.client.put(url + "/verification", json=selection)).status_code == 200
    assert (await queue.client.post(file + "/rescan")).status_code == 202
    assert (await execute_next(queue)).status == "completed"
    assert (await queue.client.get(file)).json()["audio_tracks"][0]["verified_language"] == "ja"
    replacement = queue.source.with_suffix(".tmp")
    replacement.write_bytes(b"x" * len(original))
    replacement.replace(queue.source)
    assert (await queue.client.post(file + "/rescan")).status_code == 202
    assert (await execute_next(queue)).status == "completed"
    data = (await queue.client.get(file)).json()
    assert data["language_reviews"][-1]["status"] == "stale"
    assert data["audio_tracks"][0]["verified_language"] is None
    assert data["dub_status"] == "available"


@pytest.mark.asyncio
@pytest.mark.skipif(any(shutil.which(t) is None for t in ("ffmpeg", "mkvpropedit", "mkvmerge")), reason="native tools")
@pytest.mark.parametrize("language", ["ja", "uk", "cs"])
async def test_verified_tag_requires_preview_and_preserves_restorable_original(queue, monkeypatch, language):
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", REAL_ANALYZE)
    monkeypatch.setattr(media_access, "MEDIA_ROOT", queue.source.parent)
    monkeypatch.setattr(get_settings(), "media_writes_enabled", True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
                    "-t", "0.2", "-c:a", "pcm_s16le", "-metadata:s:a:0", "language=eng", str(queue.source)],
                   check=True, capture_output=True, timeout=30)
    original = queue.source.read_bytes()
    file, selection = await scanned(queue)
    selection["language"] = language
    url = file + "/tracks/0"
    assert (await queue.client.get(url + "/tag-preview")).status_code == 409
    assert (await queue.client.put(url + "/verification", json=selection)).status_code == 200
    plan = (await queue.client.get(url + "/tag-preview")).json()
    assert plan["previous"] == "eng" and plan["language"] == language
    assert queue.source.read_bytes() == original
    assert (await queue.client.post(url + "/tag", json=dict(confirm=True, key="0"*64))).status_code == 409
    assert (await queue.client.post(url + "/tag", json=dict(confirm=True, key=plan["key"]))).status_code == 202
    result = await execute_next(queue)
    assert result.status == "completed", result.error
    assert queue.source.with_suffix(".mkv.bak").read_bytes() == original
    assert REAL_ANALYZE(scanner.AudioAnalyzer(), str(queue.source))["audio_tracks"][0]["language"] == language
    edit = (await queue.client.get("/api/jobs/edits/history")).json()["items"][0]
    assert edit["kind"] == "language_tag" and edit["stage"] == "completed"
    url = f"/api/jobs/edits/{edit['id']}"
    key = (await queue.client.get(url + "/review")).json()["key"]
    assert (await queue.client.post(url + "/restore", json=dict(confirm=True, key=key))).status_code == 202
    assert (await execute_next(queue)).status == "completed"
    assert queue.source.read_bytes() == original


def test_legacy_codes_are_valid_metadata_but_word_like_codes_do_not_drive_title_inference():
    from app.core.analyzer import normalize_language, infer_language_from_title
    for code, expected in {"ukr": "uk", "cze": "cs", "ces": "cs", "gre": "el", "ell": "el",
                           "ice": "is", "isl": "is", "may": "ms"}.items():
        assert normalize_language(code) == expected
    assert infer_language_from_title("The ice may melt") is None


def test_tag_preview_refuses_to_invalidate_another_verified_track(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.core import language_edit

    caps = SimpleNamespace(set_default_audio=True, remove_audio_tracks=True)
    monkeypatch.setattr(language_edit, "get_media_edit_capabilities", lambda *_: caps)
    file = SimpleNamespace(file_path="fixture.mkv", language_reviews=[dict(status="active", index=1)])
    with pytest.raises(HTTPException, match="another verified track"):
        language_edit.preview(file, SimpleNamespace(track_index=0, verified_language="en"))


@pytest.mark.asyncio
async def test_listening_decision_can_correct_zxx_until_cleared(queue, monkeypatch):
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", lambda self, path: {"audio_tracks": [
        dict(index=0, language="ja", language_raw="jpn", is_default=True),
        dict(index=1, language=None, language_raw="zxx", is_default=False)]})
    file, decision = await scanned(queue)
    original = queue.source.read_bytes()
    url = file + "/tracks/1/verification"
    before = (await queue.client.get(file)).json()
    assert before["dub_status"] == "missing" and before["audio_tracks"][1]["role"] == "music"
    decision["language"] = "en"
    reviewed = (await queue.client.put(url, json=decision)).json()
    assert (await queue.client.post(file + "/rescan")).status_code == 202
    assert (await execute_next(queue)).status == "completed"
    refreshed = (await queue.client.get(file)).json()
    for data in (reviewed, refreshed):
        assert data["dub_status"] == "available"
        corrected = data["audio_tracks"][1]
        assert corrected["role"] == "main" and corrected["verified_language"] == "en"
        assert corrected["language_raw"] == "zxx"
    clear = dict(decision, previous="en", language=None, expected_last_scanned=refreshed["last_scanned"])
    cleared = (await queue.client.put(url, json=clear)).json()
    assert cleared["dub_status"] == "missing" and cleared["audio_tracks"][1]["role"] == "music"
    assert queue.source.read_bytes() == original
