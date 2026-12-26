"""Verify cross-page discovery and edit history without granting new capabilities."""
from datetime import datetime, timedelta
import errno
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from app.api.auth import get_current_user
from app.core import recovery
from app.core.audio_policy import removal_warnings
from app.core.profiles import ProfileRules, profile_engine
from app.models.entities import EditRecord, Job, MediaFile, Show

from test_jobs import database, queue, recovery_case, enqueue_scan, execute_next


@pytest.mark.asyncio
async def test_search_before_paging_and_account_scoped_attention(queue):
    await enqueue_scan(queue)
    await execute_next(queue)
    async with queue.sessions() as db:
        media = await db.scalar(select(MediaFile))
        (await db.get(Show, media.show_id)).title = "Rare title"
        old = Job(user_id=queue.user.id, kind="default_audio", payload={"file_id": media.id},
                  status="failed", finished_at=datetime(2025, 1, 1))
        db.add(old)
        await db.flush()
        db.add_all([Job(user_id=queue.user.id, kind="scan", status="completed",
                        finished_at=datetime(2026, 1, 1) + timedelta(minutes=i)) for i in range(65)])
        db.add(Job(user_id=queue.other.id, kind="rescan_file", payload={"file_id": media.id}, status="failed"))
        await db.commit()
    page = (await queue.client.get("/api/jobs")).json()
    assert page["total"] == 67 and old.id not in [j["id"] for j in page["items"]]
    for term in ("Rare title", "MOVIE.mkv", f"#{old.id}", "default_audio"):
        page = (await queue.client.get("/api/jobs", params={"search": term})).json()
        assert page["total"] == 1 and page["items"][0]["id"] == old.id
    item, = (await queue.client.get("/api/jobs?attention=true")).json()["items"]
    assert item["target_name"] == "movie.mkv" and item["target_title"] == "Rare title"
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert (await queue.client.get("/api/jobs?search=Rare")).json()["total"] == 0
    assert (await queue.client.get(f"/api/jobs/{old.id}")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("problem", ["move", "private", "success"])
async def test_original_verified_edit_and_cleanup_attempt_are_distinct(queue, recovery_case, monkeypatch, problem):
    case = recovery_case
    client = queue.client
    async with queue.sessions() as db:
        original = Job(user_id=queue.user.id, status="completed", kind="default_audio",
                       payload={"file_id": case.media.id}, finished_at=datetime(2025, 1, 1))
        db.add(original)
        await db.flush()
        (await db.get(EditRecord, case.entry.id)).job_id = original.id
        await db.commit()
    review = (await client.get(case.review)).json()
    assert review["delete_key"] and review["checked_at"]
    if problem == "move":
        monkeypatch.setattr(recovery, "_install_missing", Mock(side_effect=OSError(errno.ENOTSUP, "unsupported")))
    elif problem == "private":
        monkeypatch.setattr(recovery, "_check_private_directory", Mock(side_effect=PermissionError()))
    queued = await client.post(case.delete, json={"confirm_delete": True, "key": review["delete_key"]})
    assert queued.status_code == 202
    done = await execute_next(queue)
    assert done.status == ("completed" if problem == "success" else "failed")
    if problem == "move":
        assert "Protected move failed" in done.error and "checksum" not in done.error
    if problem == "private":
        assert "private directory" in done.error
    assert case.backup.exists() == (problem != "success")
    assert queue.source.is_file()
    url = f"/api/jobs/edits/{case.entry.id}/availability"
    status = (await client.get(url)).json()
    assert status["source"] == "found" and status["checked_at"]
    assert status["backup"] == ("not_found" if problem == "success" else "found")
    for job_id in (original.id, done.id):
        item = (await client.get(f"/api/jobs/{job_id}")).json()
        assert item["edit_ids"] == [case.entry.id] and item["target_name"] == "movie.mkv"
        entry, = (await client.get(f"/api/jobs/edits/history?job_id={job_id}")).json()["items"]
        assert entry["verified_tracks"][0]["language"] == "en"
        assert {j["id"]: j["status"] for j in entry["jobs"]} == {original.id: "completed", done.id: done.status}
        assert review["delete_key"] not in str(entry)
    queue.source.unlink()
    assert (await client.get(url)).json()["source"] == "not_found"
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert (await client.get(url)).status_code == 404
    assert (await client.get("/api/jobs/edits/history")).json()["items"] == []


def test_losing_a_default_still_warns_with_default_review_disabled():
    engine = profile_engine(ProfileRules(name="Inventory", check_default=False), "account")
    tracks = [dict(index=0, is_default=True, language="en"), dict(index=1, is_default=False, language="fr")]
    assert "default" in removal_warnings(engine, tracks, [1], False)[0]
    assert not removal_warnings(engine, tracks, [1], False, 1)


@pytest.mark.asyncio
async def test_pruned_jobs_keep_outcomes_but_never_tokens(queue, recovery_case, monkeypatch):
    from app.core import jobs

    monkeypatch.setattr(jobs, "HISTORY_LIMIT", 1)
    edit_id = recovery_case.entry.id
    async with queue.sessions() as db:
        old = Job(user_id=queue.user.id, kind="remove_audio", status="failed", error="Scan interrupted",
                  finished_at=datetime(2025, 1, 1))
        scan = Job(user_id=queue.user.id, kind="rescan_file", status="completed", finished_at=datetime(2025, 1, 2))
        cleanup = Job(user_id=queue.user.id, kind="delete_backup", status="failed", finished_at=datetime(2025, 1, 3),
                      payload={"edit_id":edit_id, "key":"sensitive-test-key"}, result={"rejected":True})
        latest = Job(user_id=queue.user.id, kind="scan", status="completed", finished_at=datetime(2025, 1, 4))
        db.add_all([old, scan, cleanup, latest])
        await db.flush()
        entry = await db.get(EditRecord, edit_id)
        entry.job_id = old.id
        entry.evidence = dict(entry.evidence, reverified_by=scan.id)
        await db.commit()
        await queue.manager.prune_history(db, queue.user.id)
        await db.commit()
        await queue.manager.prune_history(db, queue.user.id)
        await db.commit()
    assert (await queue.client.get("/api/jobs")).json()["total"] == 1
    for _ in range(2):
        entry, = (await queue.client.get("/api/jobs/edits/history", params={"edit_id":edit_id})).json()["items"]
        assert "sensitive-test-key" not in str(entry)
        rows = entry["jobs"]
        assert len(rows) == 3 and all(j["archived"] for j in rows)
        assert {j["id"]: j["status"] for j in rows} == {old.id:"failed", scan.id:"completed", cleanup.id:"failed"}
        assert next(j for j in rows if j["id"] == cleanup.id)["rejected"]
        assert entry["reverified_by"] == scan.id


def test_missing_mount_is_not_evidence_a_backup_was_deleted(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(recovery.media_access, "MEDIA_ROOT", tmp_path)
    path = str(tmp_path / "offline" / "sample.mkv")
    entry = SimpleNamespace(path=path, evidence={"backup": path + ".bak"})
    assert recovery.availability(entry) == {"source": "unavailable", "backup": "unavailable"}


@pytest.mark.asyncio
async def test_rescan_verification_warning_survives_history_retention(queue, recovery_case, monkeypatch):
    from app.core import jobs

    monkeypatch.setattr(jobs, "HISTORY_LIMIT", 1)
    edit_id = recovery_case.entry.id
    warning = "Catalog refreshed. The previous edit could not be verified. Keep any backup for manual review."
    async with queue.sessions() as db:
        rescan = Job(user_id=queue.user.id, kind="rescan_file", status="completed", finished_at=datetime(2025, 1, 2),
                     payload={"edit_id": edit_id}, result={"message": warning, "secret": "private-test-value"})
        latest = Job(user_id=queue.user.id, kind="scan", status="completed", finished_at=datetime(2025, 1, 3))
        db.add_all([rescan, latest])
        await db.commit()
        for archived in (False, True):
            entry, = (await queue.client.get("/api/jobs/edits/history", params={"edit_id": edit_id})).json()["items"]
            row = next(j for j in entry["jobs"] if j["id"] == rescan.id)
            assert bool(row.get("archived")) == archived
            assert row["message"] == warning and not entry["reverified_by"]
            assert "private-test-value" not in str(entry)
            if not archived:
                await queue.manager.prune_history(db, queue.user.id)
                await db.commit()
