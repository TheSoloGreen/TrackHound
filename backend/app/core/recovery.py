"""Write-ahead edit evidence and explicitly reviewed, single-worker restores."""
import asyncio
from contextlib import contextmanager
import errno
import os
import logging
from pathlib import Path
import shutil
import stat
import tempfile

from fastapi import HTTPException
from sqlalchemy import select

from app.config import get_settings
from app.core import media_access
from app.core.job_context import current_job
from app.models.entities import EditRecord, MediaFile

logger = logging.getLogger(__name__)


def identity(path):
    return _identity(Path(path).lstat())


def _identity(info):
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Expected a regular file")
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


@contextmanager
def working_directory(source):
    """A cleanup fault must not mask a failed edit or undo a successful result."""
    from app.core.audio_fixer import edit_step
    with edit_step("Creating the working directory", source):
        directory = tempfile.TemporaryDirectory(prefix=".trackhound-", dir=source.parent)
    try:
        yield Path(directory.name)
    finally:
        try:
            directory.cleanup()
        except OSError:
            logger.warning("Could not clean up working directory %s after editing %s",
                           directory.name, source, exc_info=True)


def match_permissions(source, work, expected):
    """Fixed-mode shares can deny even a no-op chmod to the creating user."""
    mode = source.stat().st_mode & 0o777
    with work.open("rb") as stream:
        fd = stream.fileno()
        info = os.fstat(fd)
        if _identity(info) != expected or info.st_nlink != 1:
            raise OSError(errno.EINVAL, "Unexpected working file or link")
        if info.st_mode & 0o777 != mode:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, mode)
            else:
                os.chmod(work, mode)
            if os.fstat(fd).st_mode & 0o777 != mode:
                raise OSError(errno.EPERM, "Working file permissions do not match the source")


def copy_working_file(source, work):
    """Copy bytes strictly. Some remote mounts forbid setting explicit times."""
    with source.open("rb") as stream, open(work, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as dest:
        shutil.copyfileobj(stream, dest, length=1024 * 1024)
        dest.flush()
        fd = dest.fileno()
        if os.fstat(fd).st_size != os.fstat(stream.fileno()).st_size:
            raise OSError(errno.EIO, "Incomplete working copy")
        if os.name == "posix":
            try:
                shutil.copystat(source, fd)
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.ENOSYS):
                    raise
                logger.warning("Working copy metadata unavailable for %s (%s). Checking permissions separately.",
                               work, exc)
        written = _identity(os.fstat(fd))
    # The server may finalize mtime only when the last write handle closes.
    expected = identity(work)
    if expected[:3] != written[:3]:
        raise OSError(errno.EIO, "Working copy changed during close")
    match_permissions(source, work, expected)
    if identity(work) != expected:
        raise OSError(errno.EIO, "Working copy changed during staging")
    return expected


def preserve_exclusive(source, destination):
    """Create a new link or an independent copy without overwriting an existing path."""
    from app.core.audio_fixer import _check_remux_space
    original = identity(source)
    try:
        os.link(source, destination)
    except FileExistsError:
        raise
    except OSError as exc:
        logger.info("Hard link unavailable for %s (%s). Using an exclusive backup copy.", destination, exc)
        _check_remux_space(destination.parent, original[2])
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(destination, flags, 0o600), "wb") as dest, source.open("rb") as stream:
            created = os.fstat(dest.fileno())
            try:
                shutil.copyfileobj(stream, dest, length=1024 * 1024)
                dest.flush()
                os.fsync(dest.fileno())
                if os.fstat(dest.fileno()).st_size != original[2] or identity(source) != original:
                    raise OSError("Source changed during copy.")
                mode = os.fstat(stream.fileno()).st_mode & 0o777
                if hasattr(os, "fchmod") and os.fstat(dest.fileno()).st_mode & 0o777 != mode:
                    os.fchmod(dest.fileno(), mode)
                    if os.fstat(dest.fileno()).st_mode & 0o777 != mode:
                        raise OSError(errno.EPERM, "Backup permissions do not match the source")
            except OSError:
                # Keep interrupted copies for inspection if their identity is uncertain.
                if os.name != "nt" and os.path.samestat(created, destination.lstat()):
                    destination.unlink()
                raise
        if not os.path.samestat(created, destination.lstat()):
            raise OSError("Destination changed during copy.")
    else:
        if identity(destination) != original:
            raise OSError("Original changed during backup.")
    return identity(destination)


