"""Scan API endpoints for managing scan locations and running scans."""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.api.jobs import catalog_idle
from app.core.jobs import ACTIVE, job_manager, scan_status
from app.models.database import get_db
from app.models.entities import Job, ScanLocation, User
from app.models.schemas import (
    DirectoryBrowseResponse,
    DirectoryEntry,
    ScanLocationCreate,
    ScanLocationResponse,
    ScanLocationUpdate,
    ScanMediaType,
    ScanStartRequest,
    ScanStatus,
    validate_media_root_path,
)

from app.core.scan_state import scan_state_manager

router = APIRouter()

# Root path for directory browsing (security boundary)
MEDIA_ROOT = "/media"


def _invalid_scan_input(message: str) -> HTTPException:
    """Build a consistent 400 validation response for scan endpoints."""
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "detail": "Invalid request input.",
            "errors": [message],
        },
    )


def _validate_scan_media_type(value: ScanMediaType | str) -> str:
    """Normalize media_type values to tv/movie/anime."""
    if isinstance(value, ScanMediaType):
        return value.value

    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {item.value for item in ScanMediaType}:
            return normalized

    raise _invalid_scan_input("media_type must be one of: tv, movie, anime.")


def resolve_media_path(path: str) -> Path:
    """Resolve and validate that a path stays within the scan media root.

    This helper is retained for compatibility with unit tests and any legacy
    callers that validate directory traversal constraints directly from this
    module.
    """
    media_root = Path(MEDIA_ROOT).resolve()
    candidate = Path(path)

    if not candidate.is_absolute():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path must be absolute",
        )

    try:
        resolved = candidate.resolve()
    except (TypeError, ValueError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid path",
        ) from exc

    try:
        resolved.relative_to(media_root)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path must be under /media/",
        ) from exc

    return resolved


# ============== Directory Browsing ==============


@router.get("/browse", response_model=DirectoryBrowseResponse)
async def browse_directories(
    current_user: Annotated[User, Depends(get_current_user)],
    path: str = Query(MEDIA_ROOT, description="Directory path to browse"),
):
    """List subdirectories at the given path for scan location selection."""
    try:
        resolved_path = validate_media_root_path(path)
    except ValueError as exc:
        raise _invalid_scan_input(str(exc)) from exc

    resolved = Path(resolved_path)
    if not resolved.exists() or not resolved.is_dir():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Directory not found",
        )

    directories = []
    try:
        for entry in sorted(resolved.iterdir()):
            if entry.is_dir() and not entry.name.startswith("."):
                directories.append(DirectoryEntry(name=entry.name, path=str(entry)))
    except PermissionError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission denied",
        )

    return DirectoryBrowseResponse(
        current_path=str(resolved),
        directories=directories,
    )


# ============== Scan Locations ==============


@router.get("/locations", response_model=list[ScanLocationResponse])
async def list_scan_locations(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List all configured scan locations."""
    result = await db.execute(
        select(ScanLocation)
        .where(ScanLocation.user_id == current_user.id)
        .order_by(ScanLocation.label)
    )
    locations = result.scalars().all()
    return locations


@router.post(
    "/locations",
    response_model=ScanLocationResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(catalog_idle, scope="function")],
)
async def create_scan_location(
    location: ScanLocationCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Add a new scan location."""
    # Defensive validation before persistence
    try:
        normalized_path = validate_media_root_path(location.path)
    except ValueError as exc:
        raise _invalid_scan_input(str(exc)) from exc
    media_type = _validate_scan_media_type(location.media_type)

    # Check if path already exists for the current user
    result = await db.execute(
        select(ScanLocation).where(
            ScanLocation.user_id == current_user.id,
            ScanLocation.path == normalized_path,
        )
    )
    existing = result.scalar_one_or_none()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Scan location with this path already exists",
        )

    new_location = ScanLocation(
        user_id=current_user.id,
        path=normalized_path,
        label=location.label,
        media_type=media_type,
        enabled=location.enabled,
    )
    db.add(new_location)
    await db.flush()
    await db.refresh(new_location)

    return new_location


