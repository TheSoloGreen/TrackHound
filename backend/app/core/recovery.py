"""Write-ahead edit evidence and explicitly reviewed, single-worker restores."""
import asyncio
import hashlib
from contextlib import contextmanager, ExitStack
import errno
import os
import logging
from pathlib import Path
from threading import Lock
import shutil
import stat
import sys
import tempfile

from fastapi import HTTPException
from sqlalchemy import select

from app.config import get_settings
from app.core import media_access
from app.core.job_context import current_job
from app.models.engine import reserve_sqlite_writer
from app.models.entities import EditRecord, MediaFile

logger = logging.getLogger(__name__)
_review_hash_lock = Lock()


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


def preserve_exclusive(source, destination, expected=None, digest=None):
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
                    if digest is not None:
                        digest.update(chunk)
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
            await reserve_sqlite_writer(db)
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


class ChecksumMismatch(ValueError):
    """The file bytes do not match the checksum recorded at edit time."""


@contextmanager
def _pinned_reader(path, expected, label, *, refresh_on_open=False):
    if path.resolve(strict=True) != path:
        raise ValueError(f"Redirected {label}")
    _check_copy(path.lstat(), expected, label)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        current = _check_copy(os.fstat(stream.fileno()), expected, f"opened {label}", allow_mtime=refresh_on_open)
        _check_copy(path.lstat(), current, label)
        yield stream, current
        _check_copy(os.fstat(stream.fileno()), current, f"hashed {label}")
    _check_copy(path.lstat(), current, f"verified {label}")
    if path.resolve(strict=True) != path:
        raise ValueError(f"Redirected {label}")


def _verify_digest(stream, digest, label):
    if not digest or hashlib.file_digest(stream, "sha256").hexdigest() != digest:
        raise ChecksumMismatch(f"{label} SHA-256 mismatch")


def check_content(path, expected, digest):
    """Confirmation, cleanup and restore never accept a different timestamp."""
    with _pinned_reader(path, expected, str(path)) as (stream, current):
        _verify_digest(stream, digest, str(path))
    return current


def verify_installed_files(source, expected, output_digest, backup, saved, backup_digest, *, require_hash=False):
    """Snapshot the pair, then bind any new timestamp to both pre-install digests."""
    files = [(source, expected, output_digest, "installed output")]
    if backup is not None:
        files.append((backup, saved, backup_digest, "installed backup"))
    observed = []
    for path, recorded, digest, label in files:
        if not recorded or not digest or path.resolve(strict=True) != path:
            raise ValueError(f"Missing evidence or redirected {label}")
        actual = _check_copy(path.lstat(), recorded, label, allow_mtime=True)
        observed.append(actual)
        require_hash = require_hash or actual != recorded
    if require_hash:
        # Opening a share can itself refresh mtime. Accept at most one new
        # value per file, before either read. Pin both files for both hashes.
        with ExitStack() as stack:
            readers = []
            for i, (path, recorded, digest, label) in enumerate(files):
                stream, opened = stack.enter_context(_pinned_reader(
                    path, observed[i], label, refresh_on_open=observed[i] == recorded))
                observed[i] = opened
                readers.append((stream, digest, label))
                if opened != recorded:
                    job = current_job.get()
                    backup_log.info("Media job=%s checking late %s mtime by SHA-256 path=%r expected=%s actual=%s",
                                    job.job_id if job else None, label, str(path), recorded, opened)
            for reader in readers:
                _verify_digest(*reader)
    for (path, recorded, _, label), actual in zip(files, observed, strict=True):
        if path.resolve(strict=True) != path:
            raise ValueError(f"Redirected {label}")
        _check_copy(path.lstat(), actual, label)
        if actual != recorded:
            backup_log.info("Verified late %s mtime by SHA-256 path=%r expected=%s actual=%s",
                            label, str(path), recorded, actual)
    return observed[0], observed[1] if backup is not None else None


def verify_install(entry, before, after, *, require_hash=False):
    """Bind analysis to the exact output and backup of this job."""
    evidence = entry.evidence
    source = Path(entry.path)
    expected = evidence["output"]
    backup = Path(entry.path + ".bak")
    try:
        if before[:3] != expected[:3] or after[:3] != expected[:3] or (before != after and after == expected):
            raise ValueError("Unexpected identity during analysis")
        output, saved = verify_installed_files(
            source, expected, evidence["output_sha256"], backup, evidence["backup_identity"],
            evidence["backup_sha256"], require_hash=require_hash)
        if output != after:
            raise ValueError("Identity changed during verification")
        return dict(evidence, output=output, backup_identity=saved)
    except (ValueError, OSError, RuntimeError) as exc:
        logger.exception("Installed edit verification failed job=%s path=%s expected=%s before=%s after=%s",
                         entry.job_id, source, expected, before, after)
        raise HTTPException(409, "Edited file or backup changed. Preserve both and review manually.") from exc


