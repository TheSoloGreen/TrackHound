"""Managed library connections, cached title evidence and explicit replacement consent."""
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, SecretStr, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core import jobs, replacements
from app.core.encryption import decrypt_value, encrypt_value
from app.core.managers import Manager, binding, connection_url, endpoint, requests_allowed, server_address
from app.core.plex_settings import absolute_path
from app.models.database import get_db
from app.models.entities import User, Show, MediaFile, ScanLocation, ManagerConnection, ManagedTitle, ReplacementPlan

router = APIRouter(prefix="/managers")
Account = Annotated[User, Depends(get_current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]
Service = Literal["sonarr", "radarr"]


class Mapping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: str = Field(min_length=1, max_length=2048)
    location_id: PositiveInt

    @field_validator("root")
    @classmethod
    def validate_path(cls, value):
        return absolute_path(value)


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr | None = None

    @field_validator("api_key")
    @classmethod
    def validate_key(cls, value):
        if value is None:
            return value
        raw = value.get_secret_value()
        if not (8 <= len(raw) <= 256 and raw.isascii() and raw.isalnum()):
            raise ValueError("Enter the API key from your library manager.")
        return value


class Connection(Mapping, Credentials):
    """Legacy client using an administrator-provided endpoint."""
    api_key: SecretStr


class Server(Credentials):
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(ge=1, le=65535, strict=True)
    ssl: bool = False
    url_base: str = Field(default="", max_length=512)


class ServerSettings(Server):
    name: str = Field(min_length=1, max_length=80)
    mappings: list[Mapping] = Field(min_length=1, max_length=64)
    allow_requests: bool = Field(default=False, strict=True)


async def connections(db, uid, service):
    return (await db.scalars(select(ManagerConnection).where(
        ManagerConnection.user_id == uid, ManagerConnection.service == service)
        .order_by(ManagerConnection.id))).all()


async def find_connection(db, uid, service, location_id):
    rows = await connections(db, uid, service)
    if location_id is None and len(rows) > 1:
        raise HTTPException(409, "Choose a mapped folder.")
    return next((r for r in rows if location_id is None or r.location_id == location_id), None)


def address_fields(base):
    if not base:
        return {}
    parts = urlsplit(base)
    return dict(host=parts.hostname, port=parts.port or (443 if parts.scheme == "https" else 80),
                ssl=parts.scheme == "https", url_base=parts.path)


@router.get("")
async def managers(user: Account, db: Database):
    result = []
    owner = await replacements.owner(db, user.id)
    for service in ("sonarr", "radarr"):
        rows = await connections(db, user.id, service)
        item = rows[0] if rows else None
        base = connection_url(item) if item else endpoint(service)
        mappings = []
        for row in rows:
            plan = await db.get(ReplacementPlan, row.id)
            mappings.append(dict(root=row.root, location_id=row.location_id, automated=bool(plan),
                                 include_dubs=bool(plan and plan.include_dubs)))
        result.append(dict(service=service, available=bool(base), connected=bool(item), can_edit=owner,
                           name=(item and item.server_name) or service.capitalize(),
                           changed=bool(item and (not base or item.endpoint_digest != binding(base))),
                           replacement_access=bool(owner and item and requests_allowed(item)),
                           mappings=mappings, **(address_fields(base) if owner else {}),
                           **(mappings[0] if mappings else dict(root="", location_id=None,
                                                               automated=False, include_dubs=False))))
    return result


async def resolve_server(db, uid, service, request):
    if not await replacements.owner(db, uid):
        raise HTTPException(403, "Only the instance owner can configure a server address.")
    base = server_address(request.host, request.port, request.ssl, request.url_base)
    rows = await connections(db, uid, service)
    # Preserve the exact binding when editing a legacy URL with an implicit default port.
    current = connection_url(rows[0]) if rows else None
    if current and binding(current) == rows[0].endpoint_digest and address_fields(current) == address_fields(base):
        base = current
    if request.api_key:
        key = request.api_key.get_secret_value()
    else:
        if not current or binding(base) != rows[0].endpoint_digest or base != current:
            raise HTTPException(409, "Enter an API key for this server address.")
        try:
            key = decrypt_value(rows[0].credential)
        except ValueError:
            raise HTTPException(409, "Enter the API key again.") from None
    version = [(r.id, r.credential, r.endpoint_digest, r.root, r.location_id) for r in rows]
    await db.commit()
    return Manager(service, base, key), version


@router.post("/{service}/test")
async def test_server(service: Service, request: Server, user: Account, db: Database):
    client, _ = await resolve_server(db, user.id, service, request)
    return {"roots": await client.roots()}


async def validate_folders(db, uid, mappings):
    ids = {m.location_id for m in mappings}
    paths = (await db.scalars(select(ScanLocation.path).where(ScanLocation.user_id == uid,
        ScanLocation.id.in_(ids), ScanLocation.enabled.is_(True)))).all()
    if len(paths) != len(ids):
        raise HTTPException(404, "Enabled scan folder not found.")
    if len(ids) != len(mappings) or len({m.root for m in mappings}) != len(mappings):
        raise HTTPException(400, "Use each folder only once.")
    for group in (paths, [m.root for m in mappings]):
        for i, path in enumerate(group):
            if any(Path(path).is_relative_to(other) or Path(other).is_relative_to(path)
                   for other in group[:i]):
                raise HTTPException(400, "Choose separate folders without overlapping paths.")


@router.put("/{service}/server")
async def save_server(service: Service, request: ServerSettings, user: Account, db: Database):
    uid = user.id
    name = request.name.strip()
    if not name:
        raise HTTPException(400, "Enter a server name.")
    client, version = await resolve_server(db, uid, service, request)
    roots = await client.roots()
    if any(m.root not in roots for m in request.mappings):
        raise HTTPException(409, "A root folder changed. Test the server and choose a current folder.")
    async with jobs.job_manager.coordination:
        db.expire_all()
        if not await replacements.owner(db, uid):
            raise HTTPException(403, "Owner access required.")
        rows = await connections(db, uid, service)
        if version != [(r.id, r.credential, r.endpoint_digest, r.root, r.location_id) for r in rows]:
            raise HTTPException(409, "The server changed. Reopen settings and try again.")
        await validate_folders(db, uid, request.mappings)
        # A mapping owns all its title evidence, consent and request history.
        # Keep reservations on key rotation but require a new preview.
        wanted = {m.location_id: m.root for m in request.mappings}
        digest = binding(client.base)
        retained = {}
        for row in rows:
            if wanted.get(row.location_id) != row.root or row.endpoint_digest != digest:
                await db.delete(row)
            else:
                retained[row.location_id] = row
                if not request.allow_requests or request.api_key or not requests_allowed(row):
                    await db.execute(delete(ReplacementPlan).where(ReplacementPlan.connection_id == row.id))
        await db.flush()
        encrypted = encrypt_value(client.key)
        for location, root in wanted.items():
            row = retained.get(location)
            if row is None:
                row = ManagerConnection(user_id=uid, service=service, root=root, location_id=location)
                db.add(row)
            row.server_url, row.server_name, row.allow_requests = client.base, name, request.allow_requests
            row.endpoint_digest, row.credential = digest, encrypted
        await db.commit()
    return {"connected": True}


@router.put("/{service}")
async def connect(service: Service, request: Connection, user: Account, db: Database):
    base = endpoint(service)
    if not base or not request.api_key:
        raise HTTPException(409, "Configure the server in Settings first.")
    await validate_folders(db, user.id, [request])
    await db.commit()
    key = request.api_key.get_secret_value()
    await Manager(service, base, key).verify()
    async with jobs.job_manager.coordination:
        await validate_folders(db, user.id, [request])
        for existing in await connections(db, user.id, service):
            if existing.server_url:
                raise HTTPException(409, "Edit this server in Settings.")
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
    rows = (await db.execute(select(ManagerConnection, ScanLocation.path)
        .join(ScanLocation, ScanLocation.id == ManagerConnection.location_id)
        .where(ManagerConnection.user_id == uid, ManagerConnection.service == service,
               ScanLocation.user_id == uid, ScanLocation.enabled.is_(True)))).all()
    if not rows:
        return None
    files = (await db.execute(select(MediaFile.file_path, MediaFile.id)
             .where(MediaFile.user_id == uid, MediaFile.show_id == show_id))).all()
    matches = [(conn, folder) for conn, folder in rows
               if any(Path(path).is_relative_to(folder) for path, _ in files)]
    if len(matches) != 1:
        return None
    conn, folder = matches[0]
    link = await db.scalar(select(ManagedTitle).where(ManagedTitle.show_id == show_id,
                                                       ManagedTitle.connection_id == conn.id))
    paths = {Path(path): file_id for path, file_id in files if Path(path).is_relative_to(folder)}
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
    base = connection_url(conn)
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


class Automation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    include_dubs: bool = False
    confirmation: str | None = None


@router.get("/{service}/replacements")
async def preview_replacements(service: Service, user: Account, db: Database, include_dubs: bool = False,
                               offset: int = 0, location_id: int | None = None):
    conn = await find_connection(db, user.id, service, location_id)
    if not conn:
        raise HTTPException(404, "Connect the manager first.")
    if not 0 <= offset <= 10000000:
        raise HTTPException(400, "Invalid page.")
    conn, folder = await replacements.context(db, user.id, conn.id)
    return await replacements.preview(db, conn, folder, include_dubs, jobs.utcnow(), offset)


@router.put("/{service}/replacements")
async def set_replacements(service: Service, request: Automation, user: Account, db: Database,
                           location_id: int | None = None):
    async with jobs.job_manager.coordination:
        conn = await find_connection(db, user.id, service, location_id)
        if not conn:
            raise HTTPException(404, "Connect the manager first.")
        if request.enabled:
            conn, folder = await replacements.context(db, user.id, conn.id)
            if request.confirmation != replacements.preview_key(conn, folder, request.include_dubs):
                raise HTTPException(409, "Preview this library and dub option again before enabling requests.")
        await db.execute(delete(ReplacementPlan).where(ReplacementPlan.connection_id == conn.id))
        if request.enabled:
            db.add(ReplacementPlan(connection_id=conn.id, folder=folder, generation=uuid4().hex,
                include_dubs=request.include_dubs, next_run=jobs.utcnow()))
        await db.commit()
    return {"enabled": request.enabled}