def checkpoint(stage, record_id=None, *, path=None, kind=None, **evidence):
    """Called by native edit threads. Never proceed before a durable commit."""
    job = current_job.get()
    if not job:
        return None  # low-level tools outside the application worker
    from app.core import jobs

    async def save():
        async with jobs.async_session_maker() as db:
            if record_id is None:
                entry = EditRecord(user_id=job.user_id, job_id=job.job_id, path=str(path),
                                   kind=kind, stage=stage, evidence=evidence)
                db.add(entry)
            else:
                entry = await db.get(EditRecord, record_id)
                if not entry or entry.user_id != job.user_id:
                    raise RuntimeError("Missing edit record")
                entry.stage = stage
                entry.evidence = {**entry.evidence, **evidence}
            await db.commit()
            return entry.id

    return asyncio.run_coroutine_threadsafe(save(), job.loop).result()


async def owned_edit(db, user_id, edit_id):
    entry = await db.scalar(select(EditRecord).where(EditRecord.user_id == user_id, EditRecord.id == edit_id))
    if not entry:
        raise HTTPException(404, "Edit record not found.")
    media = await db.scalar(select(MediaFile).where(MediaFile.user_id == user_id, MediaFile.file_path == entry.path))
    if not media:
        raise HTTPException(409, "This file is no longer in your catalog. Review the backup manually.")
    return entry, media


def validate_restore(entry):
    source = Path(entry.path)
    backup = Path(str(source) + ".bak")
    evidence = entry.evidence
    if not get_settings().media_writes_enabled:
        raise HTTPException(403, "Media editing is disabled by the server administrator.")
    if (entry.kind not in ("remove_audio", "language_tag", "default_audio") or entry.stage not in ("completed", "interrupted", "review")
            or evidence.get("backup") != str(backup) or not evidence.get("output")):
        raise HTTPException(409, "This edit has no eligible backup.")
    try:
        if (source.suffix.lower() != ".mkv" or source.resolve(strict=False) != source
                or not source.is_relative_to(media_access.MEDIA_ROOT)
                or identity(backup) != evidence.get("backup_identity", evidence["original"]) or not os.access(source.parent, os.W_OK | os.X_OK)):
            raise ValueError
        try:
            actual = identity(source)
        except FileNotFoundError:
            actual = None
        if actual is not None and (actual != evidence["output"] or not os.access(source, os.W_OK)):
            raise ValueError
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(409, "File or backup changed, inaccessible or outside the media root. Review manually.") from exc
    return actual


def restore(entry, reviewed):
    from app.core.audio_fixer import _check_remux_space, _probe_mkv, _edit_lock, AudioTrackRemovalError
    source = Path(entry.path)
    backup = Path(str(source) + ".bak")
    saved = Path(str(source) + f".before-restore-{entry.id}")
    if not _edit_lock.acquire(blocking=False):
        raise HTTPException(409, "Another edit is running.")
    try:
        if validate_restore(entry) != reviewed:
            raise HTTPException(409, "The target changed after review.")
        _check_remux_space(source.parent, backup.stat().st_size)
        with working_directory(source) as directory:
            copy = directory / "restore.tmp"
            staged = copy_working_file(backup, copy)
            if copy.stat().st_size != entry.evidence["original"][2] or not _probe_mkv(str(copy)).audio:
                raise HTTPException(409, "Backup verification failed.")
            if identity(copy) != staged or validate_restore(entry) != reviewed:
                raise HTTPException(409, "The target changed during restore.")
            checkpoint("restoring", entry.id, saved=str(saved) if reviewed else None)
            if validate_restore(entry) != reviewed:
                raise HTTPException(409, "The target changed before replacement.")
            if reviewed:
                preserve_exclusive(source, saved)
                if identity(copy) != staged or saved.stat().st_size != reviewed[2] or validate_restore(entry) != reviewed:
                    raise HTTPException(409, "The file changed during restore. Inspect the retained copy.")
                copy.replace(source)
            elif identity(copy) != staged:
                raise HTTPException(409, "The working copy changed during restore.")
            elif os.name == "nt":
                copy.rename(source)  # Windows rename fails on existing destinations
            else:
                preserve_exclusive(copy, source)
            checkpoint("restored", entry.id)
    except (OSError, AudioTrackRemovalError, ValueError) as exc:
        logging.getLogger(__name__).exception("Unable to restore edit %s", entry.id)
        raise HTTPException(409, "Restore failed. Preserve the backup and inspect the source and any retained copy. Check free space and directory permissions.") from exc
    finally:
        _edit_lock.release()
    return str(saved) if reviewed else None
