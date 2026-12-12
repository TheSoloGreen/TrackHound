"""Owned job progress, retained outcomes and cancellation."""

import asyncio
import hashlib
from typing import Annotated, Literal

from pydantic import BaseModel

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.jobs import ACTIVE, job_manager
from app.models.database import get_db
from app.models.entities import EditRecord, Job, User
from app.core.recovery import owned_edit, validate_restore
from app.models.schemas import JobListResponse, JobResponse

router = APIRouter()


async def catalog_idle(current_user: Annotated[User, Depends(get_current_user)],
                       db: Annotated[AsyncSession, Depends(get_db)]):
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
                       offset: int = Query(0, ge=0)):
    entries = (await db.scalars(select(EditRecord).where(EditRecord.user_id == current_user.id)
        .order_by(EditRecord.id.desc()).offset(offset).limit(26))).all()
    return {"more": len(entries) > 25, "items": [
        {"id": row.id, "job": row.job_id, "path": row.path, "stage": row.stage, "kind": row.kind,
         "created_at": row.created_at, "flags": row.evidence.get("original_flags", []),
         "saved": row.evidence.get("saved"), "temporary": row.evidence.get("temporary"),
         "backup": row.evidence.get("backup"), "verified_output": bool(row.evidence.get("output"))}
        for row in entries[:25]]}


def review_key(entry, actual):
    return hashlib.sha256(str((entry.id, entry.path, entry.evidence["original"], actual)).encode()).hexdigest()


@router.get("/edits/{edit_id}/review")
async def review_restore(edit_id: int, current_user: Annotated[User, Depends(get_current_user)],
                         db: Annotated[AsyncSession, Depends(get_db)]):
    entry, _ = await owned_edit(db, current_user.id, edit_id)
    actual = await asyncio.to_thread(validate_restore, entry)
    return {"key": review_key(entry, actual), "missing": actual is None, "size": entry.evidence["original"][2]}


class RestoreRequest(BaseModel):
    key: str
    confirm: Literal[True]


@router.post("/edits/{edit_id}/restore", response_model=JobResponse, status_code=202)
async def queue_restore(edit_id: int, request: RestoreRequest,
                        current_user: Annotated[User, Depends(get_current_user)],
                        db: Annotated[AsyncSession, Depends(get_db)]):
    entry, media = await owned_edit(db, current_user.id, edit_id)
    actual = await asyncio.to_thread(validate_restore, entry)
    if request.key != review_key(entry, actual):
        raise HTTPException(409, "Restore target changed. Review the backup again.")
    return await job_manager.enqueue(db, current_user.id, "restore",
        {"edit_id": entry.id, "file_id": media.id, "reviewed": actual})
