"""Exercise reviewed selection, stale checks and real edits on disposable data."""
import shutil
import subprocess

import pytest

from app.api.auth import get_current_user
from app.core import batches, media_access, scanner
from app.config import get_settings
from test_jobs import database, queue, execute_next, enqueue_scan, REAL_ANALYZE

PLAN = "/api/media/batch/plan"
QUEUE = "/api/media/batch/queue"


def approval(selection, plan):
    return dict(confirm=True, key=plan["key"], selection=selection)


@pytest.mark.asyncio
async def test_filtered_preview_is_bounded_owned_and_stale_at_admission_and_execution(queue, monkeypatch):
    monkeypatch.setattr(media_access, "MEDIA_ROOT", queue.source.parent)
    second = queue.source.with_name("second.mkv")
    second.write_bytes(b"another file")
    await enqueue_scan(queue)
    await execute_next(queue)
    selection = dict(filters={"search": "movie"}, action="rescan")
    preview = (await queue.client.post(PLAN, json=selection)).json()
    assert preview["ready"] == 1 and preview["items"][0]["path"] == str(queue.source)
    request = approval(selection, preview)
    assert (await queue.client.post(QUEUE, json=dict(request, confirm=False))).status_code == 422
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert (await queue.client.post(QUEUE, json=request)).status_code == 409
    queue.app.dependency_overrides[get_current_user] = lambda: queue.user
    monkeypatch.setattr(batches, "LIMIT", 1)
    assert (await queue.client.post(PLAN, json=dict(action="rescan", filters={}))).status_code == 400
    monkeypatch.setattr(batches, "LIMIT", 100)
    queue.source.write_bytes(b"new")
    assert (await queue.client.post(QUEUE, json=request)).status_code == 409
    selection = dict(action="rescan", filters={})
    preview = (await queue.client.post(PLAN, json=selection)).json()
    assert preview["ready"] == 2
    assert (await queue.client.post(QUEUE, json=approval(selection, preview))).status_code == 202
    queue.source.write_bytes(b"replaced after approval")
    result = await execute_next(queue)
    assert result.status == "completed_with_errors", result.error
    assert sorted(r["state"] for r in result.progress["items"]) == ["completed", "failed"]
    assert "Plan changed" in next(r["message"] for r in result.progress["items"] if r["state"] == "failed")


@pytest.mark.asyncio
@pytest.mark.skipif(any(shutil.which(t) is None for t in ("ffmpeg", "mkvpropedit", "mkvmerge")), reason="native tools")
async def test_batch_keeps_untagged_audio_reserves_space_and_records_recovery(queue, monkeypatch):
    monkeypatch.setattr(media_access, "MEDIA_ROOT", queue.source.parent)
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", REAL_ANALYZE)
    monkeypatch.setattr(get_settings(), "media_writes_enabled", True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
                    "-map", "0:a", "-map", "0:a", "-map", "0:a", "-t", "0.2", "-c:a", "pcm_s16le",
                    "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fra",
                    "-metadata:s:a:2", "language=und", "-disposition:a:0", "0",
                    "-disposition:a:1", "default", "-disposition:a:2", "0", str(queue.source)],
                   check=True, capture_output=True, timeout=30)
    await enqueue_scan(queue)
    assert (await execute_next(queue)).status == "completed"
    selection = dict(filters={}, action="default", language="en")
    plan = (await queue.client.post(PLAN, json=selection)).json()
    assert plan["items"][0]["target"] == 0 and plan["backup_bytes"] == queue.source.stat().st_size
    assert (await queue.client.post(QUEUE, json=approval(selection, plan))).status_code == 202
    result = await execute_next(queue)
    assert result.status == "completed", result.progress
    default_backup = queue.source.with_suffix(".mkv.bak")
    assert default_backup.exists()
    default_backup.rename(queue.source.with_suffix(".first.bak"))
    original = queue.source.read_bytes()
    selection = dict(filters={}, action="remove", ids=[plan["items"][0]["id"]])
    plan = (await queue.client.post(PLAN, json=selection)).json()
    assert plan["backup_bytes"] == len(original)
    row = plan["items"][0]
    assert row["keep"] == [0, 2] and row["remove"] == [1]
    assert plan["volumes"][0]["required"] == 2 * len(original) + batches.OVERHEAD
    with monkeypatch.context() as limited:
        limited.setattr(batches, "capacity", lambda rows: [dict(free=1, required=20)])
        assert (await queue.client.post(QUEUE, json=approval(selection, plan))).status_code == 409
    assert queue.source.read_bytes() == original
    assert (await queue.client.post(QUEUE, json=approval(selection, plan))).status_code == 202
    result = await execute_next(queue)
    assert result.status == "completed", result.progress
    assert queue.source.with_suffix(".mkv.bak").read_bytes() == original
    assert len(REAL_ANALYZE(scanner.AudioAnalyzer(), str(queue.source))["audio_tracks"]) == 2
    history = (await queue.client.get("/api/jobs/edits/history")).json()["items"]
    assert history[0]["job"] == result.id and history[0]["backup"] == row["backup"]


@pytest.mark.asyncio
@pytest.mark.parametrize("title", ["Director commentary", "Audio description"])
async def test_removal_skips_files_that_would_lose_all_main_audio(queue, monkeypatch, title):
    from app.api import media
    monkeypatch.setattr(media_access, "MEDIA_ROOT", queue.source.parent)
    monkeypatch.setattr(media, "_require_editable_current_file", lambda *_: None)
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", lambda *_: {
        "container": "Matroska", "audio_tracks": [
            {"index": 0, "language": "fr", "language_raw": "fra"},
            {"index": 1, "language": "en", "language_raw": "eng", "is_default": True, "title": title}]})
    await enqueue_scan(queue)
    await execute_next(queue)
    selection = dict(filters={}, action="remove")
    plan = (await queue.client.post(PLAN, json=selection)).json()
    assert plan["ready"] == 0 and "main audio" in plan["items"][0]["skip"]
    assert (await queue.client.post(QUEUE, json=approval(selection, plan))).status_code == 409
    assert await queue.manager.claim() is None
