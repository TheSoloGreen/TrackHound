"""Preview and change a verified MKV language on a disposable working copy."""
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import logging
import subprocess

from fastapi import HTTPException

from app.core.analyzer import normalize_language
from app.core.audio_fixer import (_probe_mkv, write_and_probe_staged, publish_verified, _edit_lock, _check_remux_space,
                                  AudioTrackRemovalError, DEFAULT_EDIT_TIMEOUT_SECONDS)
from app.core.media_access import get_media_edit_capabilities
from app.core.recovery import checkpoint, copy_working_file, working_directory
from app.core.verification import require_unchanged


def preview(file, track):
    source = Path(file.file_path)
    caps = get_media_edit_capabilities(str(source))
    if not caps.set_default_audio or not caps.remove_audio_tracks:
        raise HTTPException(403, caps.default_audio_reason or caps.track_removal_reason)
    if not track.verified_language:
        raise HTTPException(409, "Verify the spoken language in the catalog first.")
    if any(r["status"] == "active" and r["index"] != track.track_index for r in file.language_reviews or []):
        raise HTTPException(409, "Writing this tag would invalidate another verified track. Review those decisions first.")
    original = require_unchanged(file)
    try:
        if source.resolve(strict=True) != source or source.stat().st_nlink != 1:
            raise HTTPException(409, "Review the real media path before editing.")
        if os.path.lexists(str(source) + ".bak"):
            raise HTTPException(409, "Preserve the existing .bak before editing again.")
        _check_remux_space(source.parent, 2 * original[2])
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
                backup=str(source) + ".bak", required_bytes=2 * original[2] + 64*1024*1024,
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
        with working_directory(source) as directory:
            work = directory / "audio-tag.tmp"
            record = checkpoint("writing", path=source, kind="language_tag", backup=str(backup),
                                original=original, original_flags=before.defaults, temporary=str(work),
                                track=index, previous=plan["previous"], language=plan["language"])
            created = copy_working_file(source, work)
            command = ["mkvpropedit", str(work), "--edit", f"track:a{index + 1}",
                       "--set", "language=" + plan["language"]]
            output, after, fingerprint = write_and_probe_staged(
                work, created, _probe_mkv, command, DEFAULT_EDIT_TIMEOUT_SECONDS, source=source, original=original)
            if (len(after.audio) != len(before.audio) or after.other_tracks != before.other_tracks
                    or after.channels != before.channels or after.roles != before.roles
                    or after.chapters != before.chapters or before.defaults != after.defaults
                    or normalize_language(after.audio[index][2]) != plan["language"]
                    or any(a != b if i != index else a[:2] + a[3:] != b[:2] + b[3:]
                           for i, (a, b) in enumerate(zip(before.audio, after.audio)))):
                raise HTTPException(409, "Tag verification failed. The original is unchanged.")
            if (require_unchanged(file) != original or not get_media_edit_capabilities(str(source)).remove_audio_tracks
                    or source.resolve(strict=True) != source):
                raise HTTPException(409, "The source changed during verification.")
            publish_verified(source, work, backup, original, record, output, fingerprint)
    except AudioTrackRemovalError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        logging.getLogger(__name__).exception("Unable to edit language tag for file %s", file.id)
        raise HTTPException(409, "Tag write failed. Check free space, folder permissions and edit history. Preserve any .bak.") from exc
    finally:
        _edit_lock.release()