def review_key(action, entry, file_id, actual, backup):
    """Bind each action independently to the owned edit, catalog target and reviewed files."""
    e = entry.evidence
    evidence = (action, entry.user_id, entry.id, entry.kind, entry.stage, file_id, entry.path, actual, backup,
                e["original"], e.get("output"), e.get("backup_identity"), e.get("scanned"),
                e.get("backup_sha256"), e.get("output_sha256"))
    return hashlib.sha256(str(evidence).encode()).hexdigest()


def cleanup_eligible(entry, media, actual):
    from app.core.analyzer import FAILED_ANALYSIS
    e = entry.evidence
    return bool(entry.stage == "completed" and actual and actual == e.get("output") == media.source_identity
                and media.analysis_version != FAILED_ANALYSIS and e.get("scanned")
                and e.get("output_sha256") and e.get("backup_sha256") and e.get("backup_identity"))


def availability(entry):
    """A user-requested existence check. Never authorize an edit or follow a link."""
    source = Path(entry.path)

    def state(path, expected):
        try:
            if (not source.is_relative_to(media_access.MEDIA_ROOT) or source.suffix.lower() != ".mkv"
                    or source.parent.resolve(strict=True) != source.parent):
                return "unavailable"
            try:
                info = path.lstat()
            except FileNotFoundError:
                return "not_found"
            if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
                return "linked"
            return "found" if _identity(info) == expected else "different"
        except (OSError, ValueError, RuntimeError):
            return "unavailable"

    e = entry.evidence
    backup = Path(str(source) + ".bak")
    return {"source": state(source, e.get("output")),
            "backup": state(backup, e.get("backup_identity", e.get("original")))
                      if e.get("backup") == str(backup) else "unrecorded"}


def _check_private_directory(path, fd):
    info = os.fstat(fd)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o022 or not os.path.samestat(info, path.lstat())
            or path.resolve(strict=True) != path):
        raise PermissionError(errno.EPERM, "Cannot isolate backup in a protected directory")


def delete_verified_backup(entry, media, reviewed, confirmed_backup=None):
    """Never unlink a shared .bak name. Isolate it and verify again before disposal."""
    from app.core.audio_fixer import _edit_lock
    source = Path(entry.path)
    backup = Path(entry.path + ".bak")
    e = entry.evidence
    if confirmed_backup is None:
        confirmed_backup = e.get("backup_identity")
    with _edit_lock:
        if not cleanup_eligible(entry, media, reviewed) or validate_restore(entry, confirmed_backup) != reviewed:
            raise HTTPException(409, "Edit or backup changed. Review again.")
        directory = fd = None
        try:
            if not sys.platform.startswith("linux"):
                raise HTTPException(409, "Verified deletion requires the Linux container.")
            with _recovery_check(entry, "Edited file"):
                check_content(source, reviewed, e["output_sha256"])
            with _recovery_check(entry, "Backup"):
                check_content(backup, confirmed_backup, e["backup_sha256"])
            try:
                directory = Path(tempfile.mkdtemp(prefix=".trackhound-", dir=source.parent))
                fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                _check_private_directory(directory, fd)
            except OSError as exc:
                backup_log.exception("Cannot secure cleanup directory edit=%s directory=%s errno=%s",
                                     entry.id, directory, exc.errno)
                raise HTTPException(409, "Permission denied during cleanup. Cannot secure a private directory. "
                                    "The backup was not moved. Check mount access and permissions.") from exc
            isolated = directory / "original.bak"
            checkpoint("deleting", entry.id, temporary=str(isolated))
            if validate_restore(entry, confirmed_backup) != reviewed or directory.resolve(strict=True) != directory:
                raise ValueError("Path changed before cleanup")
            _check_private_directory(directory, fd)
            try:
                _install_missing(backup, isolated, confirmed_backup, destination_fd=fd)
            except (OSError, ValueError, RuntimeError) as exc:
                backup_log.exception("Protected move failed edit=%s backup=%r isolated=%r errno=%s",
                                     entry.id, str(backup), str(isolated), getattr(exc, "errno", None))
                denied = isinstance(exc, PermissionError) or getattr(exc, "errno", None) == errno.EROFS
                reason = "Permission denied during protected move." if denied else "Protected move failed."
                raise HTTPException(409, reason + " No deletion attempted. Preserve the edited file and check both "
                                    "backup paths in edit history. The mount must support a safe move.") from exc
            # A swapped file must survive even if another process raced the rename.
            with _recovery_check(entry, "Isolated backup"):
                check_content(isolated, confirmed_backup, e["backup_sha256"])
            with _recovery_check(entry, "Edited file"):
                check_content(source, reviewed, e["output_sha256"])
            _check_private_directory(directory, fd)
            if source.resolve(strict=True) != source or not get_settings().media_writes_enabled:
                raise ValueError("Source or permission changed")
            _check_copy(os.stat(isolated.name, dir_fd=fd, follow_symlinks=False),
                        confirmed_backup, "isolated backup")
            os.unlink(isolated.name, dir_fd=fd)
            checkpoint("deleted", entry.id, temporary=None)
        except (ValueError, OSError, RuntimeError) as exc:
            backup_log.exception("Backup cleanup stopped edit=%s directory=%s", entry.id, directory)
            if isinstance(exc, PermissionError) or getattr(exc, "errno", None) == errno.EROFS:
                raise HTTPException(409, "Permission denied during cleanup. Check mount access, private directory "
                                         "permissions and the backup paths in edit history.") from exc
            raise HTTPException(409, "Cleanup stopped. Check the original and temporary backup paths in edit history.") from exc
        finally:
            if fd is not None:
                os.close(fd)
            if directory:
                try:
                    directory.rmdir()  # Never recursively remove unexpected contents.
                except OSError:
                    logger.warning("Inspect retained cleanup directory %s", directory)


