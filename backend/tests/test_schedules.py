from datetime import timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy import select

from app.api import schedules as routes
from app.api.auth import get_current_user
from app.config import get_settings
from app.core import jobs, scanner, schedules
from app.models.entities import Job, ScanLocation, ScanSchedule, ScanAlert
from test_jobs import database, queue, enqueue_scan, execute_next

URL = "/api/settings/schedules"


@pytest.mark.asyncio
async def test_folder_schedule_coalesces_overdue_runs_and_waits_for_active_scan(queue, monkeypatch):
    queue.app.include_router(routes.router, prefix="/api/settings")
    folder = f"{URL}/{queue.location.id}"
    assert (await queue.client.get(URL)).json()["schedules"] == []
    queue.app.dependency_overrides[get_current_user] = lambda: queue.other
    assert (await queue.client.put(folder, json={"interval_hours": 3})).status_code == 404
    queue.app.dependency_overrides[get_current_user] = lambda: queue.user
    assert (await queue.client.put(folder, json={"interval_hours": 3})).status_code == 200
    async with queue.sessions() as db:
        plan = await db.get(ScanSchedule, queue.location.id)
        assert plan.incremental
        first = plan.next_run
    later = first + timedelta(hours=12, minutes=15)
    await enqueue_scan(queue)
    await schedules.run_due(queue.manager, later)
    async with queue.sessions() as db:
        assert (await db.get(ScanSchedule, queue.location.id)).next_run == first
    assert (await execute_next(queue)).status == "completed"
    await schedules.run_due(queue.manager, later)
    await schedules.run_due(queue.manager, later)
    async with queue.sessions() as db:
        assert (await db.get(ScanSchedule, queue.location.id)).next_run == first + timedelta(hours=15)
        pending = (await db.scalars(select(Job).where(Job.status == "queued"))).one()
        assert pending.payload == dict(scheduled=True, incremental=True, location_ids=[queue.location.id])
    queue.source.write_bytes(b"changed")
    blocker = Mock(side_effect=AssertionError("scheduled scans cannot edit"))
    monkeypatch.setattr(scanner.MediaScanner, "_auto_fix_default_track", blocker)
    assert (await execute_next(queue)).status == "completed"
    blocker.assert_not_called()
    async with queue.sessions() as db:
        (await db.get(ScanLocation, queue.location.id)).enabled = False
        await db.commit()
    await schedules.run_due(queue.manager, first + timedelta(days=30))
    assert await queue.manager.claim() is None
    assert (await queue.client.put(folder, json={"interval_hours": None})).status_code == 200
    assert not (await queue.client.get(URL)).json()["schedules"]


@pytest.mark.asyncio
async def test_notifications_only_for_changes_or_failures_with_bounded_retry(queue, monkeypatch):
    queue.app.include_router(routes.router, prefix="/api/settings")
    url = URL + "/notifications"
    cfg = get_settings()
    monkeypatch.setattr(cfg, "scan_webhook_url", "")
    assert (await queue.client.put(url, json={"channel": "webhook"})).status_code == 409
    monkeypatch.setattr(cfg, "scan_webhook_url", "https://invalid.test/private-endpoint")
    monkeypatch.setattr(cfg, "scan_webhook_token", "synthetic-key")
    sender = Mock(side_effect=[OSError("private-endpoint"), False, True])
    monkeypatch.setattr(schedules, "send", sender)
    monkeypatch.setattr(scanner.AudioAnalyzer, "analyze", lambda *_: {
        "container": "Matroska", "audio_tracks": [{"index": 0, "language": "ja", "is_default": True}]})
    assert (await queue.client.put(url, json={"channel": "webhook"})).status_code == 200
    await enqueue_scan(queue)
    initial = await execute_next(queue)
    assert initial.result["changes"]["new_issues"] > 0
    await enqueue_scan(queue)
    await execute_next(queue)
    now = jobs.utcnow()
    await schedules.deliver_one(now)
    await schedules.deliver_one(now + timedelta(seconds=59))
    assert sender.call_count == 1
    await schedules.deliver_one(now + timedelta(seconds=60))
    await schedules.deliver_one(now + timedelta(seconds=360))
    assert sender.call_count == 3
    assert set(sender.call_args.args[1]) == {"job_id", "outcome", "new_issues", "errors"}
    response = await queue.client.get(URL)
    assert "synthetic" not in response.text and "private-endpoint" not in response.text
    assert response.json()["alerts"] == [dict(job_id=initial.id, attempts=3, status="sent", retry=None)]
    assert schedules.event_for(1, "completed_with_errors", {"errors": 0}) is None
    assert schedules.event_for(1, "cancelled", {"errors": 2}) is None
    await enqueue_scan(queue)
    job_id = await queue.manager.claim()
    await queue.manager.recover()
    async with queue.sessions() as db:
        assert (await db.get(ScanAlert, job_id)).status == "pending"
    assert (await queue.client.put(url, json={"channel": "off"})).status_code == 200
    await schedules.deliver_one(jobs.utcnow())
    assert sender.call_count == 3


