"""Paginated local dub coverage. Counts use the same files as the Files filters."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.api.auth import get_current_user
from app.core.issue_filters import SCAN_FAILED, NEEDS_REVIEW
from app.models.database import get_db
from app.models.entities import MediaFile, MediaCoverage, Season, Show, User

router = APIRouter()


@router.get("/dubs")
async def local_dubs(current_user: Annotated[User, Depends(get_current_user)],
                     db: Annotated[AsyncSession, Depends(get_db)],
                     language: str = Query(pattern="^[a-z]{2}$"), legacy_anime: bool = False,
                     search: str = Query("", max_length=512),
                     status: Literal["full", "partial", "missing", "unknown"] | None = None,
                     page: int = Query(1, ge=1, le=1_000_000_000)):
    uid = current_user.id
    if legacy_anime and language != "en":
        raise HTTPException(422, "The original anime filter tracks English only.")
    if legacy_anime:
        audio = func.coalesce(MediaFile.dub_status, "unknown")
        subtitles = MediaFile.english_subtitles.in_(("embedded", "external"))
    else:
        audio = MediaCoverage.status
        sub = aliased(MediaCoverage)
        subtitles = MediaFile.coverage.of_type(sub).any(and_(
            sub.kind.in_(("subtitle", "optional_sub")), sub.status == "available"))
    files = select(Show.id.label("show_id"), Show.title, Show.media_type, Season.id.label("season_id"),
                   Season.season_number, audio.label("audio"), NEEDS_REVIEW.label("review"),
                   subtitles.label("subtitles")).select_from(MediaFile).join(Show, MediaFile.show_id == Show.id
                   ).outerjoin(Season, and_(Season.id == MediaFile.season_id, Season.show_id == Show.id)
                   ).where(MediaFile.user_id == uid, Show.user_id == uid, ~SCAN_FAILED)
    if legacy_anime:
        files = files.where(Show.is_anime.is_(True))
    else:
        files = files.join(MediaCoverage, and_(MediaCoverage.media_file_id == MediaFile.id,
                            MediaCoverage.kind == "follow", MediaCoverage.language == language))
    if search.strip():
        files = files.where(Show.title.icontains(search.strip(), autoescape=True))
    rows = files.subquery()
    available = func.count().filter(rows.c.audio == "available")
    unknown = func.count().filter(rows.c.audio == "unknown")
    state = case((available == func.count(), "full"), (available > 0, "partial"),
                 (unknown > 0, "unknown"), else_="missing")
    totals = (func.count().label("total"), available.label("available"), unknown.label("unknown"),
              func.count().filter(rows.c.audio == "missing").label("missing"),
              func.count().filter(rows.c.review).label("review"),
              func.count().filter(rows.c.subtitles).label("subtitles"), state.label("status"))
    keys = (rows.c.show_id, rows.c.title, rows.c.media_type)
    shows = select(*keys, *totals).group_by(*keys).subquery()
    counts = dict((await db.execute(select(shows.c.status, func.count()).group_by(shows.c.status))).all())
    query = select(shows).order_by(func.lower(shows.c.title), shows.c.show_id)
    if status:
        query = query.where(shows.c.status == status)
    items = {r.show_id: dict(r, seasons=[]) for r in (
        await db.execute(query.offset((page - 1) * 25).limit(25))).mappings()}
    if items:
        season_keys = (rows.c.show_id, rows.c.season_id, rows.c.season_number)
        seasons = select(*season_keys, *totals).where(rows.c.show_id.in_(items), rows.c.season_id.is_not(None)
                  ).group_by(*season_keys).order_by(rows.c.show_id, rows.c.season_number)
        for row in (await db.execute(seasons)).mappings():
            items[row.show_id]["seasons"].append(dict(row))
    return {"items": list(items.values()), "counts": counts, "page": page, "page_size": 25,
            "total": counts.get(status, 0) if status else sum(counts.values())}
