"""Owned job progress, retained outcomes and cancellation."""

import asyncio
import logging
from typing import Annotated, Literal

from pydantic import BaseModel

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.jobs import ACTIVE, job_manager, utcnow
from app.models.database import get_db
from app.models.entities import EditRecord, Job, User
from app.core.recovery import owned_edit, recovery_files, cleanup_eligible, review_key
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
                    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    scope = Job.user_id == current_user.id
    total = await db.scalar(select(func.count(Job.id)).where(scope))
    latest_finished = await db.scalar(select(func.max(Job.finished_at)).where(scope))
    jobs = (await db.scalars(select(Job).where(scope).order_by(
        case((Job.status == "running", 0), (Job.status == "queued", 1), else_=2),
        case((Job.status.in_(ACTIVE), Job.id), else_=0),
        Job.finished_at.desc().nulls_last(), Job.id.desc()).offset(offset).limit(limit))).all()
    return JobListResponse(items=jobs, total=total, latest_finished_at=latest_finished)


async def owned_job(db, user_id, job_id):
    job = await db.scalar(select(Job).where(Job.id == job_id, Job.user_id == user_id))
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@router.get("/{job_id}", response_model=JobResponse)
async def get_job(job_id: int, current_user: Annotated[User, Depends(get_current_user)],
                  db: Annotated[AsyncSession, Depends(get_db)]):
    return await owned_job(db, current_user.id, job_id)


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
                       offset: int = Query(0, ge=0), job_id: int | None = None):
    filters = [EditRecord.user_id == current_user.id]
    if job_id is not None:
        filters.append(EditRecord.job_id == job_id)
    entries = (await db.scalars(select(EditRecord).where(*filters)
        .order_by(EditRecord.id.desc()).offset(offset).limit(26))).all()
    return {"more": len(entries) > 25, "items": [
        {"id": row.id, "job": row.job_id, "path": row.path, "stage": row.stage, "kind": row.kind,
         "created_at": row.created_at, "flags": row.evidence.get("original_flags", []),
         "reverified_by": row.evidence.get("reverified_by"),
         "saved": row.evidence.get("saved"), "temporary": row.evidence.get("temporary"),
         "backup": row.evidence.get("backup"), "verified_output": bool(row.evidence.get("output"))}
        for row in entries[:25]]}


@router.get("/edits/{edit_id}/review")
async def review_restore(edit_id: int, current_user: Annotated[User, Depends(get_current_user)],
                         db: Annotated[AsyncSession, Depends(get_db)]):
    entry, media = await owned_edit(db, current_user.id, edit_id)
    await db.commit()  # Release the read transaction before a potentially long checksum.
    actual, backup = await asyncio.to_thread(recovery_files, entry)
    return {"delete_key": review_key("delete_backup", entry, media.id, actual, backup) if cleanup_eligible(entry, media, actual) else None,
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
                                      "unchanged", "new", "resolved", "english"] = "changes",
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
    elif state == "english":
        filters.append(Outcome.dub_arrived.is_(True))
    elif state != "all":
        filters.append(Outcome.state == state)
    page = select(Outcome).where(*filters).order_by(Outcome.id).offset(offset).limit(51)
    rows = (await db.scalars(page)).all()
    # Resolve links by current account and path. IDs can be reused after a reset.
    files = {path: file_id for path, file_id in (await db.execute(select(
        MediaFile.file_path, MediaFile.id).where(MediaFile.user_id == current_user.id,
        MediaFile.file_path.in_([row.path for row in rows])))).all()}
    totals = job.result.get("changes") or await counts(db, job.id)
    return {"totals": totals, "retention": DETAIL_RUNS, "more": len(rows) > 50, "items": [
        dict(path=row.path, state=row.state, file_id=files.get(row.path), new_issues=row.new_issues,
             resolved=row.resolved, english_added=row.dub_arrived) for row in rows[:50]]}