@contextmanager
def _recovery_check(entry, label):
    """Keep OS details in the server log and distinguish actionable failures in Jobs."""
    try:
        yield
    except (OSError, RuntimeError, ValueError) as exc:
        backup_log.exception("Recovery check failed edit=%s component=%s path=%r errno=%s expected_output=%s "
                             "expected_backup=%s", entry.id, label, entry.path, getattr(exc, "errno", None),
                             entry.evidence.get("output"), entry.evidence.get("backup_identity"))
        if isinstance(exc, FileNotFoundError):
            detail = f"{label} is missing. Check the mount and the paths in edit history."
        elif isinstance(exc, PermissionError) or getattr(exc, "errno", None) == errno.EROFS:
            detail = f"Permission denied for {label.lower()}. Check the container and mount permissions."
        elif isinstance(exc, ChecksumMismatch):
            detail = f"{label} changed. The SHA-256 checksum differs from the edit record. Preserve both files."
        elif isinstance(exc, (ValueError, BackupVerificationError)):
            detail = f"{label} changed or is unsafe. Preserve both files and review manually."
        else:
            detail = f"Could not verify {label.lower()}. Check the mount and container log."
        raise HTTPException(409, detail) from exc


def recovery_files(entry, *, confirmed_backup=None):
    """Review drift against the journal, or enforce an exact previously confirmed identity."""
    source = Path(entry.path)
    backup = Path(str(source) + ".bak")
    evidence = entry.evidence
    if not get_settings().media_writes_enabled:
        raise HTTPException(403, "Media editing is disabled by the server administrator.")
    if (entry.kind not in ("remove_audio", "language_tag", "default_audio") or entry.stage not in ("completed", "interrupted", "review")
            or evidence.get("backup") != str(backup) or not evidence.get("output")):
        raise HTTPException(409, "This edit has no eligible backup.")
    recorded = evidence.get("backup_identity", evidence.get("original"))
    for expected in (recorded, evidence.get("original"), evidence["output"]):
        if not isinstance(expected, list) or len(expected) != 4 or any(type(value) is not int for value in expected):
            raise HTTPException(409, "This edit has incomplete file identity records. Preserve the backup.")
    with _recovery_check(entry, "Media path"):
        if (source.suffix.lower() != ".mkv" or not source.is_relative_to(media_access.MEDIA_ROOT)
                or source.resolve(strict=False) != source):
            raise ValueError("Unsafe source path")
        if not stat.S_ISDIR(source.parent.stat().st_mode):
            raise ValueError("Expected a media directory")
        if not os.access(source.parent, os.W_OK | os.X_OK):
            raise PermissionError(errno.EACCES, "Cannot write to media folder")
    with _recovery_check(entry, "Backup"):
        saved = _check_copy(backup.lstat(), recorded, "backup", allow_mtime=True)
        if confirmed_backup is not None and confirmed_backup != saved:
            raise ValueError(f"Backup changed after review: {saved}")
        if not os.access(backup, os.R_OK):
            raise PermissionError(errno.EACCES, "Cannot read backup")
        if saved != recorded:
            if not evidence.get("backup_sha256") or not evidence.get("backup_identity"):
                raise HTTPException(409, "Backup timestamp changed. This edit has no recorded checksum to verify it. "
                                         "Preserve the backup and review manually.")
            if confirmed_backup is None:
                # Never update the journal from a preview. The worker checks the
                # confirmed identity and hashes the backup again before acting.
                if not _review_hash_lock.acquire(blocking=False):
                    raise HTTPException(409, "Another backup checksum is being verified. Please retry shortly.")
                try:
                    check_content(backup, saved, evidence["backup_sha256"])
                finally:
                    _review_hash_lock.release()
                backup_log.info("Verified late backup mtime by SHA-256 edit=%s recorded=%s verified=%s",
                                entry.id, recorded, saved)
    if not get_settings().media_writes_enabled:
        raise HTTPException(403, "Media editing is disabled by the server administrator.")
    with _recovery_check(entry, "Edited file"):
        if source.resolve(strict=False) != source:
            raise ValueError("Media path redirected during verification")
        try:
            info = source.lstat()
        except FileNotFoundError:
            actual = None  # A restore may create a missing file. Cleanup always needs the scanned output.
        else:
            actual = _check_copy(info, evidence["output"], "edited file")
            if not os.access(source, os.W_OK):
                raise PermissionError(errno.EACCES, "Cannot write edited file")
    with _recovery_check(entry, "Backup"):
        _check_copy(backup.lstat(), saved, "reviewed backup")
    return actual, saved


