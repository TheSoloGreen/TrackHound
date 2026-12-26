"""Read the same validated preferences for the UI and background scans."""

import json

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.config import get_settings
from app.models.entities import Job, UserPreference
from app.models.viewing import ViewingRules
from app.models.schemas import AudioPreferences, AnimeDetectionSettings, UserSettingsResponse, normalize_file_extensions


async def settings_for_rule_change(db, user_id):
    """Call under queue admission, which also serializes the start of a scan."""
    settings = await load_user_settings(db, user_id)
    if (get_settings().media_writes_enabled and not settings.viewing_rules
            and settings.audio_preferences.auto_fix_english_default_non_anime):
        # A running manual scan holds a snapshot of the old permission. Never
        # claim the new rule has stopped those edits until that scan is done.
        running = await db.scalar(select(Job.payload).where(
            Job.user_id == user_id, Job.kind == "scan", Job.status == "running").limit(1))
        if running is not None and not running.get("scheduled"):
            raise HTTPException(409, "A manual scan is using automatic English default edits. "
                                "Stop it in Jobs or let it finish, then apply these rules again.")
    return settings


async def load_user_settings(db, user_id: int) -> UserSettingsResponse:
    rows = await db.execute(select(UserPreference).where(UserPreference.user_id == user_id).order_by(UserPreference.id))
    saved = {row.key: row.value for row in rows.scalars()}

    def model(key, schema):
        try:
            return schema.model_validate_json(saved[key]) if key in saved else schema()
        except ValidationError:
            return schema()

    extensions = UserSettingsResponse.model_fields["file_extensions"].get_default()
    if "file_extensions" in saved:
        try:
            extensions = normalize_file_extensions(json.loads(saved["file_extensions"]))
        except (ValueError, TypeError):
            pass
    return UserSettingsResponse(
        viewing_rules=ViewingRules.model_validate_json(saved["viewing_rules"]) if "viewing_rules" in saved else None,
        setup_complete="viewing_setup" in saved or "viewing_rules" in saved or "audio_preferences" in saved,
        audio_preferences=model("audio_preferences", AudioPreferences),
        anime_detection=model("anime_detection", AnimeDetectionSettings),
        file_extensions=extensions,
    )
