"""Profile CRUD and exclusive title/folder assignments."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, PositiveInt
from sqlalchemy import select

from app.api.auth import get_current_user
from app.core import jobs
from app.core.profiles import ProfileRules
from app.core.reevaluation import reevaluation_payload
from app.core.user_settings import load_user_settings, settings_for_rule_change
from app.models.database import get_db
from app.models.entities import ProfileAssignment, ReviewProfile, ScanLocation, Show, User
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/profiles")
Account = Annotated[User, Depends(get_current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


class Assignment(BaseModel):
    profile_id: PositiveInt | None


async def owned(db, uid, profile_id):
    profile = await db.scalar(select(ReviewProfile).where(ReviewProfile.id == profile_id, ReviewProfile.user_id == uid))
    if not profile:
        raise HTTPException(404, "Profile not found.")
    return profile


async def refresh(db, uid):
    await db.flush()
    prefs = await load_user_settings(db, uid)
    await jobs.job_manager.enqueue_locked(db, uid, "reevaluate", reevaluation_payload(prefs))


@router.get("")
async def profiles(user: Account, db: Database):
    rows = await db.scalars(select(ReviewProfile).where(ReviewProfile.user_id == user.id).order_by(ReviewProfile.id))
    profiles = {p.id: dict(id=p.id, **p.rules, show_ids=[], location_ids=[]) for p in rows}
    bindings = await db.scalars(select(ProfileAssignment).join(ReviewProfile).where(ReviewProfile.user_id == user.id))
    for binding in bindings:
        if binding.show_id:
            profiles[binding.profile_id]["show_ids"].append(binding.show_id)
        else:
            profiles[binding.profile_id]["location_ids"].append(binding.location_id)
    return list(profiles.values())


@router.post("", status_code=201)
async def create(rules: ProfileRules, user: Account, db: Database):
    uid = user.id
    async with jobs.job_manager.write_admission(db, uid, "settings"):
        profile = ReviewProfile(user_id=uid, rules=rules.model_dump())
        db.add(profile)
        await db.commit()
    return dict(id=profile.id, **profile.rules)


@router.put("/{profile_id}")
async def update(profile_id: int, rules: ProfileRules, user: Account, db: Database):
    uid = user.id
    async with jobs.job_manager.write_admission(db, uid, "settings"):
        await settings_for_rule_change(db, uid)
        profile = await owned(db, uid, profile_id)
        if profile.rules != rules.model_dump():
            profile.rules = rules.model_dump()
            await refresh(db, uid)
        return dict(id=profile_id, **rules.model_dump())


@router.delete("/{profile_id}")
async def delete_profile(profile_id: int, user: Account, db: Database):
    uid = user.id
    async with jobs.job_manager.write_admission(db, uid, "settings"):
        await settings_for_rule_change(db, uid)
        await db.delete(await owned(db, uid, profile_id))
        await refresh(db, uid)
    return {"id": profile_id}


@router.put("/assign/{target}/{target_id}")
async def assign(target: Literal["title", "folder"], target_id: int, request: Assignment, user: Account, db: Database):
    uid = user.id
    model, field = (Show, "show_id") if target == "title" else (ScanLocation, "location_id")
    async with jobs.job_manager.write_admission(db, uid, "settings"):
        await settings_for_rule_change(db, uid)
        if not await db.scalar(select(model.id).where(model.id == target_id, model.user_id == uid)):
            raise HTTPException(404, "Profile target not found.")
        current = await db.scalar(select(ProfileAssignment).where(getattr(ProfileAssignment, field) == target_id))
        if request.profile_id:
            await owned(db, uid, request.profile_id)
            if current:
                current.profile_id = request.profile_id
            else:
                db.add(ProfileAssignment(profile_id=request.profile_id, **{field: target_id}))
        elif current:
            await db.delete(current)
        await refresh(db, uid)
    return request
