"""Account-scoped server/library IDs and mappings to existing scan locations."""
import hashlib
import re

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator
from sqlalchemy import select

from app.models.entities import ScanLocation, UserPreference

PREFERENCE = "plex-selection"
SERVER_ID = r"^[A-Za-z0-9_-]{1,128}$"


def absolute_path(value: str):
    path = value.strip().replace("\\", "/").rstrip("/")
    if (not re.match(r"^(?:[A-Za-z]:/|/)", path) or "://" in path or "?" in path or "#" in path
            or any(ord(c) < 32 for c in path) or any(p in (".", "..", "") for p in path.lstrip("/").split("/"))):
        raise ValueError("Choose a Plex library root.")
    return path


class Mapping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: str = Field(min_length=1, max_length=2048)
    location_id: PositiveInt

    @field_validator("root")
    @classmethod
    def validate_root(cls, value):
        return absolute_path(value)


class PlexChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server_id: str = Field(pattern=SERVER_ID)
    libraries: list[str] = Field(min_length=1, max_length=100)
    mappings: list[Mapping] = Field(default_factory=list, max_length=100)


async def saved_choice(db, uid):
    value = await db.scalar(select(UserPreference.value).where(
        UserPreference.user_id == uid, UserPreference.key == PREFERENCE))
    return PlexChoice.model_validate_json(value) if value else None


async def configuration(db, uid):
    choice = await saved_choice(db, uid)
    if not choice:
        return {}, None
    folders = {item.id: item.path for item in await db.scalars(select(ScanLocation).where(
        ScanLocation.user_id == uid, ScanLocation.enabled.is_(True)))}
    paths = {item.root: folders[item.location_id] for item in choice.mappings if item.location_id in folders}
    rev = hashlib.sha256((choice.model_dump_json() + repr(sorted(paths.items()))).encode()).hexdigest()
    return dict(server_id=choice.server_id, libraries=choice.libraries, mappings=paths), rev
