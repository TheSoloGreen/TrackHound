"""Discover only authenticated Plex resources. The client supplies IDs, never URLs."""
import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core import jobs
from app.core.encryption import decrypt_value
from app.core.plex_connector import PlexConnector
from app.core.plex_settings import PREFERENCE, PlexChoice, SERVER_ID, saved_choice
from app.models.database import get_db
from app.models.entities import User, ScanLocation

router = APIRouter(prefix="/plex")
Account = Annotated[User, Depends(get_current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


async def discover(user, server_id=None):
    if not user.plex_token:
        raise HTTPException(409, "Connect Plex in Account first.")
    try:
        connector = PlexConnector(decrypt_value(user.plex_token), server_id=server_id)
        return await asyncio.to_thread(connector.get_libraries if server_id else connector.servers)
    except Exception:
        raise HTTPException(503, "Plex is unavailable. Check your server selection or reconnect in Account.") from None


@router.get("")
async def read_choice(user: Account, db: Database):
    saved = await saved_choice(db, user.id)
    servers = await discover(user)
    return dict(servers=servers, selection=saved)


@router.get("/libraries")
async def libraries(user: Account, server_id: str = Query(pattern=SERVER_ID)):
    return await discover(user, server_id)


@router.put("")
async def save_choice(choice: PlexChoice, user: Account, db: Database):
    from app.api.settings import set_user_preference
    available = await discover(user, choice.server_id)
    selected = [item for item in available if item["key"] in choice.libraries]
    if len(selected) != len(choice.libraries):
        raise HTTPException(422, "Choose distinct movie or TV libraries on that server.")
    roots = {root for item in selected for root in item["roots"]}
    mapped = {m.root.casefold() for m in choice.mappings}
    if len(mapped) != len(choice.mappings) or any(m.root not in roots for m in choice.mappings):
        raise HTTPException(422, "Map each selected Plex library root at most once.")
    await db.commit()
    async with jobs.job_manager.catalog_mutation(db, user.id):
        folders = set(await db.scalars(select(ScanLocation.id).where(
            ScanLocation.user_id == user.id, ScanLocation.enabled.is_(True))))
        if any(m.location_id not in folders for m in choice.mappings):
            raise HTTPException(422, "Choose one of your enabled scan folders.")
        await set_user_preference(db, user.id, PREFERENCE, choice.model_dump_json())
    return choice
