import pytest
from sqlalchemy import select

from app.api.auth import get_current_user
from app.core import scanner, scan_history
from app.models.entities import ScanOutcome, MediaFile
from test_jobs import database, queue, enqueue_scan, execute_next


async def run(queue):
    await enqueue_scan(queue)
    job = await execute_next(queue)
    assert job.status in ("completed", "completed_with_errors"), job.error or job.progress
    return job


@pytest.mark.asyncio
async def test_scan_details_follow_changes_without_resolving_missing_media(queue, monkeypatch):
    def language(code):
        monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", lambda *_: {
            "container": "Matroska", "audio_tracks": [{"index": 0, "language": code, "is_default": True}]})
    language("ja")
    initial = await run(queue)
    assert initial.result["changes"]["added"] == initial.result["changes"]["succeeded"] == 1
    assert initial.result["changes"]["new_issues"] >= 1
    url = f"/api/jobs/{initial.id}/changes"
    page = (await queue.client.get(url, params={"state": "new"})).json()
    assert page["items"][0]["file_id"] and page["items"][0]["new_issues"]
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert (await queue.client.get(url)).status_code == 404
    queue.app.dependency_overrides[get_current_user] = lambda: queue.user
    skipped = await run(queue)
    assert skipped.result["changes"]["skipped"] == 1
    assert skipped.result["changes"]["new_issues"] == 0
    language("en")
    queue.source.write_bytes(b"English track")
    changed = await run(queue)
    totals = changed.result["changes"]
    assert totals["changed"] == totals["english_added"] == 1
    assert totals["resolved"] == initial.result["changes"]["new_issues"]
    items = (await queue.client.get(f"/api/jobs/{changed.id}/changes?state=english")).json()["items"]
    assert items[0]["resolved"] == page["items"][0]["new_issues"]
    queue.source.unlink()
    removed = await run(queue)
    assert removed.result["changes"]["missing"] == 1 and removed.result["changes"]["resolved"] == 0
    assert (await queue.client.get(url)).json()["items"][0]["file_id"] is None
    monkeypatch.setattr(scan_history, "DETAIL_RUNS", 1)
    queue.source.write_bytes(b"another file")
    await run(queue)
    async with queue.sessions() as db:
        assert len((await db.scalars(select(ScanOutcome))).all()) == 1
    assert (await queue.client.get(url)).json()["totals"] == initial.result["changes"]


@pytest.mark.asyncio
async def test_failed_file_is_durable_and_prevents_cleanup(queue, monkeypatch):
    await run(queue)
    queue.source.rename(queue.source.with_name("other.mkv"))
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", lambda *_: {"error": "failed"})
    failed = await run(queue)
    assert failed.status == "completed_with_errors"
    assert failed.result["changes"]["failed"] == 1
    assert failed.result["changes"]["missing"] == 0
    async with queue.sessions() as db:
        assert (await db.scalar(select(MediaFile))).file_path == str(queue.source)
    page = (await queue.client.get(f"/api/jobs/{failed.id}/changes?state=failed")).json()
    assert page["items"][0]["path"].endswith("other.mkv")


@pytest.mark.asyncio
async def test_failed_rescan_revokes_previous_write_identity_until_success(queue, monkeypatch):
    await run(queue)
    queue.source.write_bytes(b"changed media for a failed scan")
    with monkeypatch.context() as failed:
        failed.setattr(scanner.AudioAnalyzer, "analyze", lambda *_: {"error": "failed"})
        assert (await run(queue)).status == "completed_with_errors"
    async with queue.sessions() as db:
        file = await db.scalar(select(MediaFile))
        assert file.analysis_version == scanner.FAILED_ANALYSIS
        file.has_issues = False
        await db.commit()
    url = "/api/media/files"
    assert (await queue.client.get(url, params={"has_issues": False})).json()["total"] == 0
    for params in ({"has_issues": True}, {"issue_category": "scan_failed"}):
        page = (await queue.client.get(url, params=params)).json()
        assert page["total"] == 1 and page["items"][0]["has_issues"]
        assert page["items"][0]["issues"][0]["code"] == "SCAN_FAILED"
    assert (await queue.client.get("/api/media/stats")).json()["total_files_with_issues"] == 1
    exported = await queue.client.get("/api/media/files-export?format=json&issue_category=scan_failed")
    assert exported.json()[0]["issue_codes"] == "SCAN_FAILED"
    await run(queue)
    assert (await queue.client.get(url, params={"issue_category": "scan_failed"})).json()["total"] == 0
    async with queue.sessions() as db:
        file = await db.scalar(select(MediaFile))
        assert file.source_identity and file.analysis_version == scanner.ANALYSIS_VERSION
