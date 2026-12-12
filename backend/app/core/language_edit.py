"""Preview and change a verified MKV language on a disposable working copy."""
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from fastapi import HTTPException

from app.core.analyzer import normalize_language
from app.core.audio_fixer import (_probe_mkv, _edit_lock, _check_remux_space,
                                  AudioTrackRemovalError, DEFAULT_EDIT_TIMEOUT_SECONDS)
from app.core.media_access import get_media_edit_capabilities
from app.core.recovery import checkpoint, identity
from app.core.verification import require_unchanged


def preview(file, track):
    source = Path(file.file_path)
    caps = get_media_edit_capabilities(str(source))
    if not caps.set_default_audio or not caps.remove_audio_tracks:
        raise HTTPException(403, caps.default_audio_reason or caps.track_removal_reason)
    if not track.verified_language:
        raise HTTPException(409, "Verify the spoken language in the catalog first.")
    original = require_unchanged(file)
    try:
        if source.resolve(strict=True) != source:
            raise HTTPException(409, "Review the real media path before editing.")
        if os.path.lexists(str(source) + ".bak"):
            raise HTTPException(409, "Preserve the existing .bak before editing again.")
        _check_remux_space(source.parent, original[2])
        inventory = _probe_mkv(str(source))
    except (AudioTrackRemovalError, OSError) as exc:
        raise HTTPException(409, "Could not verify the MKV or available space. Check server access.") from exc
    index = track.track_index
    if len(inventory.audio) != len(file.audio_tracks) or not 0 <= index < len(inventory.audio):
        raise HTTPException(409, "Track inventory changed. Rescan first.")
    prior = inventory.audio[index][2]
    if normalize_language(prior) == track.verified_language:
        raise HTTPException(409, "The embedded language already matches.")
    evidence = [file.id, file.file_path, file.last_scanned.isoformat(), original, asdict(inventory), index,
                track.verified_language, file.language_reviews]
    return dict(index=index, previous=prior, language=track.verified_language,
                backup=str(source) + ".bak", required_bytes=original[2] + 64*1024*1024,
                key=hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest())


def write_verified_tag(file, track, key):
    if not _edit_lock.acquire(blocking=False):
        raise HTTPException(409, "Another edit is in progress.")
    try:
        plan = preview(file, track)
        if key != plan["key"]:
            raise HTTPException(409, "The language plan is stale. Review it again.")
        source = Path(file.file_path)
        backup = Path(plan["backup"])
        index = track.track_index
        original = require_unchanged(file)
        before = _probe_mkv(str(source))
        with tempfile.TemporaryDirectory(prefix=".trackhound-", dir=source.parent) as directory:
            work = Path(directory) / "audio-tag.tmp"
            record = checkpoint("writing", path=source, kind="language_tag", backup=str(backup),
                                original=original, original_flags=before.defaults, temporary=str(work),
                                track=index, previous=plan["previous"], language=plan["language"])
            shutil.copy2(source, work)
            subprocess.run(["mkvpropedit", str(work), "--edit", f"track:a{index + 1}",
                            "--set", "language=" + plan["language"]], check=True,
                           capture_output=True, timeout=DEFAULT_EDIT_TIMEOUT_SECONDS)
            after = _probe_mkv(str(work))
            if (len(after.audio) != len(before.audio) or after.other_tracks != before.other_tracks
                    or after.chapters != before.chapters or before.defaults != after.defaults
                    or normalize_language(after.audio[index][2]) != plan["language"]
                    or any(a != b if i != index else a[:2] + a[3:] != b[:2] + b[3:]
                           for i, (a, b) in enumerate(zip(before.audio, after.audio)))):
                raise HTTPException(409, "Tag verification failed. The original is unchanged.")
            checkpoint("replacing", record, output=identity(work))
            if (require_unchanged(file) != original or not get_media_edit_capabilities(str(source)).remove_audio_tracks
                    or source.resolve(strict=True) != source):
                raise HTTPException(409, "The source changed during verification.")
            # Keep the same recovery identity on SMB and other filesystems
            # without hard links. A crash at either rename leaves the journal
            # and the original in place for reviewed recovery.
            try:
                os.link(source, backup)
            except FileExistsError:
                raise
            except OSError:
                if os.name == "nt":
                    source.rename(backup)  # exclusive on Windows
                else:
                    with backup.open("xb"):
                        pass
                    if require_unchanged(file) != original:
                        raise HTTPException(409, "Source changed. Inspect the reserved backup.")
                    source.replace(backup)
                if identity(backup) != original or os.path.lexists(source):
                    raise HTTPException(409, "Inspect the preserved backup before further edits.")
                work.rename(source)
            else:
                if identity(backup) != original or require_unchanged(file) != original:
                    raise HTTPException(409, "Media changed. Preserve the backup and inspect the source.")
                work.replace(source)
            checkpoint("completed", record)
    except (AudioTrackRemovalError, subprocess.SubprocessError, OSError, ValueError) as exc:
        raise HTTPException(409, "Tag write failed. Check free space, folder permissions and edit history. Preserve any .bak.") from exc
    finally:
        _edit_lock.release()
