"""Read-only duplicate evidence, bounded reads and conservative size estimates."""
import asyncio
from datetime import datetime
import hashlib
import os
from pathlib import Path
import time

from sqlalchemy import func, select, update

from app.core import media_access
from app.core.job_context import current_job
from app.core.recovery import identity
from app.core.verification import file_identity
from app.models.entities import MediaFile as File

CHUNK = 1024 * 1024


def estimate(duration_ms, bits_per_second, file_size):
    if not duration_ms or duration_ms <= 0 or not bits_per_second or bits_per_second <= 0:
        return None
    value = duration_ms * bits_per_second // 8000
    return value if 0 < value <= file_size else None


def eligibility(uid):
    return (File.user_id == uid, File.file_size > 0,
            ~func.lower(File.file_path).endswith(".bak"),
            ~func.lower(File.file_path).contains(".before-restore-"))


def candidates(uid):
    sizes = select(File.file_size).where(*eligibility(uid)).group_by(File.file_size).having(func.count() > 1)
    return (*eligibility(uid), File.file_size.in_(sizes))


async def workload(db, uid):
    total, size = (await db.execute(select(func.count(File.id), func.sum(File.file_size))
                                   .where(*candidates(uid)))).one()
    return dict(candidates=total, bytes=int(size or 0))


def safe_path(path):
    path = Path(path)
    if (path.suffix.lower() == ".bak" or ".before-restore-" in path.name.lower()
            or path.resolve(strict=True) != path or not path.is_relative_to(media_access.MEDIA_ROOT)):
        raise ValueError("Not an eligible media path.")
    return path


def read_digest(row, cancelled, rate):
    path = safe_path(row.file_path)
    original = identity(path)
    if original[2] != row.file_size or (row.source_identity and row.source_identity != original):
        raise ValueError("Source changed.")
    digest = hashlib.sha256()
    with path.open("rb", buffering=0) as stream:
        stat = os.fstat(stream.fileno())
        if file_identity(stat) != original or datetime.fromtimestamp(stat.st_mtime) != row.last_modified:
            raise ValueError("Rescan the file first.")
        remaining = original[2]
        while remaining > 0:
            if cancelled.is_set():
                return None, None
            started = time.monotonic()
            block = stream.read(min(CHUNK, remaining))
            if not block:
                raise ValueError("Incomplete read.")
            digest.update(block)
            remaining -= len(block)
            delay = len(block) / (CHUNK * rate) - (time.monotonic() - started)
            if delay > 0 and cancelled.wait(delay):
                return None, None
        if file_identity(os.fstat(stream.fileno())) != original or identity(safe_path(path)) != original:
            raise ValueError("Source changed during hashing.")
    return digest.hexdigest(), original


async def hash_files(uid, payload, save):
    from app.core import jobs
    cancelled = current_job.get().cancelled
    async with jobs.async_session_maker() as db:
        total = (await workload(db, uid))["candidates"]
    progress = dict(files_total=total, files_scanned=0, failed=0, errors=[])
    after = 0
    while not cancelled.is_set():
        async with jobs.async_session_maker() as db:
            page = (await db.execute(select(File.id, File.file_path, File.file_size, File.last_modified,
                File.source_identity).where(*candidates(uid), File.id > after).order_by(File.id).limit(100))).all()
        if not page:
            break
        for row in page:
            if cancelled.is_set():
                break
            after = row.id
            progress["current_file"] = Path(row.file_path).name
            await save(progress)
            try:
                value, original = await asyncio.to_thread(read_digest, row, cancelled, payload["rate"])
                if cancelled.is_set():
                    break
            except (OSError, ValueError, RuntimeError):
                progress["failed"] += 1
                if len(progress["errors"]) < 50:
                    progress["errors"].append(f"File #{row.id} unavailable or changed. Check the mount and rescan.")
                value = original = None
            async with jobs.async_session_maker() as db:
                await db.execute(update(File).where(File.id == row.id, File.user_id == uid, File.file_path == row.file_path)
                                 .values(content_sha256=value, hash_identity=original))
                await db.commit()
            progress["files_scanned"] += 1
    progress.pop("current_file", None)
    await save(progress, force=True)
    outcome = "cancelled" if cancelled.is_set() else "completed_with_errors" if progress["failed"] else "completed"
    checked = progress["files_scanned"] - progress["failed"]
    return {"message": f"Hashed {checked} candidates. Open Storage in Files to review exact copies."}, outcome


def current_members(rows):
    """Suppress changed or missing files even before the next scan."""
    members = []
    for row in rows:
        try:
            path = safe_path(row.file_path)
            stat = path.lstat()
            if not row.hash_identity or file_identity(stat) != row.hash_identity:
                continue
            members.append(dict(id=row.id, path=row.file_path, linked=stat.st_nlink > 1))
        except (ValueError, OSError, RuntimeError):
            continue
    return members


async def report(db, uid, offset):
    groups = (await db.execute(select(File.content_sha256, File.file_size, func.count().label("copies")).where(
        *eligibility(uid), File.content_sha256.is_not(None)).group_by(File.file_size, File.content_sha256)
        .having(func.count() > 1).order_by(File.file_size.desc(), File.content_sha256).offset(offset).limit(11))).all()
    items = []
    for group in groups[:10]:
        rows = (await db.execute(select(File.id, File.file_path, File.hash_identity).where(*eligibility(uid),
            File.file_size == group.file_size, File.content_sha256 == group.content_sha256).order_by(File.id)
            .limit(100))).all()
        members = await asyncio.to_thread(current_members, rows)
        if len(members) < 2:
            continue
        # A hard link may have siblings outside the catalog. Do not count it
        # as recoverable space or recommend deleting it.
        independent = sum(not member["linked"] for member in members)
        items.append(dict(sha256=group.content_sha256, size=group.file_size, files=members,
                          potential_bytes=max(0, independent - 1) * group.file_size,
                          limited=group.copies > 100))
    return dict(items=items, more=len(groups) > 10, **await workload(db, uid))
