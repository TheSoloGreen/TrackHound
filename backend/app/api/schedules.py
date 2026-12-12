"""Folder schedules and per-account choice of server-configured alert destinations."""
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core import jobs, schedules
from app.models.database import get_db
from app.models.entities import Job, ScanAlert, ScanLocation, ScanSchedule, User

router = APIRouter(prefix="/schedules")
Account = Annotated[User, Depends(get_current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


class Interval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interval_hours: int | None = Field(..., ge=1, le=720)
    incremental: bool = True


class Notification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: Literal["off", "webhook", "ntfy"]


@router.get("")
async def read(user: Account, db: Database):
    plans = await db.scalars(select(ScanSchedule).join(ScanLocation,
        ScanLocation.id == ScanSchedule.location_id).where(ScanLocation.user_id == user.id))
    alerts = await db.scalars(select(ScanAlert).join(Job, Job.id == ScanAlert.job_id)
        .where(Job.user_id == user.id).order_by(ScanAlert.job_id.desc()).limit(5))
    return dict(schedules=[dict(location_id=p.location_id, interval_hours=p.interval_hours,
                                 next_run=p.next_run, incremental=p.incremental) for p in plans],
                channel=await schedules.preference(db, user.id),
                available=[c for c in ("webhook", "ntfy") if schedules.destination(c)],
                alerts=[dict(job_id=a.job_id, status=a.status, attempts=a.attempts,
                             retry=a.due if a.status == "pending" and a.attempts else None) for a in alerts])


@router.put("/notifications")
async def choose(request: Notification, user: Account, db: Database):
    from app.api.settings import set_user_preference
    if request.channel != "off" and not schedules.destination(request.channel):
        raise HTTPException(409, "Configure this notification destination on the server first.")
    async with jobs.job_manager.coordination:
        await db.commit()
        await set_user_preference(db, user.id, schedules.PREFERENCE, request.channel)
        await db.execute(update(ScanAlert).where(
            ScanAlert.job_id.in_(select(Job.id).where(Job.user_id == user.id)),
            ScanAlert.status == "pending", ScanAlert.channel != request.channel).values(status="cancelled"))
        await db.commit()
    return {"channel": request.channel}


@router.put("/{location_id}")
async def schedule(location_id: int, request: Interval, user: Account, db: Database):
    async with jobs.job_manager.coordination:
        await db.commit()
        location = await db.scalar(select(ScanLocation).where(ScanLocation.user_id == user.id,
                                                             ScanLocation.id == location_id))
        if not location:
            raise HTTPException(404, "Scan folder not found.")
        current = await db.get(ScanSchedule, location.id)
        if request.interval_hours is None:
            if current:
                await db.delete(current)
        else:
            if not location.enabled:
                raise HTTPException(409, "Enable this folder before scheduling it.")
            if not current:
                current = ScanSchedule(location_id=location.id)
                db.add(current)
            current.interval_hours = request.interval_hours
            current.incremental = request.incremental
            current.next_run = jobs.utcnow() + timedelta(hours=request.interval_hours)
        await db.commit()
    return {"scheduled": request.interval_hours is not None}
