"""Write-ahead edit evidence and explicitly reviewed, single-worker restores."""
import asyncio
from contextlib import contextmanager
import errno
import os
import logging
from pathlib import Path
import shutil
import stat
import sys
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


def _verify_refreshed_copy(source, original, work, stream, opened):
    """Only an unedited copy can be checked directly against the original."""
    if identity(work) != opened or identity(source) != original or original[2] != opened[2]:
        raise OSError(errno.EIO, "File changed before working copy comparison")
    with source.open("rb") as reference:
        if _identity(os.fstat(reference.fileno())) != original:
            raise OSError(errno.EIO, "Unexpected source during working copy comparison")
        remaining = original[2]
        while remaining:
            size = min(remaining, 1024 * 1024)
            chunk = reference.read(size)
            if len(chunk) != size or stream.read(size) != chunk:
                raise OSError(errno.EIO, "Working copy differs from original")
            remaining -= size
        if _identity(os.fstat(reference.fileno())) != original or identity(source) != original:
            raise OSError(errno.EIO, "Source changed during working copy comparison")
    info = os.fstat(stream.fileno())
    if info.st_nlink != 1 or _identity(info) != opened or identity(work) != opened:
        raise OSError(errno.EIO, "Working copy changed during comparison")
    logger.info("Verified identical working copy after timestamp refresh for %s", work)


def match_permissions(source, work, expected, *, unedited_original=None):
    """Fixed-mode shares can deny even a no-op chmod to the creating user."""
    mode = source.stat().st_mode & 0o777
    closed = identity(work)
    if closed[:3] != expected[:3]:
        raise OSError(errno.EIO, "Working file changed before checking permissions")
    with work.open("rb") as stream:
        fd = stream.fileno()
        info = os.fstat(fd)
        opened = _identity(info)
        if opened[:3] != expected[:3] or info.st_nlink != 1:
            raise OSError(errno.EINVAL, "Unexpected working file or link")
        if closed != expected or opened != expected:
            if unedited_original is None:
                raise OSError(errno.EINVAL, "Working file timestamp changed")
            _verify_refreshed_copy(source, unedited_original, work, stream, opened)
        if info.st_mode & 0o777 != mode:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, mode)
            else:
                os.chmod(work, mode)
            if os.fstat(fd).st_mode & 0o777 != mode:
                raise OSError(errno.EPERM, "Working file permissions do not match the source")
    return opened


