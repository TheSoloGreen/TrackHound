"""Separate catalog verification from explicitly reviewed physical edits."""
import asyncio
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from app.core import audio_preview
from app.models.entities import ScanLocation
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.api.jobs import catalog_idle
from app.core import jobs
from app.core.analyzer import normalize_language
from app.core.issue_catalog import apply_evaluation
from app.core.language_edit import preview
from app.core.profiles import load_policies
from app.core.verification import require_unchanged, review_language, track_evidence
from app.models.database import get_db
from app.models.entities import User, MediaFile
from app.models.schemas import MediaFileResponse, JobResponse

router = APIRouter(prefix="/files/{file_id}/tracks/{track_index}")
Account = Annotated[User, Depends(get_current_user)]
Database = Annotated[AsyncSession, Depends(get_db)]


class VerifyLanguage(BaseModel):
    language: str | None
    expected_last_scanned: datetime
    previous: str | None
    confirm: Literal[True]

    @field_validator("language")
    @classmethod
    def validate_language(cls, value):
        if value is None:
            return None
        language = normalize_language(value)
        if not language:
            raise ValueError("Choose a supported language code.")
        return language


class TagApproval(BaseModel):
    key: str = Field(pattern="^[a-f0-9]{64}$")
    confirm: Literal[True]


async def owned_track(db, uid, file_id, index):
    file = await db.scalar(select(MediaFile).options(selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show), selectinload(MediaFile.issue_records))
                           .where(MediaFile.user_id == uid, MediaFile.id == file_id))
    tracks = [t for t in file.audio_tracks if t.track_index == index] if file else []
    if len(tracks) != 1 or index < 0:
        raise HTTPException(404, "Audio track not found.")
    return file, tracks[0]


@router.put("/verification", response_model=MediaFileResponse, dependencies=[Depends(catalog_idle, scope="function")])
async def verify(file_id: int, track_index: int, request: VerifyLanguage, user: Account, db: Database):
    from app.api.media import _require_current_selection, _build_media_file_response
    file, track = await owned_track(db, user.id, file_id, track_index)
    _require_current_selection(file, request.expected_last_scanned)
    if request.previous != track.verified_language:
        raise HTTPException(409, "The verification has changed. Refresh before reviewing again.")
    await asyncio.to_thread(require_unchanged, file)
    review_language(file, track, request.language, user.id)
    policy = (await load_policies(db, user.id)).resolve(file.file_path, file.show_id)
    apply_evaluation(file, policy, [track_evidence(t) for t in file.audio_tracks], bool(file.show and file.show.is_anime))
    await db.flush()
    return _build_media_file_response(file)


class Sample(BaseModel):
    expected_last_scanned: datetime
    start: int = Field(ge=0, le=2147483647, strict=True)


async def preview_roots(db, user_id):
    if not (await audio_preview.policy(db, user_id))["enabled"]:
        raise HTTPException(403, "Audio previews are disabled.")
    return (await db.scalars(select(ScanLocation.path).where(
        ScanLocation.user_id == user_id, ScanLocation.enabled.is_(True)))).all()


@router.post("/sample", response_class=Response)
async def sample(file_id: int, track_index: int, body: Sample, request: Request, user: Account, db: Database):
    from app.api.media import _require_current_selection
    roots = await preview_roots(db, user.id)
    file, _ = await owned_track(db, user.id, file_id, track_index)
    _require_current_selection(file, body.expected_last_scanned)
    await db.commit()  # Release the database connection during conversion.
    clip = await audio_preview.excerpt(file, roots, track_index, body.start, request)
    roots = await preview_roots(db, user.id)
    await asyncio.to_thread(audio_preview.checked_path, file, roots)
    return Response(clip, media_type="audio/mpeg", headers={"Cache-Control": "private, no-store"})


@router.get("/tag-preview")
async def tag_preview(file_id: int, track_index: int, user: Account, db: Database):
    file, track = await owned_track(db, user.id, file_id, track_index)
    return await asyncio.to_thread(preview, file, track)


@router.post("/tag", response_model=JobResponse, status_code=202)
async def tag(file_id: int, track_index: int, approval: TagApproval, user: Account, db: Database):
    file, track = await owned_track(db, user.id, file_id, track_index)
    plan = await asyncio.to_thread(preview, file, track)
    if plan["key"] != approval.key:
        raise HTTPException(409, "The language plan is stale. Review it again.")
    return await jobs.job_manager.enqueue(db, user.id, "language_tag",
                                          dict(file_id=file_id, track_index=track_index, key=approval.key),
                                          selection=(file.file_path, file.last_scanned))
