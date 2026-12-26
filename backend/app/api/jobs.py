"""Owned job progress, retained outcomes and cancellation."""

import asyncio
import logging
from typing import Annotated, Literal

from pydantic import BaseModel

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.jobs import job_manager, utcnow
from app.core.job_history import jobs_page, timeline
from app.models.database import get_db
from app.models.entities import EditRecord, Job, User
from app.core.recovery import owned_edit, recovery_files, cleanup_eligible, review_key, availability
from app.models.schemas import JobListResponse, JobResponse

router = APIRouter()
logger = logging.getLogger("uvicorn.error.trackhound.backup")


async def catalog_idle(current_user: Annotated[User, Depends(get_current_user)],
                       db: Annotated[AsyncSession, Depends(get_db)]):
    # Use function scope so the coordinated commit finishes before a client
    # receives success and requests fresh catalog data.
    async with job_manager.catalog_mutation(db, current_user.id):
        yield


@router.get("", response_model=JobListResponse)
async def list_jobs(current_user: Annotated[User, Depends(get_current_user)],
                    db: Annotated[AsyncSession, Depends(get_db)],
                    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                    search: str = Query("", max_length=256), attention: bool = False,
                    job_id: int | None = Query(None, ge=1)):
    return await jobs_page(db, current_user.id, offset, limit, search, attention, job_id)


async def owned_job(db, user_id, job_id):
    job = await db.scalar(select(Job).where(Job.id == job_id, Job.user_id == user_id))
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@router.get("/{job_id}", response_model=JobResponse)
async def get_job(job_id: int, current_user: Annotated[User, Depends(get_current_user)],
                  db: Annotated[AsyncSession, Depends(get_db)]):
    page = await jobs_page(db, current_user.id, 0, 1, job_id=job_id)
    if not page.items:
        raise HTTPException(404, "Job not found")
    return page.items[0]


@router.post("/{job_id}/cancel", response_model=JobResponse)
async def cancel_job(job_id: int, current_user: Annotated[User, Depends(get_current_user)],
                     db: Annotated[AsyncSession, Depends(get_db)]):
    async with job_manager.coordination:
        job = await owned_job(db, current_user.id, job_id)
        await db.refresh(job)
        return await job_manager.cancel(db, job)


@router.get("/edits/history")
async def edit_history(current_user: Annotated[User, Depends(get_current_user)],
                       db: Annotated[AsyncSession, Depends(get_db)],
                       offset: int = Query(0, ge=0), job_id: int | None = None,
                       edit_id: int | None = None, file_id: int | None = None):
    uid = current_user.id
    filters = [EditRecord.user_id == uid]
    if edit_id is not None:
        filters.append(EditRecord.id == edit_id)
    if file_id is not None:
        from app.models.entities import MediaFile
        filters.append(EditRecord.path == select(MediaFile.file_path).where(
            MediaFile.user_id == uid, MediaFile.id == file_id).scalar_subquery())
    if job_id is not None:
        job = await owned_job(db, uid, job_id)
        filters.append(or_(EditRecord.job_id == job_id, EditRecord.id == job.payload.get("edit_id"),
                           EditRecord.evidence["reverified_by"].as_integer() == job_id))
    entries = (await db.scalars(select(EditRecord).where(*filters)
        .order_by(EditRecord.id.desc()).offset(offset).limit(26))).all()
    return {"more": len(entries) > 25, "items": await timeline(db, uid, entries[:25])}


@router.get("/edits/{edit_id}/availability")
async def edit_availability(edit_id: int, current_user: Annotated[User, Depends(get_current_user)],
                            db: Annotated[AsyncSession, Depends(get_db)]):
    entry, _ = await owned_edit(db, current_user.id, edit_id)
    await db.commit()
    result = await asyncio.to_thread(availability, entry)
    return {**result, "checked_at": utcnow()}


@router.get("/edits/{edit_id}/review")
async def review_restore(edit_id: int, current_user: Annotated[User, Depends(get_current_user)],
                         db: Annotated[AsyncSession, Depends(get_db)]):
    entry, media = await owned_edit(db, current_user.id, edit_id)
    await db.commit()  # Release the read transaction before a potentially long checksum.
    actual, backup = await asyncio.to_thread(recovery_files, entry)
    return {"checked_at": utcnow(), "delete_key": review_key("delete_backup", entry, media.id, actual, backup) if cleanup_eligible(entry, media, actual) else None,
            "key": review_key("restore", entry, media.id, actual, backup), "missing": actual is None, "size": entry.evidence["original"][2],
            "timestamp_verified": backup != entry.evidence.get("backup_identity", entry.evidence["original"])}


class DeleteBackupRequest(BaseModel):
    key: str
    confirm_delete: Literal[True]


async def _record_rejection(db, user_id, edit_id, file_id, reason):
    """Keep rejected confirmations visible without giving the worker anything to execute."""
    await db.rollback()  # Admission may already have rolled back a conflicting reservation.
    async with job_manager.coordination:
        now = utcnow()
        job = Job(user_id=user_id, kind="delete_backup", status="failed", created_at=now, finished_at=now,
                  payload={"edit_id": edit_id, "file_id": file_id}, result={"rejected": True},
                  error=f"Backup deletion rejected for edit #{edit_id}. {reason}")
        db.add(job)
        await db.flush()
        await job_manager.prune_history(db, user_id)
        await db.commit()
    logger.warning("Backup deletion rejected job=%s edit=%s file=%s reason=%s", job.id, edit_id, file_id, reason)
    return job.id


