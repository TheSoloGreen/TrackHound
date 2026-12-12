"""Utilities for updating and pruning MKV audio tracks."""

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Lock

from app.core.analyzer import normalize_language
from app.core.recovery import checkpoint, identity
from app.core.audio_roles import select_main_track

_edit_lock = Lock()
logger = logging.getLogger(__name__)
PROBE_TIMEOUT_SECONDS = 30
DEFAULT_EDIT_TIMEOUT_SECONDS = 60
REMUX_TIMEOUT_SECONDS = 3600


class AudioTrackRemovalError(RuntimeError):
    """Raised when an audio track removal request cannot be completed safely."""


@dataclass(frozen=True)
class AudioTrackRemovalResult:
    """Result metadata for an MKV audio track removal operation."""

    kept_track_indices: list[int]
    removed_track_indices: list[int]
    backup_path: str | None


def find_track_index_for_language(audio_tracks: list[dict], language: str) -> int | None:
    """Select a suitable main track, avoiding commentary and audio description."""
    return select_main_track(audio_tracks, language)


def set_default_track_by_index(file_path: str, audio_tracks: list[dict], track_index: int) -> bool:
    """Set the provided audio track index as default for an MKV file."""
    if not _edit_lock.acquire(blocking=False):
        return False
    try:
        return _set_default_track_by_index(file_path, audio_tracks, track_index)
    finally:
        _edit_lock.release()


def _set_default_track_by_index(file_path: str, audio_tracks: list[dict], track_index: int) -> bool:
    if Path(file_path).suffix.lower() != ".mkv":
        return False

    if shutil.which("mkvpropedit") is None or shutil.which("mkvmerge") is None:
        return False

    valid_indexes = sorted(
        {
            track.get("index")
            for track in audio_tracks
            if isinstance(track.get("index"), int)
        }
    )
    if track_index not in valid_indexes or valid_indexes != list(range(len(valid_indexes))):
        return False
    try:
        inventory = _probe_mkv(file_path)
        if len(inventory.audio_ids) != len(valid_indexes):
            return False
    except AudioTrackRemovalError:
        return False

    command = ["mkvpropedit", file_path]
    for idx in valid_indexes:
        command.extend(["--edit", f"track:a{idx + 1}", "--set", "flag-default=0"])
    command.extend(["--edit", f"track:a{track_index + 1}", "--set", "flag-default=1"])

    try:
        record = checkpoint("writing", path=file_path, kind="default_audio",
                            original_flags=inventory.defaults, target=track_index)
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=DEFAULT_EDIT_TIMEOUT_SECONDS)
        probe = subprocess.run(["mkvmerge", "-J", file_path], check=True, capture_output=True,
                               text=True, timeout=PROBE_TIMEOUT_SECONDS)
        audio = [track for track in json.loads(probe.stdout).get("tracks", []) if track.get("type") == "audio"]
        verified = len(audio) == len(valid_indexes) and [index for index, track in enumerate(audio)
            if track.get("properties", {}).get("default_track")] == [track_index]
        checkpoint("completed" if verified else "review", record)
        return verified
    except (subprocess.SubprocessError, OSError, ValueError, TypeError):
        return False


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
            timeout=PROBE_TIMEOUT_SECONDS,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise AudioTrackRemovalError("Unable to inspect MKV tracks with mkvmerge.") from exc

    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        raise AudioTrackRemovalError("mkvmerge returned invalid JSON while inspecting tracks.") from exc

    inventory = _Inventory([], [], [], [])
    defaults = []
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
    return _Inventory(inventory.audio_ids, inventory.audio, inventory.other_tracks, inventory.chapters, tuple(defaults))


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

    inventory = _probe_mkv(file_path)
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
) -> AudioTrackRemovalResult:
    """Serialize edits within the single-worker application process."""
    if not _edit_lock.acquire(blocking=False):
        raise AudioTrackRemovalError("Another media edit is in progress. Try again when it finishes.")
    try:
        return _remove_unwanted_audio_tracks(file_path, audio_tracks, keep_track_indices, keep_backup=keep_backup)
    except OSError as exc:
        raise AudioTrackRemovalError("Unable to access the media file, create temporary output, or clean up an edit.") from exc
    finally:
        _edit_lock.release()


