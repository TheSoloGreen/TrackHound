"""Utilities for updating and pruning MKV audio tracks."""

from dataclasses import dataclass, replace
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Lock

from app.core.analyzer import normalize_language
from app.core.recovery import checkpoint, identity, preserve_exclusive
from app.core.audio_roles import audio_role, select_main_track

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


def _check_source(source, expected):
    if (source.resolve(strict=True) != source or source.stat().st_nlink != 1
            or identity(source) != expected):
        raise AudioTrackRemovalError("Source changed, linked or unsafe. Review and rescan before editing.")


def publish_verified(source, work, backup, original, record):
    """Keep the original reachable throughout replacement, even on shares without links."""
    output = identity(work)
    _check_source(source, original)
    saved = preserve_exclusive(source, backup) if backup else None
    expected_links = 2 if saved == original else 1
    checkpoint("replacing", record, output=output, backup_identity=saved)
    if (identity(source) != original or identity(work) != output or source.resolve(strict=True) != source
            or source.stat().st_nlink != expected_links
            or (backup and identity(backup) != saved)):
        raise AudioTrackRemovalError("File changed before replacement. Inspect the source and backup.")
    work.replace(source)
    if identity(source) != output:
        raise AudioTrackRemovalError("Unexpected output. Inspect the source and backup.")
    checkpoint("completed", record)
    return output


def set_default_track_by_index(file_path: str, audio_tracks: list[dict], track_index: int,
                               *, expected_identity=None, verified_output=None) -> bool:
    """Stage the flag edit and verify the full inventory before replacing the source."""
    source = Path(file_path)
    backup = Path(str(source) + ".bak")
    if not _edit_lock.acquire(blocking=False):
        return False
    try:
        if source.suffix.lower() != ".mkv" or not shutil.which("mkvpropedit") or os.path.lexists(backup):
            return False
        original = identity(source) if expected_identity is None else expected_identity
        _check_source(source, original)
        before = verify_inventory(file_path, audio_tracks, [track_index])
        _check_remux_space(source.parent, original[2])
        flags = tuple(i == track_index for i in range(len(before.audio)))
        with tempfile.TemporaryDirectory(prefix=".trackhound-", dir=source.parent) as directory:
            work = Path(directory) / "default.tmp"
            record = checkpoint("writing", path=source, kind="default_audio", backup=str(backup),
                                original=original, original_flags=before.defaults, target=track_index,
                                temporary=str(work))
            shutil.copy2(source, work)
            command = ["mkvpropedit", str(work)]
            for i, flag in enumerate(flags):
                command.extend(["--edit", f"track:a{i + 1}", "--set", f"flag-default={int(flag)}"])
            subprocess.run(command, check=True, capture_output=True, timeout=DEFAULT_EDIT_TIMEOUT_SECONDS)
            after = _probe_mkv(str(work))
            if after != replace(before, defaults=flags):
                checkpoint("review", record)
                return False
            output = publish_verified(source, work, backup, original, record)
            if verified_output is not None:
                verified_output.extend(output)
            return True
    except (AudioTrackRemovalError, subprocess.SubprocessError, OSError, ValueError, TypeError):
        logger.warning("Default edit failed for %s", source, exc_info=True)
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
) -> AudioTrackRemovalResult:
    """Serialize edits within the single-worker application process."""
    if not _edit_lock.acquire(blocking=False):
        raise AudioTrackRemovalError("Another media edit is in progress. Try again when it finishes.")
    try:
        return _remove_unwanted_audio_tracks(file_path, audio_tracks, keep_track_indices, keep_backup=keep_backup,
                                              expected_identity=expected_identity)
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
    expected_identity,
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

    try:
        record = checkpoint("writing", path=source, kind="remove_audio", original=original,
                            backup=str(backup_path) if backup_path else None,
                            original_flags=inventory.defaults, temporary=str(temporary_output))
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=REMUX_TIMEOUT_SECONDS)
        if not temporary_output.stat().st_size:
            raise AudioTrackRemovalError("The remuxed file is empty. The original was retained.")
        output = _probe_mkv(str(temporary_output))
        if (
            output.audio != [inventory.audio[i] for i in kept_indices]
            or (inventory.defaults and any(inventory.defaults[i] for i in kept_indices)
                and output.defaults != tuple(inventory.defaults[i] for i in kept_indices))
            or output.roles != tuple(inventory.roles[i] for i in kept_indices if inventory.roles)
            or output.channels != tuple(inventory.channels[i] for i in kept_indices if inventory.channels)
            or output.other_tracks != inventory.other_tracks
            or output.chapters != inventory.chapters
        ):
            raise AudioTrackRemovalError("The remuxed file failed verification. The original was retained.")
        current_stat = source.stat()
        if (source_stat.st_ino, source_stat.st_size, source_stat.st_mtime_ns) != (current_stat.st_ino, current_stat.st_size, current_stat.st_mtime_ns):
            raise AudioTrackRemovalError("The source file changed during remuxing. Rescan before editing again.")
        shutil.copymode(source, temporary_output)
        publish_verified(source, temporary_output, backup_path, original, record)
    except subprocess.SubprocessError as exc:
        raise AudioTrackRemovalError("Audio-track removal failed or timed out. The original was retained.") from exc
    except OSError as exc:
        raise AudioTrackRemovalError(f"Unable to replace media file. Inspect the original and backup at {backup_path}.") from exc
    finally:
        try:
            temporary_output.unlink(missing_ok=True)
        except OSError:
            logger.warning("Unable to remove remux temporary output: %s", temporary_output)

    return AudioTrackRemovalResult(
        kept_track_indices=kept_indices,
        removed_track_indices=removed_indices,
        backup_path=str(backup_path) if backup_path else None,
    )
