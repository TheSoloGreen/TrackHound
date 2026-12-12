"""Create and verify one server-managed snapshot before applying retention."""
import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.engine import make_url

from app.backup import backup_sqlite
from app.config import get_settings
from app.core import media_access, schedules
from app.models.entities import BackupPlan, CatalogBackup, InstanceSettings, Job

DEFAULT_RETENTION = 7
FILENAME = re.compile(r"trackhound-catalog-\d{8}T\d{6}Z-[a-f0-9]{32}\.(?:sqlite3|dump)")


def directory():
    raw = Path(get_settings().catalog_backup_dir)
    target = raw.resolve()
    if (not get_settings().catalog_backup_dir.strip() or raw.is_symlink()
            or target.is_relative_to(media_access.MEDIA_ROOT.resolve()) or target == Path(target.anchor)):
        raise HTTPException(409, "Choose a dedicated catalog backup folder outside the media mount.")
    return target


def pg_snapshot(url, destination):
    # libpq reads authentication from the child environment. Neither command
    # accepts a connection string, credentials or arguments from the browser.
    env = {k: v for k, v in os.environ.items() if k in
           ("PATH", "Path", "LANG", "HOME", "SYSTEMROOT", "SystemRoot", "TEMP", "TMP", "LD_LIBRARY_PATH")}
    env.update(PGHOST=url.host or "", PGPORT=str(url.port or 5432), PGUSER=url.username or "",
               PGDATABASE=url.database or "", PGPASSWORD=url.password or "", PGCONNECT_TIMEOUT="15")
    for option, value in url.query.items():
        if option == "ssl":
            option = "sslmode"
        if option not in ("sslmode", "sslrootcert", "sslcert", "sslkey") or not isinstance(value, str):
            raise ValueError("Unsupported database connection option")
        env["PG" + option.upper()] = value
    with open(destination, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
        subprocess.run(["pg_dump", "--no-password", "--format=custom"], env=env, check=True,
                       stdout=stream, stderr=subprocess.DEVNULL, timeout=3600)
        stream.flush()
        os.fsync(stream.fileno())
    contents = subprocess.run(["pg_restore", "--list", str(destination)], capture_output=True,
                              check=True, timeout=60).stdout
    if not re.search(rb" TABLE DATA [^ ]+ media_files ", contents):
        raise ValueError("Not a TrackHound catalog")
    # Decode the entire archive without connecting to a target database.
    subprocess.run(["pg_restore", "--exit-on-error", "--file=-", str(destination)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=3600)


def checksum(path):
    digest = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def snapshot():
    config = get_settings()
    root = directory()
    root.mkdir(exist_ok=True, parents=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ext = "sqlite3" if config.is_sqlite else "dump"
    target = root / f"trackhound-catalog-{stamp}-{uuid4().hex}.{ext}"
    work = target.with_suffix(".partial")
    url = make_url(config.database_url)
    if work.exists() or work.is_symlink() or target.exists() or target.is_symlink():
        raise FileExistsError
    try:
        if config.is_sqlite:
            backup_sqlite(Path(url.database), work)
            with closing(sqlite3.connect(work.as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("SELECT 1 FROM media_files LIMIT 1")
                if db.execute("PRAGMA foreign_key_check").fetchone():
                    raise sqlite3.DatabaseError("Snapshot contains broken references")
        elif config.is_postgres:
            pg_snapshot(url, work)
        else:
            raise ValueError
        size = work.stat().st_size
        if not size:
            raise ValueError
        digest = checksum(work)
        # Claim the final name exclusively, even if another process created it
        # while verification was in progress.
        with open(target, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)):
            pass
        work.replace(target)
        return dict(filename=target.name, size=size, sha256=digest)
    finally:
        work.unlink(missing_ok=True)


def retain_or_expire(item, keep):
    """Only count verified snapshots. Never prune unregistered, modified or linked files."""
    if not FILENAME.fullmatch(item.filename):
        return "review"
    path = directory() / item.filename
    try:
        info = path.lstat()
        if path.is_symlink() or not path.is_file() or info.st_nlink != 1 or info.st_size != item.size:
            return "review"
        if checksum(path) != item.sha256:
            return "review"
        after = path.lstat()
        if ((info.st_dev, info.st_ino, info.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_mtime_ns)
                or after.st_nlink != 1 or path.is_symlink()):
            return "review"
        if keep:
            return "kept"
        path.unlink()
    except FileNotFoundError:
        pass
    return "expired"


async def run_due(manager, now):
    from app.core import jobs
    async with manager.coordination, jobs.async_session_maker() as db:
        schedule = await db.get(BackupPlan, 1)
        if not schedule or not schedule.next_run or not schedule.interval_days or schedule.next_run > now:
            return
        owner = await db.get(InstanceSettings, 1)
        if not owner or not await schedules.eligible(db, owner.owner_user_id):
            return
        if await db.scalar(select(Job.id).where(Job.active_key == f"backup:{owner.owner_user_id}")):
            return
        step = timedelta(days=schedule.interval_days)
        schedule.next_run += (1 + (now - schedule.next_run) // step) * step
        await manager.enqueue_locked(db, owner.owner_user_id, "backup", {"scheduled": True})


async def execute(uid):
    from app.core import jobs
    async with jobs.async_session_maker() as db:
        owner = await db.get(InstanceSettings, 1)
        if not owner or owner.owner_user_id != uid:
            raise HTTPException(403, "The instance owner changed. Review catalog backups in Settings.")
    try:
        data = await asyncio.to_thread(snapshot)
    except FileNotFoundError:
        raise HTTPException(409, "Catalog or backup tools unavailable. Check diagnostics and the database path.") from None
    except (OSError, RuntimeError, ValueError, sqlite3.Error, subprocess.SubprocessError):
        raise HTTPException(409, "Catalog backup or verification failed. Check disk space, permissions and database tools. Previous backups retained.") from None
    warnings = 0
    async with jobs.async_session_maker() as db:
        db.add(CatalogBackup(**data))
        await db.commit()
        plan = await db.get(BackupPlan, 1)
        keep = plan.retention if plan else DEFAULT_RETENTION
        earlier = (await db.scalars(select(CatalogBackup).where(CatalogBackup.filename != data["filename"])
            .order_by(CatalogBackup.created_at.desc(), CatalogBackup.id.desc()))).all()
        # The newly published, verified snapshot always occupies the first slot.
        remaining = keep - 1
        await db.commit()
        for item in earlier:
            try:
                state = await asyncio.to_thread(retain_or_expire, item, remaining > 0)
                if state == "expired":
                    await db.delete(item)
                elif state == "kept":
                    remaining -= 1
                else:
                    warnings += 1
            except (OSError, HTTPException):
                warnings += 1
        await db.commit()
    message = "Catalog backup verified. " + data["filename"]
    if warnings:
        message += f" {warnings} old snapshots require manual review. Check permissions and checksums."
    return {"message": message, **data}, "completed_with_errors" if warnings else "completed"