def copy_working_file(source, work):
    """Copy bytes strictly. Some remote mounts forbid setting explicit times."""
    with source.open("rb") as stream, open(work, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as dest:
        original = _identity(os.fstat(stream.fileno()))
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
    if identity(source) != original:
        raise OSError(errno.EIO, "Source changed during copy")
    expected = match_permissions(source, work, written, unedited_original=original)
    if identity(work) != expected:
        raise OSError(errno.EIO, "Working copy changed during staging")
    return expected


backup_log = logging.getLogger("uvicorn.error.trackhound.backup")


class BackupVerificationError(OSError):
    """Controlled diagnostic safe for Jobs, without paths or native error text."""

    def __init__(self, detail):
        self.detail = detail
        super().__init__(errno.EIO, detail)


def _check_copy(info, expected, label, *, allow_mtime=False):
    actual = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
    changes = [field for field, a, b in zip(("device", "inode", "size", "mtime_ns"), actual, expected, strict=True)
               if a != b and not (allow_mtime and field == "mtime_ns")]
    if not stat.S_ISREG(info.st_mode):
        changes.append("file type")
    if info.st_nlink != 1:
        changes.append("link count")
    if changes:
        backup_log.error("%s expected=%s actual=%s links=%s", label, expected, actual, info.st_nlink)
        raise BackupVerificationError(f"{label} changed ({', '.join(changes)})")
    return actual


def preserve_exclusive(source, destination, expected=None):
    """Create an independent recovery copy. Never reuse or overwrite an existing name."""
    from app.core.audio_fixer import _check_remux_space
    job = current_job.get()
    job_id = job.job_id if job else None
    stage = "source check"
    try:
        original = expected if expected is not None else identity(source)
        _check_copy(source.lstat(), original, "source")
        _check_remux_space(destination.parent, original[2])
        flags = getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(source, flags | os.O_RDONLY), "rb") as stream:
            src = os.fstat(stream.fileno())
            _check_copy(src, original, "opened source")
            mode = stat.S_IMODE(src.st_mode) & 0o777
            stage = "exclusive create"
            with os.fdopen(os.open(destination, flags | os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as dest:
                fd = dest.fileno()
                created = os.fstat(fd)
                target = [created.st_dev, created.st_ino, original[2], 0]
                if target[:2] == original[:2]:
                    raise BackupVerificationError("Backup shares the source identity")
                stage = "copy"
                shutil.copyfileobj(stream, dest, length=1024 * 1024)
                dest.flush()
                stage = "permissions"
                if hasattr(os, "fchmod") and os.fstat(fd).st_mode & 0o777 != mode:
                    os.fchmod(fd, mode)
                stage = "sync"
                os.fsync(fd)
                written = _check_copy(os.fstat(fd), target, "written backup", allow_mtime=True)
            # A share may finalize mtime on close or first read. Never adopt a
            # different file. Compare every byte before trusting the new time.
            stage = "reopen"
            _check_copy(destination.lstat(), written, "closed backup", allow_mtime=True)
            with os.fdopen(os.open(destination, flags | os.O_RDONLY), "rb") as reader:
                info = os.fstat(reader.fileno())
                saved = _check_copy(info, written, "reopened backup", allow_mtime=True)
                if hasattr(os, "fchmod") and info.st_mode & 0o777 != mode:
                    raise BackupVerificationError("Backup permissions differ from source")
                _check_copy(destination.lstat(), saved, "backup path")
                _check_copy(os.fstat(stream.fileno()), original, "source after copy")
                stage = "byte comparison"
                stream.seek(0)
                remaining = original[2]
                while remaining:
                    size = min(remaining, 1024 * 1024)
                    chunk = stream.read(size)
                    if len(chunk) != size or reader.read(size) != chunk:
                        raise BackupVerificationError("Backup content differs from source")
                    remaining -= size
                _check_copy(os.fstat(reader.fileno()), saved, "verified backup")
            _check_copy(os.fstat(stream.fileno()), original, "verified source")
        stage = "final identity check"
        _check_copy(source.lstat(), original, "source path")
        _check_copy(destination.lstat(), saved, "backup path")
        backup_log.info("Media job=%s verified independent copy bytes=%s path=%r", job_id, saved[2], str(destination))
        return saved
    except (OSError, ValueError) as exc:
        if isinstance(exc, OSError):
            exc.backup_stage = stage
        backup_log.exception("Media job=%s backup stage=%s source=%r destination=%r errno=%s error=%r",
                             job_id, stage, str(source), str(destination), getattr(exc, "errno", None), exc)
        raise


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


def _install_missing(copy, source, staged):
    """Publish verified bytes in one operation, never opening the live path for writing."""
    _check_copy(copy.lstat(), staged, "staged restore")
    if os.name == "nt":
        copy.rename(source)  # Windows refuses an existing destination.
    elif sys.platform == "linux":
        # os.rename replaces existing targets on POSIX. Linux exposes no-replace
        # through libc, including on shares where hard links are unavailable.
        import ctypes
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is None:
            os.link(copy, source)
        else:
            at_fdcwd, rename_noreplace = -100, 1
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            if rename(at_fdcwd, os.fsencode(copy), at_fdcwd, os.fsencode(source), rename_noreplace):
                code = ctypes.get_errno()
                if code not in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):
                    raise OSError(code, os.strerror(code))
                os.link(copy, source)
    else:
        os.link(copy, source)
    if identity(source) != staged:
        raise OSError(errno.EIO, "Restored file identity changed")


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
        _check_remux_space(source.parent, backup.stat().st_size + (reviewed[2] if reviewed else 0))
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
                retained = preserve_exclusive(source, saved, reviewed)
                if (identity(copy) != staged or identity(saved) != retained or saved.lstat().st_nlink != 1
                        or source.lstat().st_nlink != 1 or validate_restore(entry) != reviewed):
                    raise HTTPException(409, "The file changed during restore. Inspect the retained copy.")
                copy.replace(source)
            elif identity(copy) != staged:
                raise HTTPException(409, "The working copy changed during restore.")
            else:
                _install_missing(copy, source, staged)
            checkpoint("restored", entry.id)
    except (OSError, AudioTrackRemovalError, ValueError) as exc:
        logging.getLogger(__name__).exception("Unable to restore edit %s", entry.id)
        raise HTTPException(409, "Restore failed. Preserve the backup and inspect the source and any retained copy. Check free space and directory permissions.") from exc
    finally:
        _edit_lock.release()
    return str(saved) if reviewed else None