@router.get("/locations/{location_id}", response_model=ScanLocationResponse)
async def get_scan_location(
    location_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get a specific scan location."""
    result = await db.execute(
        select(ScanLocation).where(
            ScanLocation.id == location_id,
            ScanLocation.user_id == current_user.id,
        )
    )
    location = result.scalar_one_or_none()

    if not location:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scan location not found",
        )

    return location


@router.patch("/locations/{location_id}", response_model=ScanLocationResponse, dependencies=[Depends(catalog_idle, scope="function")])
async def update_scan_location(
    location_id: int,
    updates: ScanLocationUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update a scan location."""
    result = await db.execute(
        select(ScanLocation).where(
            ScanLocation.id == location_id,
            ScanLocation.user_id == current_user.id,
        )
    )
    location = result.scalar_one_or_none()

    if not location:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scan location not found",
        )

    if updates.label is not None:
        location.label = updates.label
    if updates.media_type is not None:
        location.media_type = _validate_scan_media_type(updates.media_type)
    if updates.enabled is not None:
        location.enabled = updates.enabled

    await db.flush()
    await db.refresh(location)

    return location


@router.delete("/locations/{location_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(catalog_idle, scope="function")])
async def delete_scan_location(
    location_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete a scan location."""
    result = await db.execute(
        select(ScanLocation).where(
            ScanLocation.id == location_id,
            ScanLocation.user_id == current_user.id,
        )
    )
    location = result.scalar_one_or_none()

    if not location:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scan location not found",
        )

    from app.models.entities import ProfileAssignment
    from app.api.profiles import refresh
    from app.core.plex_settings import PREFERENCE, saved_choice
    from app.api.settings import set_user_preference
    choice = await saved_choice(db, current_user.id)
    if choice and any(item.location_id == location_id for item in choice.mappings):
        choice.mappings = [item for item in choice.mappings if item.location_id != location_id]
        await set_user_preference(db, current_user.id, PREFERENCE, choice.model_dump_json())
    assigned = await db.scalar(select(ProfileAssignment.id).where(ProfileAssignment.location_id == location_id))
    await db.execute(
        delete(ScanLocation).where(
            ScanLocation.id == location_id,
            ScanLocation.user_id == current_user.id,
        )
    )
    if assigned:
        await refresh(db, current_user.id)


# ============== Scan Operations ==============


@router.get("/status", response_model=ScanStatus)
async def get_scan_status(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get current scan status."""
    job = await db.scalar(select(Job).where(Job.user_id == current_user.id, Job.kind == "scan").order_by(Job.id.desc()).limit(1))
    if not job:
        return ScanStatus(is_running=False)
    from app.core.job_history import warning_targets
    status = scan_status(job)
    status.warning_files = await warning_targets(db, current_user.id, status.warning_paths)
    return status


@router.post("/start", response_model=ScanStatus, status_code=status.HTTP_202_ACCEPTED)
async def start_scan(
    request: ScanStartRequest,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Start a new scan."""
    # Get locations to scan
    if request.location_ids:
        requested_location_ids = set(request.location_ids)
        result = await db.execute(
            select(ScanLocation).where(
                ScanLocation.id.in_(request.location_ids),
                ScanLocation.user_id == current_user.id,
            )
        )
        requested_locations = result.scalars().all()

        if len(requested_locations) != len(requested_location_ids):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more scan locations not found",
            )

        locations = [location for location in requested_locations if location.enabled]
    else:
        result = await db.execute(
            select(ScanLocation).where(
                ScanLocation.user_id == current_user.id,
                ScanLocation.enabled == True,
            )
        )
        locations = result.scalars().all()

    if not locations:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No enabled scan locations found",
        )

    job = await job_manager.enqueue(db, current_user.id, "scan", {
        "location_ids": [loc.id for loc in locations], "incremental": request.incremental,
    }, locations={(loc.id, loc.path, loc.media_type) for loc in locations})
    return scan_status(job)


@router.post("/cancel", response_model=ScanStatus)
async def cancel_scan(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Cancel the current scan."""
    async with job_manager.coordination:
        job = await db.scalar(select(Job).where(Job.user_id == current_user.id, Job.kind == "scan", Job.status.in_(ACTIVE)).limit(1))
        if not job:
            raise HTTPException(400, "No scan is currently queued or running")
        await db.refresh(job)
        await job_manager.cancel(db, job)
        return scan_status(job)