@pytest.mark.parametrize("channel", ["webhook", "ntfy"])
def test_transport_has_fixed_target_no_redirects_and_optional_bearer(channel, monkeypatch):
    cfg = get_settings()
    prefix = "scan_webhook" if channel == "webhook" else channel
    monkeypatch.setattr(cfg, prefix + "_url", "https://example.invalid:443/topic")
    monkeypatch.setattr(cfg, prefix + "_token", "synthetic")
    client = Mock()
    client.getresponse.return_value.status = 302
    factory = Mock(return_value=client)
    monkeypatch.setattr(schedules, "HTTPSConnection", factory)
    assert not schedules.send(channel, schedules.event_for(5, "failed", {}))
    factory.assert_called_once_with("example.invalid", 443, timeout=8)
    assert client.request.call_count == 1
    assert client.request.call_args.kwargs["headers"]["Authorization"] == "Bearer synthetic"
    assert client.request.call_args.args == ("POST", "/topic")


@pytest.mark.asyncio
async def test_schedule_reports_missing_files_without_pruning_and_retains_edit_recovery(queue):
    from app.models.entities import MediaFile, EditRecord
    await enqueue_scan(queue)
    assert (await execute_next(queue)).status == "completed"
    queue.source.unlink()
    async with queue.sessions() as db:
        await queue.manager.enqueue(db, queue.user.id, "scan", dict(
            location_ids=[queue.location.id], incremental=False, scheduled=True))
    scan = await execute_next(queue)
    assert scan.result["changes"]["missing"] == 1
    assert scan.progress["files_removed"] == 0
    async with queue.sessions() as db:
        assert await db.scalar(select(MediaFile.id))
        db.add(EditRecord(user_id=queue.user.id, job_id=123, path=str(queue.source),
                          kind="remove_audio", stage="interrupted", evidence={}))
        await db.commit()
    await enqueue_scan(queue)
    assert (await execute_next(queue)).progress["files_removed"] == 0
    async with queue.sessions() as db:
        assert await db.scalar(select(MediaFile.id))
        (await db.scalar(select(EditRecord))).stage = "restored"
        await db.commit()
    await enqueue_scan(queue)
    assert (await execute_next(queue)).progress["files_removed"] == 1


@pytest.mark.asyncio
async def test_background_work_respects_plex_access_changes(queue, monkeypatch):
    from app.api import auth
    from app.models.entities import User, InstanceSettings, UserPreference
    uid, now = queue.user.id, jobs.utcnow()
    monkeypatch.setattr(auth.settings, "allowed_plex_user_ids", "101")
    async with queue.sessions() as db:
        user = await db.get(User, uid)
        user.password_hash, user.plex_user_id = None, "101"
        db.add(ScanSchedule(location_id=queue.location.id, incremental=True, interval_hours=1, next_run=now))
        db.add(UserPreference(user_id=uid, key=schedules.PREFERENCE, value="webhook"))
        failed = Job(user_id=uid, status="failed", kind="scan", payload={}, result={"errors": 1})
        db.add(failed)
        await db.flush()
        db.add(ScanAlert(job_id=failed.id, channel="webhook", due=now))
        await db.commit()
    await schedules.run_due(queue.manager, now)
    monkeypatch.setattr(auth.settings, "allowed_plex_user_ids", "102")
    sender = Mock()
    monkeypatch.setattr(schedules, "send", sender)
    assert (await execute_next(queue)).status == "cancelled"
    await schedules.deliver_one(now)
    sender.assert_not_called()
    await schedules.run_due(queue.manager, now + timedelta(days=1))
    assert await queue.manager.claim() is None
    async with queue.sessions() as db:
        assert (await db.get(ScanAlert, failed.id)).status == "cancelled"
        user = await db.get(User, uid)
        user.password_hash = "local-test"
        assert await schedules.eligible(db, uid)
        user.password_hash = None
        db.add(InstanceSettings(id=1, auth_required=False, owner_user_id=uid))
        await db.commit()
        assert await schedules.eligible(db, uid)
        assert not await schedules.eligible(db, queue.other.id)
