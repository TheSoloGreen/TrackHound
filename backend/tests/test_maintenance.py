"""Owner-scoped backup jobs against disposable catalogs, with no live media access."""
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
import sqlite3
import subprocess

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.api import maintenance
from app.api.auth import get_current_user
from app.config import get_settings
from app.core import catalog_backup, media_access, jobs
from app.models.entities import BackupPlan, CatalogBackup, InstanceSettings
from test_jobs import queue, database, execute_next, enqueue_scan

URL = "/api/settings/maintenance"
BACKUPS = URL + "/backups"


@pytest_asyncio.fixture
async def instance(queue, tmp_path, database, monkeypatch):
    queue.app.include_router(maintenance.router, prefix="/api/settings")
    queue.engine = database
    queue.backups = tmp_path / "backups"
    config = get_settings()
    monkeypatch.setattr(config, "catalog_backup_dir", str(queue.backups))
    monkeypatch.setattr(config, "database_url", database.url.render_as_string(hide_password=False))
    monkeypatch.setattr(media_access, "MEDIA_ROOT", queue.source.parent)
    async with queue.sessions() as db:
        db.add(InstanceSettings(id=1, auth_required=True, owner_user_id=queue.user.id))
        await db.commit()
    return queue


@pytest.mark.asyncio
async def test_backup_owner_only_and_directory_must_be_separate(instance, monkeypatch):
    q = instance
    q.app.dependency_overrides[get_current_user] = lambda: q.other
    assert (await q.client.get(BACKUPS)).json() == {"owner": False}
    assert (await q.client.put(BACKUPS, json=dict(interval_days=1, retention=3))).status_code == 403
    assert (await q.client.post(BACKUPS)).status_code == 403
    q.app.dependency_overrides[get_current_user] = lambda: q.user
    assert (await q.client.get(BACKUPS)).json()["next_run"] is None
    assert (await q.client.put(BACKUPS, json=dict(interval_days=1, retention=0))).status_code == 422
    monkeypatch.setattr(get_settings(), "catalog_backup_dir", str(q.source.parent / "snapshots"))
    assert (await q.client.post(BACKUPS)).status_code == 409
    assert not q.backups.exists()


@pytest.mark.asyncio
async def test_verified_scheduled_backup_and_conservative_retention(instance, monkeypatch):
    q = instance
    await enqueue_scan(q)
    await execute_next(q)
    assert (await q.client.put(BACKUPS, json=dict(interval_days=1, retention=1))).status_code == 200
    async with q.sessions() as db:
        due = (await db.get(BackupPlan, 1)).next_run
    await catalog_backup.run_due(q.manager, due + timedelta(days=5))
    assert (await q.client.post(BACKUPS)).status_code == 409
    first = await execute_next(q)
    assert first.status == "completed", first.error
    assert first.payload["scheduled"]
    original = q.backups / first.result["filename"]
    assert sha256(original.read_bytes()).hexdigest() == first.result["sha256"]
    if q.engine.dialect.name == "sqlite":
        with closing(sqlite3.connect(original)) as copy:
            assert copy.execute("SELECT status FROM jobs WHERE id = ?", (first.id,)).fetchone() == ("running",)
            assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert copy.execute("SELECT filename FROM media_files").fetchone() == ("movie.mkv",)
    else:
        listing = subprocess.run(["pg_restore", "--list", str(original)], capture_output=True,
                                 check=True, timeout=30).stdout
        assert b"TABLE DATA public media_files" in listing
    async with q.sessions() as db:
        assert (await db.get(BackupPlan, 1)).next_run == due + timedelta(days=6)
    unrelated = q.backups / "other.sqlite3"
    unrelated.write_bytes(b"not registered")
    rescue = q.backups / "movie.mkv.bak"
    rescue.write_bytes(b"recovery")
    with monkeypatch.context() as ctx:
        def failed():
            raise OSError("secret database credentials")
        ctx.setattr(catalog_backup, "snapshot", failed)
        assert (await q.client.post(BACKUPS)).status_code == 202
        job = await execute_next(q)
        assert job.status == "failed" and "secret" not in job.error and original.exists()
    assert (await q.client.post(BACKUPS)).status_code == 202
    second = await execute_next(q)
    assert second.status == "completed", second.error
    assert not original.exists()
    current = q.backups / second.result["filename"]
    current.write_bytes(b"changed")
    assert (await q.client.post(BACKUPS)).status_code == 202
    third = await execute_next(q)
    assert third.status == "completed_with_errors" and current.read_bytes() == b"changed"
    assert unrelated.read_bytes() == b"not registered" and rescue.read_bytes() == b"recovery"
    assert not list(q.backups.glob("*.partial"))
    assert (await q.client.put(BACKUPS, json=dict(interval_days=None, retention=7))).status_code == 200
    assert (await q.client.get(BACKUPS)).json()["next_run"] is None