def _remove_unwanted_audio_tracks(
    file_path: str,
    audio_tracks: list[dict],
    keep_track_indices: list[int],
    *,
    keep_backup: bool,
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
    source_stat = source.stat()

    kept_indices, removed_indices, inventory = _build_audio_track_id_selection(
        file_path, audio_tracks, keep_track_indices
    )
    if not removed_indices:
        return AudioTrackRemovalResult(
            kept_track_indices=kept_indices,
            removed_track_indices=[],
            backup_path=None,
        )

    backup_path = source.with_suffix(source.suffix + ".bak") if keep_backup else None
    if backup_path and (backup_path.exists() or backup_path.is_symlink()):
        raise AudioTrackRemovalError("A .bak file already exists. Preserve or move that backup before editing again.")
    _check_remux_space(source.parent, source_stat.st_size)
    # Exclusive creation avoids collisions with another run or an existing file.
    fd, temporary_name = tempfile.mkstemp(prefix=".trackhound-", suffix=".mkv", dir=source.parent)
    os.close(fd)
    temporary_output = Path(temporary_name)
    command = [
        "mkvmerge",
        "-o",
        str(temporary_output),
        "--audio-tracks",
        ",".join(str(inventory.audio_ids[i]) for i in kept_indices),
        str(source),
    ]

    backup_reserved = False
    source_moved = False
    try:
        record = checkpoint("writing", path=source, kind="remove_audio", original=identity(source),
                            backup=str(backup_path) if backup_path else None,
                            original_flags=inventory.defaults, temporary=str(temporary_output))
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=REMUX_TIMEOUT_SECONDS)
        if not temporary_output.stat().st_size:
            raise AudioTrackRemovalError("The remuxed file is empty. The original was retained.")
        output = _probe_mkv(str(temporary_output))
        if (
            output.audio != [inventory.audio[i] for i in kept_indices]
            or output.other_tracks != inventory.other_tracks
            or output.chapters != inventory.chapters
        ):
            raise AudioTrackRemovalError("The remuxed file failed verification. The original was retained.")
        current_stat = source.stat()
        if (source_stat.st_ino, source_stat.st_size, source_stat.st_mtime_ns) != (current_stat.st_ino, current_stat.st_size, current_stat.st_mtime_ns):
            raise AudioTrackRemovalError("The source file changed during remuxing. Rescan before editing again.")
        shutil.copymode(source, temporary_output)
        checkpoint("replacing", record, output=identity(temporary_output))
        if identity(source) != [source_stat.st_dev, source_stat.st_ino, source_stat.st_size, source_stat.st_mtime_ns]:
            raise AudioTrackRemovalError("The source changed during remuxing. Rescan before editing again.")
        if backup_path:
            # Reserve without overwriting any existing backup, including symlinks.
            with backup_path.open("xb"):
                pass
            backup_reserved = True
            source.replace(backup_path)
            source_moved = True
            temporary_output.replace(source)
        else:
            temporary_output.replace(source)
    except subprocess.SubprocessError as exc:
        raise AudioTrackRemovalError("Audio-track removal failed or timed out. The original was retained.") from exc
    except OSError as exc:
        if source_moved and backup_path:
            try:
                if source.exists():
                    raise FileExistsError("A different file now occupies the source path")
                backup_path.replace(source)
            except OSError as restore_error:
                raise AudioTrackRemovalError(
                    f"Replacement and automatic restoration failed. The original is preserved at {backup_path}."
                ) from restore_error
        elif backup_reserved and backup_path:
            backup_path.unlink()
        raise AudioTrackRemovalError("Unable to replace media file. The original was retained or restored.") from exc
    finally:
        try:
            temporary_output.unlink(missing_ok=True)
        except OSError:
            logger.warning("Unable to remove remux temporary output: %s", temporary_output)

    checkpoint("completed", record)
    return AudioTrackRemovalResult(
        kept_track_indices=kept_indices,
        removed_track_indices=removed_indices,
        backup_path=str(backup_path) if backup_path else None,
    )
