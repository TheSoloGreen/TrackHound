"""Read-only recovery of a known post-rename failure in older combined edits."""

import logging
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select

from app.core import media_access
from app.core.recovery import verify_install
from app.models.entities import EditRecord, Job

logger = logging.getLogger("uvicorn.error.trackhound.backup")
LEGACY_INSTALL_ERROR = "Unexpected output. Inspect the source and backup."


async def pending_install(db, media, user_id):
    """Only the latest owned edit and its original failed job can provide proof."""
    entry = await db.scalar(select(EditRecord).where(
        EditRecord.user_id == user_id, EditRecord.path == media.file_path
    ).order_by(EditRecord.id.desc()).limit(1))
    if not entry or entry.stage != "review" or entry.kind != "remove_audio":
        return None
    job = await db.scalar(select(Job).where(
        Job.id == entry.job_id, Job.user_id == user_id, Job.kind == entry.kind,
        Job.status == "failed", Job.error == LEGACY_INSTALL_ERROR))
    if not job or not isinstance(job.payload, dict) or job.payload.get("file_id") != media.id:
        return None
    request = job.payload.get("request")
    evidence = entry.evidence
    if not isinstance(request, dict) or not isinstance(evidence, dict):
        return None
    indices = request.get("keep_track_indices")
    if (not isinstance(indices, list) or any(type(i) is not int or i < 0 for i in indices)
            or sorted(set(indices)) != evidence.get("kept")
            or request.get("keep_backup") is not True or not request.get("expected_policy_revision")
            or not request.get("expected_last_scanned") or type(request.get("default_track_index")) is not int
            or request["default_track_index"] != evidence.get("default_index")
            or request.get("write_languages") != evidence.get("languages")):
        return None
    return entry


async def record_rescan(db, job, prior, verified):
    """Serialize the final recovery decision with cancellation in the same transaction."""
    active = await db.scalar(select(Job).where(
        Job.id == job.job_id, Job.user_id == job.user_id, Job.kind == "rescan_file"
    ).with_for_update())
    if not active or active.status != "running" or active.cancel_requested or job.cancelled.is_set():
        job.cancelled.set()
        raise HTTPException(409, "Rescan cancelled. The previous edit still needs review.")
    if verified:
        # A later cancel must not report that this committed verification was undone.
        active.result = {"reverified_edit": prior.id}
        prior.stage, prior.evidence = "completed", verified


def recheck_install(entry, before, after, tracks, job_id):
    """Never replay an edit. Require stable analysis and both full pre-rename checksums."""
    e = entry.evidence
    source = Path(entry.path)
    try:
        if (not source.is_relative_to(media_access.MEDIA_ROOT) or source.suffix.lower() != ".mkv"
                or source.resolve(strict=True) != source or e["backup"] != str(source) + ".bak"
                or e.get("saved") or e.get("scanned") or e.get("reverified_by")):
            raise ValueError("Unexpected recovery paths or state")
        for stamp in (e["original"], e["output"], e["backup_identity"]):
            if not isinstance(stamp, list) or len(stamp) != 4 or any(type(n) is not int for n in stamp):
                raise ValueError("Incomplete file identity")
        if (before != after or before == e["output"] or before[:3] != e["output"][:3]
                or e["backup_identity"][2] != e["original"][2]
                or len({tuple(e[k][:2]) for k in ("output", "backup_identity", "original")}) != 3):
            raise ValueError("Expected only a late installed timestamp")
        kept, target, flags, tags = e["kept"], e["default_index"], e["original_flags"], e["languages"]
        if (not isinstance(flags, list) or not all(type(flag) is bool for flag in flags)
                or not kept or any(type(i) is not int or not 0 <= i < len(flags) for i in kept)
                or kept != sorted(set(kept)) or len(kept) >= len(flags)
                or type(target) is not int or target not in kept
                or not isinstance(tags, dict) or set(tags) - {str(i) for i in kept}
                or [t["index"] for t in tracks] != list(range(len(kept)))
                or any(t["is_default"] is not (i == target) for i, t in zip(kept, tracks, strict=True))
                or any(not lang or tracks[kept.index(int(i))]["language"] != lang for i, lang in tags.items())):
            raise ValueError("The scan does not confirm the recorded combined edit")
        verified = verify_install(entry, before, after, require_hash=True)
    except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
        logger.exception("Cannot reverify prior installation edit=%s rescan=%s path=%r", entry.id, job_id, entry.path)
        raise HTTPException(409, "Could not verify the previous edit. Preserve both files and review manually.") from exc
    logger.info("Rescan job=%s verified prior edit=%s original job=%s by SHA-256 and track analysis",
                job_id, entry.id, entry.job_id)
    return dict(verified, scanned=True, reverified_by=job_id)