@pytest.mark.asyncio
async def test_diagnostics_show_owned_mount_status_and_hide_upstream_errors(instance, monkeypatch):
    q = instance
    q.user.plex_token = "synthetic-credential"
    def unavailable(*args):
        raise RuntimeError("https://untrusted.invalid?X-Plex-Token=synthetic-credential")
    monkeypatch.setattr(maintenance.PlexConnector, "servers", lambda self: [{"id": "one"}])
    monkeypatch.setattr(maintenance.PlexConnector, "get_libraries", unavailable)
    response = await q.client.get(URL + "/diagnostics")
    assert response.status_code == 200
    checks = {item["name"]: item for item in response.json()["checks"]}
    assert checks["Database"]["ok"] and checks["Movies"]["free"] > 0
    assert checks["Backup storage"]["ok"]
    assert not checks["Plex"]["ok"] and "synthetic" not in response.text and "invalid" not in response.text
    assert "mkvmerge" in checks and "mediainfo" in checks and "mkvpropedit" in checks
    q.app.dependency_overrides[get_current_user] = lambda: q.other
    result = (await q.client.get(URL + "/diagnostics")).json()
    assert not result["owner"] and not any(row["name"] in ("Movies", "Backup storage") for row in result["checks"])


@pytest.mark.asyncio
async def test_restored_catalog_never_dispatches_queued_edits_or_old_alerts(instance):
    from app.models.entities import Job, ScanAlert
    q = instance
    now = jobs.utcnow()
    async with q.sessions() as db:
        backup = await q.manager.enqueue(db, q.user.id, "backup", {})
    assert await q.manager.claim() == backup.id
    async with q.sessions() as db:
        for i, kind in enumerate(("scan", "batch", "language_tag", "restore", "default_audio", "remove_audio"), 1):
            owner = q.user.id if kind == "scan" else q.other.id
            await q.manager.enqueue(db, owner, kind, {"file_id": i})
        db.add(ScanAlert(job_id=backup.id, channel="webhook", due=now))
        await db.commit()
    # A restored managed snapshot contains the committed running backup row.
    await q.manager.recover()
    await q.manager.recover()
    assert await q.manager.claim() is None
    async with q.sessions() as db:
        work = (await db.scalars(select(Job).where(Job.id != backup.id))).all()
        assert len(work) == 6
        assert all(j.status == "cancelled" and not j.active_key and "resubmit" in j.error for j in work)
        assert (await db.get(Job, backup.id)).status == "interrupted"
        assert (await db.get(ScanAlert, backup.id)).status == "cancelled"
    await enqueue_scan(q)
    assert (await execute_next(q)).status == "completed"


@pytest.mark.asyncio
async def test_modified_snapshot_does_not_displace_a_good_copy(instance):
    q = instance
    assert (await q.client.put(BACKUPS, json=dict(interval_days=None, retention=2))).status_code == 200

    async def backup():
        assert (await q.client.post(BACKUPS)).status_code == 202
        job = await execute_next(q)
        return q.backups / job.result["filename"]

    original, bad = await backup(), await backup()
    with bad.open("r+b") as stream:
        stream.write(b"changed")
    latest = await backup()
    assert original.exists() and latest.exists() and bad.read_bytes().startswith(b"changed")
    assert (await backup()).exists()
    assert not original.exists() and latest.exists() and bad.exists()


def test_media_diagnostic_uses_the_same_native_library_as_the_scanner(tmp_path, monkeypatch):
    from pymediainfo import MediaInfo
    if not MediaInfo.can_parse():
        pytest.skip("libmediainfo unavailable")
    monkeypatch.chdir(tmp_path)
    check = maintenance.check_tool("mediainfo")
    assert check["ok"] and check["detail"][0].isdigit()
