"""Verified, read-only managed library connections and cached title evidence."""
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, SecretStr, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core import jobs
from app.core.encryption import decrypt_value, encrypt_value
from app.core.managers import Manager, binding, endpoint
from app.core.plex_settings import absolute_path
from app.models.database import get_db
from app.models.entities import User, Show, MediaFile, ScanLocation, ManagerConnection, ManagedTitle

router = APIRouter(prefix="/managers")
Account = Annotated[User, Depends(get_current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]
Service = Literal["sonarr", "radarr"]


class Connection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr
    root: str = Field(min_length=1, max_length=2048)
    location_id: PositiveInt

    @field_validator("root")
    @classmethod
    def validate_path(cls, value):
        return absolute_path(value)

    @field_validator("api_key")
    @classmethod
    def validate_key(cls, value):
        raw = value.get_secret_value()
        if not (8 <= len(raw) <= 256 and raw.isascii() and raw.isalnum()):
            raise ValueError("Enter the API key from your library manager.")
        return value


async def find_connection(db, uid, service):
    return await db.scalar(select(ManagerConnection).where(
        ManagerConnection.user_id == uid, ManagerConnection.service == service))


@router.get("")
async def managers(user: Account, db: Database):
    result = []
    for service in ("sonarr", "radarr"):
        item = await find_connection(db, user.id, service)
        base = endpoint(service)
        result.append(dict(service=service, available=bool(base), connected=bool(item),
                           changed=bool(item and (not base or item.endpoint_digest != binding(base))),
                           root=item.root if item else "", location_id=item.location_id if item else None))
    return result


@router.put("/{service}")
async def connect(service: Service, request: Connection, user: Account, db: Database):
    base = endpoint(service)
    if not base:
        raise HTTPException(409, "Set a valid service URL on the TrackHound server first.")
    folder = select(ScanLocation.id).where(ScanLocation.user_id == user.id,
        ScanLocation.id == request.location_id, ScanLocation.enabled.is_(True))
    if not await db.scalar(folder):
        raise HTTPException(404, "Enabled scan folder not found.")
    await db.commit()
    key = request.api_key.get_secret_value()
    await Manager(service, base, key).verify()
    async with jobs.job_manager.coordination:
        if not await db.scalar(folder):
            raise HTTPException(409, "The selected folder changed. Review it again.")
        existing = await find_connection(db, user.id, service)
        if existing:
            await db.delete(existing)
            await db.flush()
        db.add(ManagerConnection(user_id=user.id, service=service, root=request.root, location_id=request.location_id,
                                 endpoint_digest=binding(base), credential=encrypt_value(key)))
        await db.commit()
    return {"connected": True}


@router.delete("/{service}")
async def disconnect(service: Service, user: Account, db: Database):
    async with jobs.job_manager.coordination:
        await db.execute(delete(ManagerConnection).where(
            ManagerConnection.user_id == user.id, ManagerConnection.service == service))
        await db.commit()
    return {"connected": False}


async def owned_context(db, uid, show_id):
    show = await db.scalar(select(Show).where(Show.id == show_id, Show.user_id == uid))
    if not show:
        raise HTTPException(404, "Title not found.")
    service = "radarr" if show.base_media_type == "movie" else "sonarr"
    conn = await find_connection(db, uid, service)
    if not conn:
        return None
    folder = await db.scalar(select(ScanLocation.path).where(ScanLocation.id == conn.location_id,
        ScanLocation.user_id == uid, ScanLocation.enabled.is_(True)))
    if not folder:
        return None
    link = await db.scalar(select(ManagedTitle).where(ManagedTitle.show_id == show_id,
                                                       ManagedTitle.connection_id == conn.id))
    paths = {Path(path): file_id for path, file_id in await db.execute(select(MediaFile.file_path, MediaFile.id)
             .where(MediaFile.user_id == uid, MediaFile.show_id == show_id)) if Path(path).is_relative_to(folder)}
    return (conn, folder, link, paths) if paths else None


@router.get("/title/{show_id}")
async def managed_title(show_id: int, user: Account, db: Database):
    context = await owned_context(db, user.id, show_id)
    if not context:
        return None
    conn, folder, link, paths = context
    result = dict(service=conn.service)
    if link:
        files = [dict(file_id=paths[Path(row["path"])], **row) for row in link.snapshot["files"]
                 if Path(row["path"]) in paths]
        result.update(**link.snapshot, refreshed=link.refreshed, remote_id=link.remote_id, external_id=link.external_id)
        result["files"] = files
    return result


@router.post("/title/{show_id}/refresh")
async def refresh_title(show_id: int, user: Account, db: Database):
    context = await owned_context(db, user.id, show_id)
    if not context:
        raise HTTPException(404, "No matching manager and scan location.")
    conn, folder, link, paths = context
    base = endpoint(conn.service)
    if not base or binding(base) != conn.endpoint_digest:
        raise HTTPException(409, "Manager destination changed. Reconnect it in Settings.")
    try:
        key = decrypt_value(conn.credential)
    except ValueError:
        raise HTTPException(409, "Reconnect the library manager in Settings.") from None
    uid, credential = user.id, conn.credential
    await db.commit()
    remote, external, snapshot = await Manager(conn.service, base, key).title(link, conn.root, folder, paths)
    async with jobs.job_manager.coordination:
        db.expire_all()
        current = await owned_context(db, uid, show_id)
        if not current or current[0].credential != credential or current[3] != paths:
            raise HTTPException(409, "Library changed during refresh. Retry on the current title.")
        connection, _, saved, _ = current
        if not saved:
            # The title may have changed between movie and TV. Never reuse
            # remote IDs across providers, even when both map the same path.
            saved = await db.get(ManagedTitle, show_id)
            if saved is None:
                saved = ManagedTitle(show_id=show_id, connection_id=connection.id)
                db.add(saved)
            else:
                previous = await db.get(ManagerConnection, saved.connection_id)
                if not previous or previous.user_id != uid:
                    raise HTTPException(409, "Manager mapping changed. Review your connections.")
                saved.connection_id = connection.id
        saved.remote_id, saved.external_id, saved.snapshot = remote, external, snapshot
        saved.refreshed = datetime.now(timezone.utc).replace(tzinfo=None)
        await db.commit()
    return {"updated": True}
