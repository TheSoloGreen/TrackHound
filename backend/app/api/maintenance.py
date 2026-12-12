"""Authenticated, redacted diagnostics and owner-only catalog backup management."""
import asyncio
from datetime import timedelta
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.config import get_settings
from app.core import catalog_backup, jobs, media_access
from app.core.encryption import decrypt_value
from app.core.plex_connector import PlexConnector
from app.core.plex_settings import saved_choice
from app.models.database import get_db
from app.models.entities import BackupPlan, CatalogBackup, InstanceSettings, Job, ScanLocation, User
from app.models.schemas import JobResponse

router = APIRouter(prefix="/maintenance")
Account = Annotated[User, Depends(get_current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


def check_tool(name):
    try:
        # The CLI may be absent or use a different libmediainfo than scans.
        command = ([sys.executable, "-m", "app.core.probe_child", "--version"]
                   if name == "mediainfo" else [name, "--version"])
        result = subprocess.run(command, cwd=Path(__file__).resolve().parents[2],
            capture_output=True, check=True, timeout=6, text=True, errors="replace")
        version = re.search(r"\b[vV]?(\d+\.\d+(?:\.\d+)*)", result.stdout)
        if version:
            return dict(name=name, ok=True, detail=version[1])
    except (OSError, subprocess.SubprocessError):
        pass
    detail = ("Cannot load libmediainfo. Check the Python binding and native library."
              if name == "mediainfo" else "Unavailable. Check installation and PATH.")
    return dict(name=name, ok=False, detail=detail)


def check_path(label, value, backup=False):
    try:
        path = Path(value).resolve(strict=True)
        if not backup and not path.is_relative_to(media_access.MEDIA_ROOT.resolve()):
            raise ValueError
        if backup and not os.access(path, os.W_OK | os.X_OK):
            raise OSError
        with os.scandir(path) as listing:
            next(listing, None)
        free = shutil.disk_usage(path).free
        return dict(name=label, ok=True, detail="Writable" if backup else "Readable", free=free)
    except (OSError, ValueError, RuntimeError):
        return dict(name=label, ok=False, detail="Check the mount path and permissions.")


async def owner_only(user: Account, db: Database):
    config = await db.get(InstanceSettings, 1)
    if not config or config.owner_user_id != user.id:
        raise HTTPException(403, "Only the instance owner can manage catalog backups.")
    return user


Owner = Annotated[User, Depends(owner_only)]


def check_plex(token, selected):
    try:
        connector = PlexConnector(decrypt_value(token), server_id=selected.server_id if selected else None)
        servers = connector.servers()
    except Exception:
        return False, "Cannot verify the Plex account. Check connectivity or reconnect Plex."
    if not servers:
        return False, "No Plex servers are available to this account."
    if not selected and len(servers) > 1:
        return False, "Choose a Plex server"
    if selected and not any(s["id"] == selected.server_id for s in servers):
        return False, "The selected Plex server is no longer available."
    try:
        libraries = connector.get_libraries()
    except Exception:
        return False, "Could not reach the Plex server. Check server access."
    if not libraries or (selected and set(selected.libraries) - {lib["key"] for lib in libraries}):
        return False, "Plex libraries are unavailable. Check library access and selection."
    return True, "Server and libraries accessible."


@router.get("/diagnostics")
async def diagnostics(user: Account, db: Database):
    try:
        await db.execute(text("SELECT 1"))
        locations = (await db.execute(select(ScanLocation.label, ScanLocation.path).where(
            ScanLocation.user_id == user.id, ScanLocation.enabled.is_(True)))).all()
        selected = await saved_choice(db, user.id)
        config = await db.get(InstanceSettings, 1)
        owner = bool(config and user.id == config.owner_user_id)
        await db.commit()
    except SQLAlchemyError:
        raise HTTPException(503, "Cannot read the catalog. Check database availability and access.") from None
    settings = get_settings()
    checks = [dict(name="Database", ok=True, detail="SQLite" if settings.is_sqlite else "PostgreSQL")]
    tools = ["mediainfo", "mkvmerge", "mkvpropedit"]
    if settings.is_postgres:
        tools.extend(["pg_dump", "pg_restore"])
    checks.extend(await asyncio.gather(*(asyncio.to_thread(check_tool, tool) for tool in tools)))
    for label, path in locations:
        checks.append(await asyncio.to_thread(check_path, label, path))
    if not locations:
        checks.append(dict(name="Media", ok=None, detail="No enabled folders."))
    if owner:
        try:
            root = catalog_backup.directory()
            test = root if root.exists() else root.parent
            check = await asyncio.to_thread(check_path, "Backup storage", test, True)
            if check["ok"] and test != root:
                check["detail"] = "Parent writable. Created on first backup."
            checks.append(check)
        except (HTTPException, OSError, RuntimeError):
            checks.append(dict(name="Backup storage", ok=False, detail="Check the server backup directory."))
    if user.plex_token:
        try:
            ok, detail = await asyncio.wait_for(asyncio.to_thread(check_plex, user.plex_token, selected), timeout=25)
        except TimeoutError:
            ok, detail = False, "Plex timed out. Check server access."
        checks.append(dict(name="Plex", ok=ok, detail=detail, selection_needed=not ok))
    else:
        checks.append(dict(name="Plex", ok=None, detail="No linked account."))
    return {"checks": checks, "owner": owner}


class BackupSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interval_days: int | None = Field(..., ge=1, le=90)
    retention: int = Field(..., ge=1, le=100)


@router.get("/backups")
async def backups(user: Account, db: Database):
    owner = await db.get(InstanceSettings, 1)
    if not owner or owner.owner_user_id != user.id:
        return {"owner": False}
    plan = await db.get(BackupPlan, 1)
    recent = await db.scalars(select(CatalogBackup).order_by(CatalogBackup.id.desc()).limit(100))
    latest = await db.scalar(select(Job).where(Job.user_id == user.id, Job.kind == "backup")
                             .order_by(Job.id.desc()).limit(1))
    return dict(owner=True, interval_days=plan.interval_days if plan else None,
                retention=plan.retention if plan else catalog_backup.DEFAULT_RETENTION,
                next_run=plan.next_run if plan else None,
                latest=dict(id=latest.id, status=latest.status, error=latest.error) if latest else None,
                items=[dict(filename=r.filename, size=r.size, sha256=r.sha256, created_at=r.created_at)
                       for r in recent])


@router.put("/backups")
async def save_backup_plan(request: BackupSettings, owner: Owner, db: Database):
    async with jobs.job_manager.coordination:
        await db.commit()
        if request.interval_days:
            catalog_backup.directory()
        current = await db.get(BackupPlan, 1)
        if not current:
            current = BackupPlan(id=1)
            db.add(current)
        if current.interval_days != request.interval_days:
            current.next_run = jobs.utcnow() + timedelta(days=request.interval_days) if request.interval_days else None
        current.interval_days = request.interval_days
        current.retention = request.retention
        await db.commit()
    return {"saved": True}


@router.post("/backups", response_model=JobResponse, status_code=202)
async def start_backup(owner: Owner, db: Database):
    catalog_backup.directory()
    return await jobs.job_manager.enqueue(db, owner.id, "backup", {"scheduled": False})