def validate_restore(entry, confirmed_backup=None):
    # Without an explicit confirmation, require the exact journal identity.
    if confirmed_backup is None:
        confirmed_backup = entry.evidence.get("backup_identity", entry.evidence["original"])
    return recovery_files(entry, confirmed_backup=confirmed_backup)[0]


def _install_missing(copy, source, staged, *, destination_fd=None):
    """Publish verified bytes in one operation, never opening the live path for writing."""
    def link_if_allowed():
        if destination_fd is not None:
            raise OSError(errno.ENOTSUP, "Atomic move without replacement is unavailable")
        os.link(copy, source)

    _check_copy(copy.lstat(), staged, "staged restore")
    if os.name == "nt":
        copy.rename(source)  # Windows refuses an existing destination.
    elif sys.platform == "linux":
        # os.rename replaces existing targets on POSIX. Linux exposes no-replace
        # through libc, including on shares where hard links are unavailable.
        import ctypes
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is None:
            link_if_allowed()
        else:
            at_fdcwd, rename_noreplace = -100, 1
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            rename.restype = ctypes.c_int
            target_fd = at_fdcwd if destination_fd is None else destination_fd
            target = source if destination_fd is None else source.name
            if rename(at_fdcwd, os.fsencode(copy), target_fd, os.fsencode(target), rename_noreplace):
                code = ctypes.get_errno()
                if code not in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):
                    raise OSError(code, os.strerror(code))
                link_if_allowed()
    else:
        link_if_allowed()
    if identity(source) != staged:
        raise OSError(errno.EIO, "Restored file identity changed")


def restore(entry, reviewed, confirmed_backup=None):
    from app.core.audio_fixer import _check_remux_space, _probe_mkv, _edit_lock, AudioTrackRemovalError
    source = Path(entry.path)
    backup = Path(str(source) + ".bak")
    saved = Path(str(source) + f".before-restore-{entry.id}")
    if not _edit_lock.acquire(blocking=False):
        raise HTTPException(409, "Another edit is running.")
    try:
        if validate_restore(entry, confirmed_backup) != reviewed:
            raise HTTPException(409, "The target changed after review.")
        with _recovery_check(entry, "Backup"):
            backup_size = backup.lstat().st_size
        _check_remux_space(source.parent, backup_size + (reviewed[2] if reviewed else 0))
        with working_directory(source) as directory:
            copy = directory / "restore.tmp"
            with _recovery_check(entry, "Backup"):
                staged = copy_working_file(backup, copy)
                if entry.evidence.get("backup_sha256"):
                    check_content(copy, staged, entry.evidence["backup_sha256"])
            if copy.stat().st_size != entry.evidence["original"][2] or not _probe_mkv(str(copy)).audio:
                raise HTTPException(409, "Backup verification failed.")
            if identity(copy) != staged or validate_restore(entry, confirmed_backup) != reviewed:
                raise HTTPException(409, "The target changed during restore.")
            checkpoint("restoring", entry.id, saved=str(saved) if reviewed else None)
            if validate_restore(entry, confirmed_backup) != reviewed:
                raise HTTPException(409, "The target changed before replacement.")
            if reviewed:
                retained = preserve_exclusive(source, saved, reviewed)
                if (identity(copy) != staged or identity(saved) != retained or saved.lstat().st_nlink != 1
                        or source.lstat().st_nlink != 1 or validate_restore(entry, confirmed_backup) != reviewed):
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