@router.post("/edits/{edit_id}/delete-backup", response_model=JobResponse, status_code=202)
async def queue_delete_backup(edit_id: int, request: DeleteBackupRequest,
                              current_user: Annotated[User, Depends(get_current_user)],
                              db: Annotated[AsyncSession, Depends(get_db)]):
    user_id, file_id = current_user.id, None
    try:
        entry, media = await owned_edit(db, user_id, edit_id)
        file_id = media.id
        await db.commit()
        actual, backup = await asyncio.to_thread(recovery_files, entry)
        if not cleanup_eligible(entry, media, actual):
            raise HTTPException(409, "Deletion requires a completed edit, a verified scan and both file checksums.")
        if request.key != review_key("delete_backup", entry, media.id, actual, backup):
            raise HTTPException(409, "Backup review expired. Review the edit again.")
        return await job_manager.enqueue(db, user_id, "delete_backup",
            {"edit_id": edit_id, "file_id": file_id, "reviewed": actual, "confirmed_backup": backup, "key": request.key},
            selection=(media.file_path, media.last_scanned))
    except HTTPException as exc:
        if exc.status_code in (401, 404, 503):  # No access, unknown edit or catalog unavailable.
            raise
        job_id = await _record_rejection(db, user_id, edit_id, file_id, exc.detail)
        raise HTTPException(exc.status_code, f"Deletion rejected (job #{job_id}). {exc.detail}", headers=exc.headers) from exc


class RestoreRequest(BaseModel):
    key: str
    confirm: Literal[True]


@router.post("/edits/{edit_id}/restore", response_model=JobResponse, status_code=202)
async def queue_restore(edit_id: int, request: RestoreRequest,
                        current_user: Annotated[User, Depends(get_current_user)],
                        db: Annotated[AsyncSession, Depends(get_db)]):
    entry, media = await owned_edit(db, current_user.id, edit_id)
    await db.commit()
    actual, backup = await asyncio.to_thread(recovery_files, entry)
    if request.key != review_key("restore", entry, media.id, actual, backup):
        raise HTTPException(409, "Restore target changed. Review the backup again.")
    return await job_manager.enqueue(db, current_user.id, "restore",
        {"edit_id": entry.id, "file_id": media.id, "reviewed": actual, "confirmed_backup": backup, "key": request.key},
        selection=(media.file_path, media.last_scanned))


@router.get("/{job_id}/changes")
async def scan_changes(job_id: int, current_user: Annotated[User, Depends(get_current_user)],
                       db: Annotated[AsyncSession, Depends(get_db)],
                       state: Literal["all", "changes", "failed", "missing", "added", "changed", "skipped",
                                      "unchanged", "new", "resolved", "english", "audio"] = "changes",
                       language: str | None = Query(None, pattern="^[a-z]{2}$"),
                       offset: int = Query(0, ge=0)):
    from app.core.scan_history import counts, DETAIL_RUNS
    from app.models.entities import MediaFile, ScanOutcome as Outcome
    job = await owned_job(db, current_user.id, job_id)
    if job.kind != "scan":
        raise HTTPException(404, "Scan not found.")
    filters = [Outcome.job_id == job.id]
    if state == "changes":
        filters.append(Outcome.state.in_(("failed", "missing", "added", "changed")))
    elif state == "new":
        filters.append(Outcome.new_count > 0)
    elif state == "resolved":
        filters.append(Outcome.resolved_count > 0)
    elif state == "audio":
        filters.append(Outcome.audio_added[language].as_boolean().is_(True) if language else Outcome.audio_added.is_not(None))
    elif state == "english":
        filters.append(Outcome.dub_arrived.is_(True))
    elif state != "all":
        filters.append(Outcome.state == state)
    page = select(Outcome).where(*filters).order_by(Outcome.id).offset(offset).limit(51)
    rows = (await db.scalars(page)).all()
    # Resolve links by current account and path. IDs can be reused after a reset.
    from app.core.issue_filters import NEEDS_REVIEW
    files = {path: (file_id, review) for path, file_id, review in (await db.execute(select(
        MediaFile.file_path, MediaFile.id, NEEDS_REVIEW).where(MediaFile.user_id == current_user.id,
        MediaFile.file_path.in_([row.path for row in rows])))).all()}
    totals = job.result.get("changes") or await counts(db, job.id)
    retained = bool(rows) or bool(await db.scalar(select(Outcome.id).where(Outcome.job_id == job.id).limit(1)))
    expired = not retained and job.finished_at is not None and bool(
        sum(totals.get(key, 0) for key in ("succeeded", "failed", "skipped", "missing")))
    return {"totals": totals, "retention": DETAIL_RUNS, "expired": expired, "more": len(rows) > 50, "items": [
        dict(path=row.path, state=row.state, file_id=files.get(row.path, (None,))[0],
             currently_flagged=files[row.path][1] if row.path in files else None, new_issues=row.new_issues,
             resolved=row.resolved, english_added=row.dub_arrived, audio_added=sorted(row.audio_added or {})) for row in rows[:50]]}
