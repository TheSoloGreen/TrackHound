"""Settings API endpoints for user preferences."""

import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StrictBool
from app.core import audio_preview
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.api.maintenance import router as maintenance_router
from app.api.schedules import router as schedules_router
from app.api.managers import router as managers_router
from app.api.plex import router as plex_router
from app.api.profiles import router as profiles_router
from app.core.user_settings import load_user_settings, settings_for_rule_change
from app.core import jobs
from app.core.reevaluation import evaluation_status, reevaluation_payload, preview_rules
from app.models.viewing import ViewingRules
from app.models.database import get_db
from app.models.entities import User, UserPreference
from app.models.schemas import (
    UserSettingsResponse,
    UserSettingsUpdate,
    JobResponse,
    EvaluationStatus,
)

router = APIRouter()
router.include_router(profiles_router)
router.include_router(plex_router)
router.include_router(managers_router)
router.include_router(schedules_router)
router.include_router(maintenance_router)

async def set_user_preference(
    db: AsyncSession, user_id: int, key: str, value: str
) -> None:
    """Set a user preference value."""
    result = await db.execute(
        select(UserPreference).where(
            UserPreference.user_id == user_id,
            UserPreference.key == key,
        )
    )
    pref = result.scalar_one_or_none()

    if pref:
        pref.value = value
    else:
        pref = UserPreference(user_id=user_id, key=key, value=value)
        db.add(pref)


class PreviewSetting(BaseModel):
    enabled: StrictBool


@router.get("/audio-previews")
async def preview_policy(current_user: Annotated[User, Depends(get_current_user)],
                         db: Annotated[AsyncSession, Depends(get_db)]):
    return await audio_preview.policy(db, current_user.id)


@router.put("/audio-previews")
async def set_preview_policy(body: PreviewSetting, current_user: Annotated[User, Depends(get_current_user)],
                             db: Annotated[AsyncSession, Depends(get_db)]):
    uid = current_user.id
    async with jobs.job_manager.write_admission(db, uid, "settings"):
        if not (await audio_preview.policy(db, uid))["can_manage"]:
            raise HTTPException(403, "Only the instance owner can change audio previews.")
        await set_user_preference(db, uid, audio_preview.KEY, json.dumps(body.enabled))
        await db.commit()
        return {"enabled": body.enabled, "can_manage": True}


@router.post("/viewing/preview")
async def preview_viewing(body: ViewingRules, current_user: Annotated[User, Depends(get_current_user)],
                          db: Annotated[AsyncSession, Depends(get_db)]):
    return await preview_rules(db, current_user.id, body)


@router.post("/viewing/skip")
async def skip_setup(current_user: Annotated[User, Depends(get_current_user)],
                     db: Annotated[AsyncSession, Depends(get_db)]):
    uid = current_user.id
    async with jobs.job_manager.write_admission(db, uid, "settings"):
        await set_user_preference(db, uid, "viewing_setup", "true")
        await db.commit()
        return {"setup_complete": True}


@router.put("/viewing", response_model=UserSettingsResponse)
async def save_viewing(body: ViewingRules, current_user: Annotated[User, Depends(get_current_user)],
                       db: Annotated[AsyncSession, Depends(get_db)]):
    uid = current_user.id
    async with jobs.job_manager.write_admission(db, uid, "settings"):
        before = await settings_for_rule_change(db, uid)
        await set_user_preference(db, uid, "viewing_rules", body.model_dump_json())
        await set_user_preference(db, uid, "viewing_setup", "true")
        await db.flush()
        after = await load_user_settings(db, uid)
        if before.viewing_rules != after.viewing_rules:
            await jobs.job_manager.enqueue_locked(db, uid, "reevaluate", reevaluation_payload(after))
        else:
            await db.commit()
        return after


@router.get("", response_model=UserSettingsResponse)
async def get_settings(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get user settings."""
    return await load_user_settings(db, current_user.id)


@router.put("", response_model=UserSettingsResponse)
async def update_settings(
    updates: UserSettingsUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update user settings."""
    user_id = current_user.id
    async with jobs.job_manager.write_admission(db, user_id, "settings"):
        before = await settings_for_rule_change(db, user_id)
        for key in ("audio_preferences", "anime_detection", "file_extensions"):
            value = getattr(updates, key)
            if value is not None:
                await set_user_preference(db, user_id, key,
                    json.dumps(value) if key == "file_extensions" else value.model_dump_json())
        await db.flush()
        after = await load_user_settings(db, user_id)
        if reevaluation_payload(before)["policy_revision"] != reevaluation_payload(after)["policy_revision"]:
            await jobs.job_manager.enqueue_locked(db, user_id, "reevaluate", reevaluation_payload(after))
        else:
            await db.commit()
        return after


@router.delete("")
async def reset_settings(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Reset all settings to defaults."""
    user_id = current_user.id
    async with jobs.job_manager.write_admission(db, user_id, "settings"):
        before = await settings_for_rule_change(db, user_id)
        await db.execute(delete(UserPreference).where(UserPreference.user_id == user_id,
            UserPreference.key.in_(("audio_preferences", "anime_detection", "file_extensions", "viewing_rules"))))
        after = await load_user_settings(db, user_id)
        if reevaluation_payload(before)["policy_revision"] != reevaluation_payload(after)["policy_revision"]:
            await jobs.job_manager.enqueue_locked(db, user_id, "reevaluate", reevaluation_payload(after))
        else:
            await db.commit()
    return {"message": "Settings reset to defaults"}


@router.get("/evaluation", response_model=EvaluationStatus)
async def get_evaluation_status(current_user: Annotated[User, Depends(get_current_user)],
                                db: Annotated[AsyncSession, Depends(get_db)]):
    return await evaluation_status(db, current_user.id)


@router.post("/reevaluate", response_model=JobResponse, status_code=202)
async def start_reevaluation(current_user: Annotated[User, Depends(get_current_user)],
                             db: Annotated[AsyncSession, Depends(get_db)]):
    user_id = current_user.id
    async with jobs.job_manager.write_admission(db, user_id, "settings"):
        settings = await load_user_settings(db, user_id)
        return await jobs.job_manager.enqueue_locked(db, user_id, "reevaluate", reevaluation_payload(settings))
