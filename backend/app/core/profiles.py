"""Resolve a validated account snapshot without probing media or querying per file."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import and_, select

from app.core.analyzer import normalize_language
from app.core.preference_engine import AudioPreferences, PreferenceEngine
from app.core.user_settings import load_user_settings
from app.models.entities import ProfileAssignment, ReviewProfile, ScanLocation, Show


class ProfileRules(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=64)
    required_audio: list[str] = Field(default_factory=list, max_length=20)
    required_subtitles: list[str] = Field(default_factory=list, max_length=20)
    keep_languages: list[str] = Field(default_factory=lambda: ["en", "und"], max_length=50)
    default_language: str | None = None
    check_default: bool = True
    commentary: Literal["keep", "review", "by_language"] = "by_language"
    preferred_codecs: list[Annotated[str, Field(min_length=1, max_length=50)]] = Field(default_factory=list, max_length=20)
    min_channels: int | None = Field(None, ge=1, le=64)

    @field_validator("required_audio", "required_subtitles", "keep_languages")
    @classmethod
    def languages(cls, values, info):
        result = []
        for value in values:
            code = normalize_language(value)
            if not code and not (value.casefold() == "und" and info.field_name == "keep_languages"):
                raise ValueError("Enter supported language codes such as en, ja or fr.")
            result.append(code or "und")
        if info.field_name == "keep_languages":
            result.append("und")
            if len(set(result)) > 50:
                raise ValueError("Keep at most 49 languages plus unknown audio (und).")
        return list(dict.fromkeys(result))

    @field_validator("default_language")
    @classmethod
    def default(cls, value):
        if not value:
            return None
        code = normalize_language(value)
        if not code:
            raise ValueError("Choose a supported default language.")
        return code


class PolicyBook:
    def __init__(self, preferences):
        self.default = PreferenceEngine(
            AudioPreferences(**preferences.model_dump(exclude={"audio_track_keep_languages"})),
            keep=preferences.audio_track_keep_languages)
        self.shows = {}
        self.folders = {}

    def resolve(self, path, show_id):
        if show_id in self.shows:
            return self.shows[show_id]
        if self.folders:
            for parent in Path(path).parents:
                if parent in self.folders:
                    return self.folders[parent]
        return self.default


async def load_policies(db, uid, settings=None):
    settings = settings or await load_user_settings(db, uid)
    book = PolicyBook(settings.audio_preferences)
    bindings = await db.execute(
        select(ReviewProfile, Show.id, ScanLocation.path)
        .join_from(ReviewProfile, ProfileAssignment, ProfileAssignment.profile_id == ReviewProfile.id)
        .outerjoin(Show, and_(Show.id == ProfileAssignment.show_id, Show.user_id == uid))
        .outerjoin(ScanLocation, and_(ScanLocation.id == ProfileAssignment.location_id, ScanLocation.user_id == uid))
        .where(ReviewProfile.user_id == uid))
    for profile, show_id, path in bindings:
        if show_id is None and path is None:
            continue
        rules = ProfileRules.model_validate(profile.rules)
        prefs = AudioPreferences(require_english_non_anime=False, require_japanese_anime=False,
                                 require_dual_audio_anime=False, check_default_track=rules.check_default,
                                 preferred_codecs=rules.preferred_codecs)
        engine = PreferenceEngine(prefs, profile=rules, source="title" if show_id else "folder",
                                  keep=rules.keep_languages)
        if show_id:
            book.shows[show_id] = engine
        else:
            book.folders[Path(path)] = engine
    return book
