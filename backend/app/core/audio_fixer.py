"""Utilities for updating and pruning MKV audio tracks."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
import errno
import hashlib
import json
import logging
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from threading import Lock

from app.core.analyzer import normalize_language
from app.core.job_context import current_job
from app.core.recovery import (BackupVerificationError, checkpoint, copy_working_file, identity, match_permissions,
                               preserve_exclusive, verify_installed_files, working_directory)
from app.core.audio_roles import audio_role, select_main_track

_edit_lock = Lock()
logger = logging.getLogger(__name__)
PROBE_TIMEOUT_SECONDS = 30
DEFAULT_EDIT_TIMEOUT_SECONDS = 60
REMUX_TIMEOUT_SECONDS = 3600


class AudioTrackRemovalError(RuntimeError):
    """Raised when an audio track removal request cannot be completed safely."""


@contextmanager
def edit_step(operation, source, backup=None):
    """Keep OS details in the server log and safe, actionable context in Jobs."""
    try:
        yield
    except OSError as exc:
        code = errno.errorcode.get(exc.errno, "OS error")
        job = current_job.get()
        if not hasattr(exc, "backup_stage"):  # Recovery logs the specific stage and traceback.
            logger.exception("Media edit job=%s operation=%s source=%s backup=%s errno=%s (%s)",
                             job.job_id if job else None, operation, source, backup, exc.errno, code)
        reason = f"{code} ({exc.errno}, {os.strerror(exc.errno)})" if exc.errno else code
        if isinstance(exc, BackupVerificationError):
            reason = exc.detail
        elif not exc.errno:
            reason = "an unnumbered OS error. Check the container log"
        if hasattr(exc, "backup_stage"):
            reason = f"{reason} (stage: {exc.backup_stage})"
        advice = {
            errno.EPERM: "Check file ownership and mount permissions.",
            errno.EACCES: "Check file and folder permissions.",
            errno.ENOSPC: "Check free space for both staging and backup.",
            errno.EROFS: "Check whether the media mount is read-only.",
            errno.EEXIST: "An existing path cannot be overwritten.",
        }.get(exc.errno, "")
        if backup:
            advice = f"{advice} Preserve any backup at {backup}.".strip()
        raise AudioTrackRemovalError(f"{operation} failed with {reason}. {advice}".strip()) from exc


@dataclass(frozen=True)
class AudioTrackRemovalResult:
    """Result metadata for an MKV audio track removal operation."""

    kept_track_indices: list[int]
    removed_track_indices: list[int]
    backup_path: str | None


def find_track_index_for_language(audio_tracks: list[dict], language: str) -> int | None:
    """Select a suitable main track, avoiding commentary and audio description."""
    return select_main_track(audio_tracks, language)


def _check_source(source, expected):
    if (source.resolve(strict=True) != source or source.stat().st_nlink != 1
            or identity(source) != expected):
        raise AudioTrackRemovalError("Source changed, linked or unsafe. Review and rescan before editing.")


def _check_staged(work, expected, stage, info=None, *, settling=False, expected_links=1):
    """Compare one stat result, including type and link count, without following links."""
    info = work.lstat() if info is None else info
    actual = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
    fields = ("device", "inode", "size", "mtime_ns")
    changes = [name for name, old, new in zip(fields, expected, actual, strict=True)
               if old != new and not (settling and name == "mtime_ns")]
    if not stat.S_ISREG(info.st_mode):
        changes.append("file type")
    if info.st_nlink != expected_links:
        changes.append("link count")
    if changes:
        job = current_job.get()
        logger.error("Media edit job=%s stage=%s path=%s changed=%s expected=%s actual=%s links=%s",
                     job.job_id if job else None, stage, work, changes, expected, actual, info.st_nlink)
        raise AudioTrackRemovalError(
            f"Staged output changed during verification ({stage}: {', '.join(changes)}). "
            "The original was retained. Preserve any backup.")
    return actual


def _digest(stream, size):
    stream.seek(0)
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        chunk = stream.read(min(1024 * 1024, remaining))
        if not chunk:
            raise OSError(errno.EIO, "Short read while fingerprinting staged output")
        digest.update(chunk)
        remaining -= len(chunk)
    return digest.digest()


def _run_writer(command, timeout, **kwargs):
    subprocess.run(command, check=True, capture_output=True, text=command[0] == "mkvmerge", timeout=timeout, **kwargs)


def _corroborate_hash(source, original, command, timeout, size, fingerprint):
    """An unstable first pass may have read rewritten bytes. Reproduce the edit independently."""
    if sys.platform != "linux":
        raise AudioTrackRemovalError("Cannot independently verify a staged timestamp change (after hash: mtime_ns) "
                                     "outside the Linux container. The original was retained.")
    _check_source(source, original)
    _check_remux_space(source.parent, max(size, original[2]))
    remux = command[0] == "mkvmerge"
    # Never publish or unlink a verification copy by a shared name. The
    # anonymous file disappears when its last descriptor closes.
    with tempfile.TemporaryFile(dir=source.parent, prefix=".trackhound-check-") as reference:
        fd = reference.fileno()
        reservation = os.fstat(fd)
        expected = [reservation.st_dev, reservation.st_ino, 0, reservation.st_mtime_ns]

        def check_reference(stage, *, settling=True):
            return _check_staged(f"verification copy for {source}", expected, stage, os.fstat(fd),
                                 settling=settling, expected_links=0)

        check_reference("reference reservation")
        if not remux:
            # mkvpropedit needs another unedited copy, never a copy of the suspect output.
            with source.open("rb") as reader:
                _check_staged(source, original, "reference input", os.fstat(reader.fileno()))
                shutil.copyfileobj(reader, reference, length=1024 * 1024)
                reference.flush()
                _check_staged(source, original, "reference input", os.fstat(reader.fileno()))
            expected[2] = original[2]
        check_reference("reference before writer")
        repeat = command.copy()
        repeat[2 if remux else 1] = f"/proc/self/fd/{fd}"
        _run_writer(repeat, timeout, pass_fds=(fd,))
        os.fsync(fd)
        expected[2] = size
        # The verification copy may also see a late timestamp. Require a
        # matching digest on every pass and one complete, stable read.
        for attempt in range(2):
            expected = check_reference("reference output")
            if _digest(reference, size) != fingerprint:
                raise AudioTrackRemovalError(
                    "Staged content differs from the independent edit (after hash: mtime_ns, SHA-256 mismatch). "
                    "The original was retained.")
            if check_reference("reference hash", settling=attempt == 0) == expected:
                break
            logger.warning("Verification copy mtime changed for %r. Rechecking once.", str(source))
        _check_source(source, original)


def write_and_probe_staged(work, created, probe, command, timeout, *, source, original):
    """Pin the working file before writing so the first post-write open can refresh SMB metadata."""
    with edit_step("Synchronizing the staged MKV", work):
        # A newly closed, empty mkstemp reservation has no payload yet.
        empty = created[2] == 0
        _check_staged(work, created, "before writer", settling=empty)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(work, flags), "rb") as stream:
            fd = stream.fileno()
            opened = _check_staged(work, created, "open before writer", os.fstat(fd), settling=empty)
            _check_staged(work, opened, "before writer")
            with edit_step(f"Starting {command[0]}", work):
                _run_writer(command, timeout)
            # The writer may change size and timestamp, never the file identity.
            first = os.fstat(fd)
            pinned = [*created[:2], first.st_size, first.st_mtime_ns]
            _check_staged(work, pinned, "writer close", first)
            _check_staged(work, pinned, "writer close")
            if not first.st_size:
                raise AudioTrackRemovalError("The remuxed file is empty. The original was retained.")
            if os.name == "posix":
                os.fsync(fd)
            _check_staged(work, pinned, "before hash", os.fstat(fd))
            _check_staged(work, pinned, "before hash")
            fingerprint = _digest(stream, first.st_size)
            hashed = _check_staged(work, pinned, "after hash", os.fstat(fd), settling=True)
            seen = _check_staged(work, pinned, "after hash", settling=True)
            unstable = hashed != pinned or seen != pinned
            if unstable:
                job = current_job.get()
                logger.warning("Media edit job=%s staged mtime changed during initial hash path=%r "
                               "before=%s descriptor=%s path_mtime=%s. Reproducing edit to verify SHA-256",
                               job.job_id if job else None, str(work), pinned[3], hashed[3], seen[3])
                with edit_step("Independently verifying the staged MKV", work):
                    _corroborate_hash(source, original, command, timeout, first.st_size, fingerprint)
            # Reopen before probing so remote attributes can refresh. Only mtime
            # may settle here. Never retry or adopt a new identity during a probe.
            previous = seen[3]
            for _ in range(5):
                time.sleep(0.1)
                with os.fdopen(os.open(work, flags), "rb") as reader:
                    sample = _check_staged(work, pinned, "settling", os.fstat(reader.fileno()), settling=True)
                current = _check_staged(work, pinned, "settling", settling=True)
                if previous == sample[3] == current[3]:
                    break
                logger.warning("Staged mtime settling before probe for %s: %s -> %s -> %s",
                               work, previous, sample[3], current[3])
                previous = current[3]
            else:
                raise AudioTrackRemovalError("Staged mtime did not stabilize before verification. The original was retained.")
            # A same-size rewrite can land in the same filesystem clock tick
            # as the writer. Always read back through a fresh, pinned descriptor.
            with os.fdopen(os.open(work, flags), "rb") as reader:
                _check_staged(work, current, "before rehash", os.fstat(reader.fileno()))
                _check_staged(work, current, "before rehash")
                if _digest(reader, first.st_size) != fingerprint:
                    logger.error("Staged content changed while settling %s", work)
                    raise AudioTrackRemovalError("Staged content changed before verification. The original was retained.")
                _check_staged(work, current, "after rehash", os.fstat(reader.fileno()))
            _check_staged(work, current, "after rehash")
            if unstable:
                logger.warning("Media edit job=%s initial SHA-256 verified by independent edit and stable rehash path=%r",
                               job.job_id if job else None, str(work))
            _check_staged(work, current, "before probe", os.fstat(fd))
            _check_staged(work, current, "before probe")
            inventory = probe(str(work))
            _check_staged(work, current, "after probe")
            _check_staged(work, current, "after probe", os.fstat(fd))
        _check_staged(work, current, "reader close")
        return current, inventory, fingerprint


def _verify_late_timestamp(work, output, fingerprint):
    """Accept one late mtime refresh only on the same, byte-identical staged file."""
    current = _check_staged(work, output, "before replacement", settling=True)
    if current == output:
        return output
    job = current_job.get()
    job_id = job.job_id if job else None
    logger.warning("Media edit job=%s late staged mtime path=%r old=%s new=%s checking SHA-256",
                   job_id, str(work), output[3], current[3])
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(work, flags), "rb") as reader:
        fd = reader.fileno()
        _check_staged(work, current, "before final hash", os.fstat(fd))
        _check_staged(work, current, "before final hash")
        if _digest(reader, current[2]) != fingerprint:
            logger.error("Media edit job=%s staged SHA-256 mismatch before replacement path=%r", job_id, str(work))
            raise AudioTrackRemovalError(
                "Staged content changed before replacement (SHA-256 mismatch). "
                "The original was retained. Preserve any backup.")
        _check_staged(work, current, "after final hash", os.fstat(fd))
    _check_staged(work, current, "after final hash")
    logger.warning("Media edit job=%s late staged mtime verified by SHA-256 path=%r", job_id, str(work))
    return current


def publish_verified(source, work, backup, original, record, output, fingerprint):
    """Keep the original reachable throughout replacement, even on shares without links."""
    with edit_step("Checking the original and staged output", source):
        _check_staged(work, output, "before backup")
        _check_source(source, original)
    with edit_step("Creating or verifying the exclusive backup", source, backup):
        backup_hash = hashlib.sha256()
        saved = preserve_exclusive(source, backup, original, backup_hash) if backup else None
    output_digest = fingerprint.hex()
    backup_digest = backup_hash.hexdigest() if backup else None
    checkpoint("replacing", record, output=output, backup_identity=saved,
               output_sha256=output_digest, backup_sha256=backup_digest)
    with edit_step("Rechecking files before replacement", source, backup):
        refreshed = _verify_late_timestamp(work, output, fingerprint)
        if refreshed != output:
            # Recovery and automatic scans must see the exact identity installed.
            checkpoint("replacing", record, output=refreshed, backup_identity=saved)
            output = refreshed
        if (identity(source) != original
                or source.resolve(strict=True) != source
                or source.stat().st_nlink != 1
                or (backup and (identity(backup) != saved or backup.lstat().st_nlink != 1))):
            raise AudioTrackRemovalError("File changed before replacement. Inspect the source and backup.")
        _check_staged(work, output, "before replacement")
    with edit_step("Atomic replacement of the original", source, backup):
        work.replace(source)
    try:
        installed, retained = verify_installed_files(
            source, output, output_digest, backup, saved, backup_digest, require_hash=True)
    except (OSError, ValueError, RuntimeError) as exc:
        job = current_job.get()
        logger.exception("Media edit job=%s post-replacement verification failed edit=%s source=%r "
                         "backup=%r expected_output=%s expected_backup=%s",
                         job.job_id if job else None, record, str(source), str(backup), output, saved)
        raise AudioTrackRemovalError(
            "The file was replaced, but verification failed before the catalog refresh. "
            "Preserve the edited file and any backup. Check the container log before retrying.") from exc
    checkpoint("completed", record, output=installed, backup_identity=retained)
    return installed


def set_default_track_by_index(file_path: str, audio_tracks: list[dict], track_index: int,
                               *, expected_identity=None, verified_output=None, raise_on_error=False) -> bool:
    """Stage the flag edit and verify the full inventory before replacing the source."""
    source = Path(file_path)
    backup = Path(str(source) + ".bak")
    if not _edit_lock.acquire(blocking=False):
        if raise_on_error:
            raise AudioTrackRemovalError("Another media edit is in progress.")
        return False
    try:
        if source.suffix.lower() != ".mkv" or not shutil.which("mkvpropedit"):
            raise AudioTrackRemovalError("Default edits require an MKV file and mkvpropedit.")
        if os.path.lexists(backup):
            raise AudioTrackRemovalError("A .bak file already exists. Preserve it before editing again.")
        original = identity(source) if expected_identity is None else expected_identity
        _check_source(source, original)
        before = verify_inventory(file_path, audio_tracks, [track_index])
        _check_remux_space(source.parent, 2 * original[2])
        flags = tuple(i == track_index for i in range(len(before.audio)))
        with working_directory(source) as directory:
            work = directory / "default.tmp"
            record = checkpoint("writing", path=source, kind="default_audio", backup=str(backup),
                                original=original, original_flags=before.defaults, target=track_index,
                                temporary=str(work))
            with edit_step("Preparing the default-audio working copy", source):
                created = copy_working_file(source, work)
            command = ["mkvpropedit", str(work)]
            for i, flag in enumerate(flags):
                command.extend(["--edit", f"track:a{i + 1}", "--set", f"flag-default={int(flag)}"])
            output, after, fingerprint = write_and_probe_staged(
                work, created, _probe_mkv, command, DEFAULT_EDIT_TIMEOUT_SECONDS, source=source, original=original)
            if after != replace(before, defaults=flags):
                checkpoint("review", record)
                raise AudioTrackRemovalError("Default-audio verification failed on the working copy. The original was retained.")
            output = publish_verified(source, work, backup, original, record, output, fingerprint)
            if verified_output is not None:
                verified_output.extend(output)
            return True
    except (AudioTrackRemovalError, subprocess.SubprocessError, OSError, ValueError, TypeError) as exc:
        if not isinstance(exc.__cause__, OSError):
            logger.warning("Default edit failed for %s", source, exc_info=True)
        if raise_on_error:
            if isinstance(exc, AudioTrackRemovalError):
                raise
            if isinstance(exc, subprocess.SubprocessError):
                raise AudioTrackRemovalError("mkvpropedit failed or timed out on the default-audio working copy.") from exc
            raise AudioTrackRemovalError("Default-audio staging or cleanup failed. Check the log and edit history.") from exc
        return False
    finally:
        _edit_lock.release()


def set_default_track_by_language(file_path: str, audio_tracks: list[dict], language: str) -> bool:
    """Set a suitable main track matching the language as default for an MKV file."""
    target_index = find_track_index_for_language(audio_tracks, language)
    if target_index is None:
        return False
    return set_default_track_by_index(file_path, audio_tracks, target_index)


def _track_language_tokens(track: dict) -> set[str]:
    """Return normalized language tokens that can match user keep settings."""
    tokens: set[str] = set()
    language = track.get("language")
    language_raw = track.get("language_raw")

    normalized = normalize_language(language)
    if normalized:
        tokens.add(normalized.lower())

    if language_raw:
        raw = str(language_raw).lower().strip()
        tokens.add(raw)
        normalized_raw = normalize_language(raw)
        if normalized_raw:
            tokens.add(normalized_raw.lower())
        elif raw == "und":
            tokens.add("und")
    elif language is None:
        tokens.add("und")
    if not normalize_language(language) and not normalize_language(language_raw):
        tokens.add("und")  # Unrecognized tags also need review before removal.

    return tokens


def _normalize_keep_languages(keep_languages: list[str] | None) -> set[str]:
    """Normalize user keep language settings to comparable tokens."""
    if keep_languages is None:
        keep_languages = ["en", "und"]

    normalized: set[str] = set()
    for language in keep_languages:
        raw = (language or "").lower().strip()
        if not raw:
            continue
        if raw == "und":
            normalized.add("und")
            continue
        code = normalize_language(raw)
        if code:
            normalized.add(code.lower())
    return normalized


def build_keep_audio_track_indices(
    audio_tracks: list[dict], keep_languages: list[str] | None = None
) -> list[int]:
    """Select audio track indexes to keep from language settings.

    Defaults are intentionally conservative for TrackHound's main use case:
    keep English plus undefined (`und`) tracks because undefined could be
    English or otherwise valuable until the user reviews it.
    """
    normalized_keep_languages = _normalize_keep_languages(keep_languages)
    keep_indexes: list[int] = []

    for track in sorted(audio_tracks, key=lambda item: item.get("index", 0)):
        track_index = track.get("index")
        if not isinstance(track_index, int):
            continue
        if _track_language_tokens(track) & normalized_keep_languages:
            keep_indexes.append(track_index)

    return keep_indexes


@dataclass(frozen=True)
class _Inventory:
    audio_ids: list[int]
    audio: list[tuple]
    other_tracks: list[tuple]
    chapters: list[int]
    defaults: tuple = ()
    roles: tuple = ()
    channels: tuple = ()


def _probe_mkv(file_path: str) -> _Inventory:
    """Compare stream metadata independently of IDs renumbered during remux."""
    if shutil.which("mkvmerge") is None:
        raise AudioTrackRemovalError("mkvmerge is not installed or not on PATH.")

    try:
        result = subprocess.run(
            ["mkvmerge", "-J", file_path],
            check=True,
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS, encoding="utf-8",
        )
    except (subprocess.SubprocessError, OSError) as exc:
        logger.exception("Failed to inspect MKV tracks for %s", file_path)
        raise AudioTrackRemovalError("Unable to inspect MKV tracks with mkvmerge.") from exc

    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        raise AudioTrackRemovalError("mkvmerge returned invalid JSON while inspecting tracks.") from exc

    inventory = _Inventory([], [], [], [])
    defaults, roles, channels = [], [], []
    seen = set()
    try:
        for track in payload["tracks"]:
            track_id = track["id"]
            if type(track_id) is not int or track_id < 0 or track_id in seen:
                raise ValueError
            seen.add(track_id)
            props = track.get("properties", {})
            signature = (
                track["type"], props.get("codec_id", track.get("codec")),
                props.get("language"), props.get("track_name"),
            )
            if track["type"] == "audio":
                roles.append((bool(props.get("flag_commentary")), bool(props.get("flag_visual_impaired"))))
                channels.append(props.get("audio_channels"))
                defaults.append(bool(props.get("default_track", True)))
                inventory.audio_ids.append(track_id)
                inventory.audio.append(signature)
            else:
                inventory.other_tracks.append(signature)
        for chapter in payload.get("chapters", []):
            count = chapter["num_entries"]
            if type(count) is not int or count < 0:
                raise ValueError
            inventory.chapters.append(count)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise AudioTrackRemovalError("Invalid MKV track or chapter metadata.") from exc
    return _Inventory(inventory.audio_ids, inventory.audio, inventory.other_tracks, inventory.chapters, tuple(defaults),
                      tuple(roles), tuple(channels))


def _check_remux_space(directory: Path, source_size: int) -> None:
    # The original stays on this volume. Reserve room for a full second
    # copy plus container overhead even if removal should shrink the file.
    required = source_size + 64 * 1024 * 1024
    try:
        free = shutil.disk_usage(directory).free
    except OSError as exc:
        raise AudioTrackRemovalError("Unable to check free space on the media volume.") from exc
    if free < required:
        raise AudioTrackRemovalError(
            f"Insufficient free space for remux. Need {required:,} bytes, have {free:,} bytes."
        )


def verify_inventory(file_path, tracks, retained):
    inventory = _probe_mkv(file_path)
    ordered = sorted(tracks, key=lambda t: t["index"])
    if [t["index"] for t in ordered] != list(range(len(inventory.audio))):
        raise AudioTrackRemovalError("Audio tracks do not match the scan. Rescan before editing.")
    main = set()
    for i, track in enumerate(ordered):
        _, _, language, title = inventory.audio[i]
        raw = track.get("language_raw")
        if (("title" in track and (track["title"] or "") != (title or ""))
                or ("language_raw" in track and normalize_language(raw) != normalize_language(language))
                or ("is_default" in track and inventory.defaults and track["is_default"] != inventory.defaults[i])
                or (inventory.channels and inventory.channels[i] and track.get("channels")
                    and int(track["channels"]) != inventory.channels[i])):
            raise AudioTrackRemovalError("Audio metadata differs from the scan. Review the file.")
        role = audio_role(dict(track, title=title or track.get("title")))
        if role == "main":
            if inventory.roles and any(inventory.roles[i]):
                raise AudioTrackRemovalError("MKV flags identify commentary or descriptive audio. Review manually.")
            main.add(i)
    if not main.intersection(retained):
        raise AudioTrackRemovalError("Keep a main dialogue track. Commentary and supplementary audio cannot replace it.")
    return inventory


def _build_audio_track_id_selection(
    file_path: str, audio_tracks: list[dict], keep_track_indices: list[int]
) -> tuple[list[int], list[int], _Inventory]:
    """Map TrackHound audio indexes to mkvmerge track IDs."""
    valid_track_indices = sorted(
        {
            track.get("index")
            for track in audio_tracks
            if isinstance(track.get("index"), int)
        }
    )
    keep_track_indices = sorted(set(keep_track_indices))

    if not keep_track_indices:
        raise AudioTrackRemovalError("At least one audio track must be kept.")

    unknown_indices = sorted(set(keep_track_indices) - set(valid_track_indices))
    if unknown_indices:
        raise AudioTrackRemovalError(
            f"Requested audio track indexes do not exist: {unknown_indices}."
        )

    inventory = verify_inventory(file_path, audio_tracks, keep_track_indices)
    if valid_track_indices != list(range(len(valid_track_indices))) or len(inventory.audio_ids) != len(valid_track_indices):
        raise AudioTrackRemovalError(
            "The file's audio tracks do not match the stored analysis. Rescan the file first."
        )

    removed_track_indices = [
        index for index in valid_track_indices if index not in keep_track_indices
    ]
    return keep_track_indices, removed_track_indices, inventory


def remove_unwanted_audio_tracks(
    file_path: str,
    audio_tracks: list[dict],
    keep_track_indices: list[int],
    *,
    keep_backup: bool = True,
    expected_identity=None,
    default_index=None, languages=None,
) -> AudioTrackRemovalResult:
    """Serialize edits within the single-worker application process."""
    if not _edit_lock.acquire(blocking=False):
        raise AudioTrackRemovalError("Another media edit is in progress. Try again when it finishes.")
    try:
        with edit_step("Staging the audio removal", file_path):
            return _remove_unwanted_audio_tracks(file_path, audio_tracks, keep_track_indices, keep_backup=keep_backup,
                                                  expected_identity=expected_identity, default_index=default_index,
                                                  languages=languages or {})
    finally:
        _edit_lock.release()


def _remove_unwanted_audio_tracks(
    file_path: str,
    audio_tracks: list[dict],
    keep_track_indices: list[int],
    *,
    keep_backup: bool,
    expected_identity, default_index, languages,
) -> AudioTrackRemovalResult:
    """Remux an MKV with only the selected audio tracks kept.

    This uses mkvmerge to write a new file next to the source, then replaces the
    source only after mkvmerge succeeds. By default the original file is retained
    as `<filename>.bak` as a fallback.
    """
    source = Path(file_path)
    if source.suffix.lower() != ".mkv":
        raise AudioTrackRemovalError("Audio track removal currently supports MKV files only.")
    if not source.exists():
        raise AudioTrackRemovalError("Media file does not exist on disk.")
    original = identity(source) if expected_identity is None else expected_identity
    _check_source(source, original)
    source_stat = source.stat()

    kept_indices, removed_indices, inventory = _build_audio_track_id_selection(
        file_path, audio_tracks, keep_track_indices
    )
    if default_index is not None:
        if default_index not in kept_indices or audio_role(next(t for t in audio_tracks if t["index"] == default_index)) != "main":
            raise AudioTrackRemovalError("Choose a retained main track as default.")
    if set(languages) - set(kept_indices) or any(
            not lang or normalize_language(lang) != lang or
            next(t for t in audio_tracks if t["index"] == index).get("verified_language") != lang
            for index, lang in languages.items()):
        raise AudioTrackRemovalError("Only retained tracks with verified languages can be retagged.")
    if not removed_indices and default_index is None and not languages:
        return AudioTrackRemovalResult(
            kept_track_indices=kept_indices,
            removed_track_indices=[],
            backup_path=None,
        )

    backup_path = source.with_suffix(source.suffix + ".bak") if keep_backup else None
    if backup_path and (backup_path.exists() or backup_path.is_symlink()):
        raise AudioTrackRemovalError("A .bak file already exists. Preserve or move that backup before editing again.")
    _check_remux_space(source.parent, source_stat.st_size * (2 if keep_backup else 1))
    # Exclusive creation avoids collisions with another run or an existing file.
    fd, temporary_name = tempfile.mkstemp(prefix=".trackhound-", suffix=".mkv", dir=source.parent)
    try:
        reservation = os.fstat(fd)
        created = [reservation.st_dev, reservation.st_ino, 0, reservation.st_mtime_ns]
    finally:
        os.close(fd)
    temporary_output = Path(temporary_name)
    command = [
        "mkvmerge",
        "-o",
        str(temporary_output),
        "--deterministic", secrets.token_hex(16),  # Unique per edit, shared only with its verification pass.
        "--audio-tracks",
        ",".join(str(inventory.audio_ids[i]) for i in kept_indices),
    ]
    expected_audio = [inventory.audio[i] for i in kept_indices]
    expected_flags = tuple(inventory.defaults[i] for i in kept_indices) if inventory.defaults else ()
    for i in kept_indices:
        tid = inventory.audio_ids[i]
        if default_index is not None:
            command.extend(["--default-track-flag", f"{tid}:{int(i == default_index)}"])
        if i in languages:
            command.extend(["--language", f"{tid}:{languages[i]}"])
    command.append(str(source))
    if default_index is not None:
        expected_flags = tuple(i == default_index for i in kept_indices)

    try:
        record = checkpoint("writing", path=source, kind="remove_audio", original=original,
                            kept=kept_indices, default_index=default_index, languages=languages,
                            backup=str(backup_path) if backup_path else None,
                            original_flags=inventory.defaults, temporary=str(temporary_output))
        staged, output, fingerprint = write_and_probe_staged(
            temporary_output, created, _probe_mkv, command, REMUX_TIMEOUT_SECONDS, source=source, original=original)
        for position, index in enumerate(kept_indices):
            if index in languages and position < len(output.audio):
                raw = output.audio[position][2]
                if normalize_language(raw) != languages[index]:
                    raise AudioTrackRemovalError("Language tag verification failed. The original was retained.")
                track = expected_audio[position]
                expected_audio[position] = (*track[:2], raw, *track[3:])
        if (
            output.audio != expected_audio
            or (inventory.defaults and output.defaults != expected_flags)
            or output.roles != tuple(inventory.roles[i] for i in kept_indices if inventory.roles)
            or output.channels != tuple(inventory.channels[i] for i in kept_indices if inventory.channels)
            or output.other_tracks != inventory.other_tracks
            or output.chapters != inventory.chapters
        ):
            raise AudioTrackRemovalError("The remuxed file failed verification. The original was retained.")
        current_stat = source.stat()
        if (source_stat.st_ino, source_stat.st_size, source_stat.st_mtime_ns) != (current_stat.st_ino, current_stat.st_size, current_stat.st_mtime_ns):
            raise AudioTrackRemovalError("The source file changed during remuxing. Rescan before editing again.")
        _check_staged(temporary_output, staged, "before matching permissions")
        with edit_step("Matching remux output permissions", source):
            match_permissions(source, temporary_output, staged)
        publish_verified(source, temporary_output, backup_path, original, record, staged, fingerprint)
    except subprocess.SubprocessError as exc:
        logger.exception("mkvmerge failed for %s", source)
        raise AudioTrackRemovalError("Audio-track removal failed or timed out. The original was retained.") from exc
    finally:
        try:
            remaining = temporary_output.lstat()
            if (remaining.st_dev, remaining.st_ino) == (reservation.st_dev, reservation.st_ino):
                temporary_output.unlink(missing_ok=True)
            else:
                logger.warning("Leaving unrelated file at replaced temporary path %s", temporary_output)
        except FileNotFoundError:
            pass
        except OSError:
            logger.warning("Unable to remove remux temporary output: %s", temporary_output, exc_info=True)

    return AudioTrackRemovalResult(
        kept_track_indices=kept_indices,
        removed_track_indices=removed_indices,
        backup_path=str(backup_path) if backup_path else None,
    )
