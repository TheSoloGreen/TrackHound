"""Media API endpoints for querying shows, seasons, and files."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from math import ceil
from typing import Annotated, Optional, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select, func, and_, or_, delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import get_current_user
from app.api.jobs import catalog_idle
from app.core.jobs import job_manager
from app.models.database import get_db
from app.models.entities import User, Show, Season, MediaFile, AudioTrack, ScanLocation, UserPreference
from app.models.schemas import (
    AudioTrackResponse,
    ShowResponse,
    ShowDetailResponse,
    ShowUpdate,
    ShowListResponse,
    SeasonResponse,
    SeasonDetailResponse,
    MediaFileResponse,
    MediaFileListResponse,
    DashboardStats,
    UpdateDefaultAudioRequest,
    UpdateDefaultAudioResponse,
    AudioTrackRemovalRequest,
    AudioTrackRemovalResponse,
    AudioTrackRemovalPlan,
    BulkRescanResponse,
    MediaEditCapabilities,
    JobResponse,
)
from app.services.exporter import Exporter
from app.core.issue_filters import issue_predicate
from app.core.artwork import artwork_reference, artwork_url
from app.core.encryption import decrypt_value
from app.core.plex_connector import artwork_connector, PlexArtworkError
from app.models.schemas import IssueCategory, LanguageReviewRequest

router = APIRouter()

from app.core.analyzer import ANALYSIS_VERSION, AudioAnalyzer, AudioAnalysisError, require_successful_analysis
from app.core.media_access import get_media_edit_capabilities
from app.core.classification import classify_show
from app.core.anime import record_subtitles, sidecar_status
from app.core.audio_roles import audio_role, select_main_track
from app.core.issue_catalog import apply_evaluation, legacy_issues
from app.core.audio_policy import policy_revision, removal_warnings
from app.core.preference_engine import PreferenceEngine, AudioPreferences
from app.core.audio_fixer import (
    AudioTrackRemovalError,
    build_keep_audio_track_indices,
    remove_unwanted_audio_tracks,
    set_default_track_by_index,
)
from app.models.schemas import AudioPreferences as AudioPreferencesSchema


def _build_issue_predicate(*patterns: str):
    """Build a SQL predicate that matches any known issue representation."""
    return or_(*[MediaFile.issue_details.ilike(pattern) for pattern in patterns])


AnimeFilter = Literal["dub_missing", "dub_available", "dub_unknown", "sub_missing", "sub_unknown", "sub_unchecked"]
ANIME_FILTERS = {
    "dub_missing": MediaFile.dub_status == "missing",
    "dub_available": MediaFile.dub_status == "available",
    "dub_unknown": or_(MediaFile.dub_status.is_(None), MediaFile.dub_status == "unknown"),
    "sub_missing": MediaFile.english_subtitles == "missing",
    "sub_unknown": MediaFile.english_subtitles == "unknown",
    "sub_unchecked": MediaFile.english_subtitles.is_(None),
}


def _build_media_file_filters(
    current_user: User,
    has_issues: Optional[bool] = None,
    show_id: Optional[int] = None,
    search: Optional[str] = None,
    issue_category: Optional[IssueCategory] = None,
    media_type: Optional[Literal["tv", "movie", "anime"]] = None,
    file_id: Optional[int] = None,
    anime_filter: Optional[AnimeFilter] = None,
) -> list:
    """Build shared media-file filters for list/export endpoints."""
    filters = [MediaFile.user_id == current_user.id]

    if has_issues is not None:
        filters.append(MediaFile.has_issues == has_issues)
    if show_id is not None:
        filters.append(
            or_(
                MediaFile.season_id.in_(
                    select(Season.id).where(
                        Season.show_id == show_id,
                        Season.show.has(Show.user_id == current_user.id),
                    )
                ),
                MediaFile.show_id == show_id,
            )
        )
    if search:
        filters.append(MediaFile.filename.ilike(f"%{search}%"))
    if issue_category:
        filters.append(issue_predicate(issue_category))
    if media_type:
        filters.append(MediaFile.show.has(and_(Show.user_id == current_user.id, Show.media_type == media_type)))
    if anime_filter:
        filters.extend([MediaFile.show.has(and_(Show.user_id == current_user.id, Show.is_anime.is_(True))), ANIME_FILTERS[anime_filter]])
    if file_id is not None:
        filters.append(MediaFile.id == file_id)

    return filters


def _media_user_scope_filters(current_user: User) -> list:
    """Return media filters scoped to the current user when ownership fields exist."""
    filters = []
    if hasattr(MediaFile, "user_id"):
        filters.append(MediaFile.user_id == current_user.id)
    return filters


def _show_user_scope_filters(current_user: User) -> list:
    """Return show filters scoped to the current user when ownership fields exist."""
    filters = []
    if hasattr(Show, "user_id"):
        filters.append(Show.user_id == current_user.id)
    return filters


def _scan_location_user_scope_filters(current_user: User) -> list:
    """Return scan-location filters scoped to the current user when ownership fields exist."""
    filters = []
    if hasattr(ScanLocation, "user_id"):
        filters.append(ScanLocation.user_id == current_user.id)
    return filters


def _build_audio_track_responses(audio_tracks: list) -> list[AudioTrackResponse]:
    """Build AudioTrackResponse list from ORM objects."""
    return [
        AudioTrackResponse(
            id=at.id,
            track_index=at.track_index,
            language=at.language,
            language_raw=at.language_raw,
            codec=at.codec,
            channels=at.channels,
            channel_layout=at.channel_layout,
            bitrate=at.bitrate,
            is_default=at.is_default,
            is_forced=at.is_forced,
            title=at.title,
            role=audio_role({"title": at.title}),
        )
        for at in sorted(audio_tracks, key=lambda a: a.track_index)
    ]


def _build_media_file_response(mf: MediaFile) -> MediaFileResponse:
    """Build MediaFileResponse from ORM object."""
    return MediaFileResponse(
        id=mf.id,
        file_path=mf.file_path,
        filename=mf.filename,
        episode_number=mf.episode_number,
        episode_title=mf.episode_title,
        file_size=mf.file_size,
        container_format=mf.container_format,
        duration_ms=mf.duration_ms,
        last_scanned=mf.last_scanned,
        has_issues=mf.has_issues,
        issue_details=mf.issue_details,
        language_review_note=mf.language_review_note,
        issues=[{"code": issue.code, "severity": issue.severity, "message": issue.message, "details": issue.details}
                for issue in mf.issue_records] if mf.issue_evaluation_version is not None else
               [issue.to_dict() for issue in legacy_issues(mf.issue_details, mf.has_issues)],
        issue_evaluation_version=mf.issue_evaluation_version,
        analysis_version=mf.analysis_version,
        dub_status=mf.dub_status,
        english_subtitles=mf.english_subtitles,
        issue_policy_revision=mf.issue_policy_revision,
        audio_tracks=_build_audio_track_responses(mf.audio_tracks),
        edit_capabilities=get_media_edit_capabilities(mf.file_path),
    )


def _audio_track_to_dict(track: AudioTrack) -> dict:
    """Convert ORM audio track to scanner-like dict."""
    return {
        "index": track.track_index,
        "language": track.language,
        "language_raw": track.language_raw,
        "codec": track.codec,
        "channels": track.channels,
        "channel_layout": track.channel_layout,
        "bitrate": track.bitrate,
        "is_default": track.is_default,
        "is_forced": track.is_forced,
        "title": track.title,
    }


async def _load_user_audio_preferences(db: AsyncSession, user_id: int) -> AudioPreferences:
    """Load per-user audio preferences with safe defaults."""
    result = await db.execute(
        select(UserPreference).where(
            UserPreference.user_id == user_id,
            UserPreference.key == "audio_preferences",
        )
    )
    pref = result.scalar_one_or_none()
    if not pref or not pref.value:
        return AudioPreferences()

    try:
        parsed = AudioPreferencesSchema.model_validate_json(pref.value)
    except Exception:
        return AudioPreferences()

    return AudioPreferences(
        require_english_non_anime=parsed.require_english_non_anime,
        require_japanese_anime=parsed.require_japanese_anime,
        require_dual_audio_anime=parsed.require_dual_audio_anime,
        require_english_subtitles_anime=parsed.require_english_subtitles_anime,
        check_default_track=parsed.check_default_track,
        preferred_codecs=parsed.preferred_codecs,
        auto_fix_english_default_non_anime=parsed.auto_fix_english_default_non_anime,
    )




async def _load_user_audio_track_keep_languages(db: AsyncSession, user_id: int) -> list[str]:
    """Load the user's default audio languages to keep during track removal."""
    result = await db.execute(
        select(UserPreference).where(
            UserPreference.user_id == user_id,
            UserPreference.key == "audio_preferences",
        )
    )
    pref = result.scalar_one_or_none()
    if not pref or not pref.value:
        return AudioPreferencesSchema().audio_track_keep_languages

    try:
        parsed = AudioPreferencesSchema.model_validate_json(pref.value)
    except Exception:
        return AudioPreferencesSchema().audio_track_keep_languages
    return parsed.audio_track_keep_languages


async def _refresh_media_file_analysis(db: AsyncSession, mf: MediaFile, current_user: User) -> None:
    """Re-analyze one media file and refresh audio track + issue metadata."""
    analyzer = AudioAnalyzer()
    # Worker sessions use expire_on_commit=False. Release the read snapshot
    # before probing so queue admissions cannot invalidate a SQLite WAL upgrade.
    await db.commit()
    try:
        before = await asyncio.to_thread(Path(mf.file_path).stat)
        refreshed_audio = require_successful_analysis(
            await asyncio.to_thread(analyzer.analyze, mf.file_path)
        )
        after = await asyncio.to_thread(Path(mf.file_path).stat)
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
            raise AudioAnalysisError("File changed during analysis. Please rescan it again.")
    except (AudioAnalysisError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Analysis could not be refreshed; previous metadata was preserved. {exc}",
        ) from exc
    refreshed_tracks = refreshed_audio.get("audio_tracks", [])

    await db.refresh(mf, attribute_names=["show", "issue_records"])

    await db.execute(delete(AudioTrack).where(AudioTrack.media_file_id == mf.id))
    for track_info in refreshed_tracks:
        db.add(
            AudioTrack(
                media_file_id=mf.id,
                track_index=track_info.get("index", 0),
                language=track_info.get("language"),
                language_raw=track_info.get("language_raw"),
                codec=track_info.get("codec"),
                channels=track_info.get("channels"),
                channel_layout=track_info.get("channel_layout"),
                bitrate=track_info.get("bitrate"),
                is_default=track_info.get("is_default", False),
                is_forced=track_info.get("is_forced", False),
                title=track_info.get("title"),
            )
        )

    mf.container_format = refreshed_audio.get("container")
    mf.duration_ms = refreshed_audio.get("duration_ms")
    mf.analysis_version = ANALYSIS_VERSION
    record_subtitles(mf, refreshed_audio, await asyncio.to_thread(sidecar_status, mf.file_path))
    mf.last_scanned = datetime.now(timezone.utc).replace(tzinfo=None)
    mf.file_size = after.st_size
    mf.last_modified = datetime.fromtimestamp(after.st_mtime)

    audio_preferences = await _load_user_audio_preferences(db, current_user.id)
    preference_engine = PreferenceEngine(audio_preferences)
    is_anime = bool(mf.show and mf.show.is_anime)
    apply_evaluation(mf, preference_engine, refreshed_tracks, is_anime)

    await db.flush()
    await db.refresh(mf, attribute_names=["audio_tracks", "show"])

# ============== Dashboard Stats ==============


@router.get("/capabilities", response_model=MediaEditCapabilities)
async def media_edit_capabilities(
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Report instance-level editing capabilities; files may have stricter access."""
    return get_media_edit_capabilities()


def _require_editable_current_file(mf: MediaFile, operation: Literal["default", "remove"]) -> None:
    capabilities = get_media_edit_capabilities(mf.file_path)
    reason = capabilities.default_audio_reason if operation == "default" else capabilities.track_removal_reason
    if reason:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=reason)
    try:
        stat = Path(mf.file_path).stat()
    except OSError as exc:
        raise HTTPException(status_code=409, detail="The media file is unavailable. Rescan before editing.") from exc
    if stat.st_size != mf.file_size or datetime.fromtimestamp(stat.st_mtime) != mf.last_modified:
        raise HTTPException(status_code=409, detail="The file has changed since its last scan. Rescan before editing.")


def _require_current_selection(mf, expected):
    if expected is not None and expected.tzinfo is not None:
        expected = expected.astimezone(timezone.utc).replace(tzinfo=None)
    if expected is None or expected != mf.last_scanned.replace(tzinfo=None):
        raise HTTPException(status_code=409, detail="The track selection is out of date. Refresh the file and review the tracks again.")


@router.get("/stats", response_model=DashboardStats)
async def get_dashboard_stats(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get dashboard statistics."""
    show_scope_filters = _show_user_scope_filters(current_user)
    media_scope_filters = _media_user_scope_filters(current_user)
    scan_scope_filters = _scan_location_user_scope_filters(current_user)

    total_titles = await db.scalar(select(func.count(Show.id)).where(*show_scope_filters)) or 0

    movie_count = await db.scalar(
        select(func.count(Show.id)).where(*show_scope_filters, Show.media_type == "movie")
    ) or 0
    tv_count = await db.scalar(
        select(func.count(Show.id)).where(*show_scope_filters, Show.media_type == "tv")
    ) or 0
    anime_count = await db.scalar(
        select(func.count(Show.id)).where(*show_scope_filters, Show.media_type == "anime")
    ) or 0

    total_files = await db.scalar(select(func.count(MediaFile.id)).where(*media_scope_filters)) or 0

    files_with_issues = await db.scalar(
        select(func.count(MediaFile.id)).where(*media_scope_filters, MediaFile.has_issues == True)
    ) or 0

    missing_english_predicate = issue_predicate("missing_english")
    missing_japanese_predicate = issue_predicate("missing_japanese")
    missing_dual_audio_predicate = issue_predicate("missing_dual_audio")
    preferred_predicate = issue_predicate("preferred_not_default")

    async def _count_by_issue_and_media_type(issue_predicate, media_type: str) -> int:
        return (
            await db.scalar(
                select(func.count(MediaFile.id))
                .join(Show, Show.id == MediaFile.show_id)
                .where(
                    MediaFile.user_id == current_user.id,
                    Show.user_id == current_user.id,
                    Show.media_type == media_type,
                    issue_predicate,
                )
            )
            or 0
        )

    missing_english_count = await db.scalar(
        select(func.count(MediaFile.id)).where(*media_scope_filters, missing_english_predicate)
    ) or 0
    missing_japanese_count = await db.scalar(
        select(func.count(MediaFile.id)).where(*media_scope_filters, missing_japanese_predicate)
    ) or 0
    missing_dual_audio_count = await db.scalar(
        select(func.count(MediaFile.id)).where(*media_scope_filters, missing_dual_audio_predicate)
    ) or 0

    missing_english_movies_count = await _count_by_issue_and_media_type(missing_english_predicate, "movie")
    missing_english_tv_count = await _count_by_issue_and_media_type(missing_english_predicate, "tv")
    missing_english_anime_count = await _count_by_issue_and_media_type(missing_english_predicate, "anime")

    missing_japanese_movies_count = await _count_by_issue_and_media_type(missing_japanese_predicate, "movie")
    missing_japanese_tv_count = await _count_by_issue_and_media_type(missing_japanese_predicate, "tv")
    missing_japanese_anime_count = await _count_by_issue_and_media_type(missing_japanese_predicate, "anime")

    missing_dual_audio_movies_count = await _count_by_issue_and_media_type(missing_dual_audio_predicate, "movie")
    missing_dual_audio_tv_count = await _count_by_issue_and_media_type(missing_dual_audio_predicate, "tv")
    missing_dual_audio_anime_count = await _count_by_issue_and_media_type(missing_dual_audio_predicate, "anime")

    last_scan = await db.scalar(
        select(func.max(ScanLocation.last_scanned)).where(*scan_scope_filters)
    )
    if last_scan is None:
        last_scan = await db.scalar(
            select(func.max(MediaFile.last_scanned)).where(*media_scope_filters)
        )

    anime_counts = (await db.execute(
        select(*(func.count().filter(condition).label(key) for key, condition in ANIME_FILTERS.items()))
        .select_from(MediaFile).join(Show, Show.id == MediaFile.show_id)
        .where(MediaFile.user_id == current_user.id, Show.user_id == current_user.id, Show.is_anime.is_(True))
    )).mappings().one()
    return DashboardStats(
        anime_counts=dict(anime_counts),
        total_titles=total_titles,
        total_files=total_files,
        total_files_with_issues=files_with_issues,
        movie_count=movie_count,
        tv_count=tv_count,
        anime_count=anime_count,
        missing_english_count=missing_english_count,
        missing_japanese_count=missing_japanese_count,
        missing_dual_audio_count=missing_dual_audio_count,
        missing_english_movies_count=missing_english_movies_count,
        missing_english_tv_count=missing_english_tv_count,
        missing_english_anime_count=missing_english_anime_count,
        missing_japanese_movies_count=missing_japanese_movies_count,
        missing_japanese_tv_count=missing_japanese_tv_count,
        missing_japanese_anime_count=missing_japanese_anime_count,
        missing_dual_audio_movies_count=missing_dual_audio_movies_count,
        missing_dual_audio_tv_count=missing_dual_audio_tv_count,
        missing_dual_audio_anime_count=missing_dual_audio_anime_count,
        preferred_not_default_count=await db.scalar(select(func.count(MediaFile.id)).where(*media_scope_filters, preferred_predicate)) or 0,
        preferred_not_default_movies_count=await _count_by_issue_and_media_type(preferred_predicate, "movie"),
        preferred_not_default_tv_count=await _count_by_issue_and_media_type(preferred_predicate, "tv"),
        preferred_not_default_anime_count=await _count_by_issue_and_media_type(preferred_predicate, "anime"),
        last_scan=last_scan,
    )


# ============== Shows / Library ==============


@router.get("/shows", response_model=ShowListResponse)
async def list_shows(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    media_type: Optional[str] = None,
    is_anime: Optional[bool] = None,
    has_issues: Optional[bool] = None,
    search: Optional[str] = None,
):
    """List all titles with pagination and filters."""
    # Subqueries for season-based counts (TV/anime)
    season_count_sq = (
        select(Season.show_id, func.count(Season.id).label("season_count"))
        .join(Show, Show.id == Season.show_id)
        .where(Show.user_id == current_user.id)
        .group_by(Season.show_id)
        .subquery()
    )
    episode_count_sq = (
        select(Season.show_id, func.count(MediaFile.id).label("episode_count"))
        .join(MediaFile, MediaFile.season_id == Season.id)
        .join(Show, Show.id == Season.show_id)
        .where(Show.user_id == current_user.id, MediaFile.user_id == current_user.id)
        .group_by(Season.show_id)
        .subquery()
    )
    season_issues_sq = (
        select(Season.show_id, func.count(MediaFile.id).label("season_issues"))
        .join(MediaFile, MediaFile.season_id == Season.id)
        .join(Show, Show.id == Season.show_id)
        .where(MediaFile.has_issues == True, Show.user_id == current_user.id, MediaFile.user_id == current_user.id)
        .group_by(Season.show_id)
        .subquery()
    )

    # Subqueries for direct file counts (movies)
    direct_file_count_sq = (
        select(
            MediaFile.show_id,
            func.count(MediaFile.id).label("direct_file_count"),
        )
        .where(
            MediaFile.show_id.isnot(None),
            MediaFile.season_id.is_(None),
            MediaFile.user_id == current_user.id,
        )
        .group_by(MediaFile.show_id)
        .subquery()
    )
    direct_issues_sq = (
        select(
            MediaFile.show_id,
            func.count(MediaFile.id).label("direct_issues"),
        )
        .where(
            MediaFile.show_id.isnot(None),
            MediaFile.season_id.is_(None),
            MediaFile.has_issues == True,
            MediaFile.user_id == current_user.id,
        )
        .group_by(MediaFile.show_id)
        .subquery()
    )

    # Base query
    query = (
        select(
            Show,
            func.coalesce(season_count_sq.c.season_count, 0).label("season_count"),
            func.coalesce(episode_count_sq.c.episode_count, 0).label("episode_count"),
            func.coalesce(season_issues_sq.c.season_issues, 0).label("season_issues"),
            func.coalesce(direct_file_count_sq.c.direct_file_count, 0).label("direct_file_count"),
            func.coalesce(direct_issues_sq.c.direct_issues, 0).label("direct_issues"),
        )
        .outerjoin(season_count_sq, season_count_sq.c.show_id == Show.id)
        .outerjoin(episode_count_sq, episode_count_sq.c.show_id == Show.id)
        .outerjoin(season_issues_sq, season_issues_sq.c.show_id == Show.id)
        .outerjoin(direct_file_count_sq, direct_file_count_sq.c.show_id == Show.id)
        .outerjoin(direct_issues_sq, direct_issues_sq.c.show_id == Show.id)
    ).where(Show.user_id == current_user.id)

    # Apply filters
    filters = []
    if media_type is not None:
        filters.append(Show.media_type == media_type)
    if is_anime is not None:
        filters.append(Show.is_anime == is_anime)
    if search:
        filters.append(Show.title.ilike(f"%{search}%"))
    if has_issues is not None:
        total_issues = (
            func.coalesce(season_issues_sq.c.season_issues, 0)
            + func.coalesce(direct_issues_sq.c.direct_issues, 0)
        )
        if has_issues:
            filters.append(total_issues > 0)
        else:
            filters.append(total_issues == 0)

    if filters:
        query = query.where(and_(*filters))

    # Total count
    count_query = select(func.count()).select_from(query.subquery())
    total = await db.scalar(count_query) or 0

    # Pagination
    query = query.order_by(Show.title).offset((page - 1) * page_size).limit(page_size)

    result = await db.execute(query)
    rows = result.all()

    show_responses = []
    for row in rows:
        show = row[0]
        season_count = row[1]
        episode_count = row[2]
        s_issues = row[3]
        direct_files = row[4]
        d_issues = row[5]

        show_responses.append(
            ShowResponse(
                id=show.id,
                title=show.title,
                media_type=show.media_type,
                base_media_type=show.base_media_type,
                is_anime=show.is_anime,
                anime_source=show.anime_source,
                thumb_url=artwork_url(show),
                season_count=season_count,
                episode_count=episode_count,
                file_count=direct_files,
                issues_count=s_issues + d_issues,
                created_at=show.created_at,
                updated_at=show.updated_at,
            )
        )

    return ShowListResponse(
        items=show_responses,
        total=total,
        page=page,
        page_size=page_size,
        pages=ceil(total / page_size) if total > 0 else 1,
    )


@router.get("/shows/{show_id}/artwork")
async def get_show_artwork(
    show_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    show = await db.scalar(select(Show).where(Show.id == show_id, Show.user_id == current_user.id))
    reference = artwork_reference(show.thumb_url) if show else None
    if reference is None:
        raise HTTPException(status_code=404, detail="Artwork not found")
    if not current_user.plex_token:
        raise HTTPException(status_code=503, detail="Connect Plex to load artwork.")
    try:
        token = decrypt_value(current_user.plex_token)
        content, content_type = await asyncio.to_thread(artwork_connector(token).fetch_artwork, reference)
    except (ValueError, PlexArtworkError):
        raise HTTPException(status_code=503, detail="Plex artwork is unavailable.") from None
    return Response(content=content, media_type=content_type,
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/shows/{show_id}", response_model=ShowDetailResponse)
async def get_show(
    show_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get title details with seasons (TV/anime) or files (movies)."""
    result = await db.execute(
        select(Show)
        .options(
            selectinload(Show.seasons),
            selectinload(Show.media_files).selectinload(MediaFile.audio_tracks),
        )
        .where(Show.id == show_id, Show.user_id == current_user.id)
    )
    show = result.scalar_one_or_none()

    if not show:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Title not found",
        )

    # Build season responses (TV/anime)
    season_responses = []
    total_episode_count = 0
    total_season_issues = 0

    season_ids = [s.id for s in show.seasons]
    season_counts = {}
    if season_ids:
        count_result = await db.execute(
            select(
                MediaFile.season_id,
                func.count(MediaFile.id).label("episode_count"),
                func.count(MediaFile.id).filter(MediaFile.has_issues == True).label("issues_count"),
            )
            .where(
                MediaFile.season_id.in_(season_ids),
                MediaFile.user_id == current_user.id,
            )
            .group_by(MediaFile.season_id)
        )
        for row in count_result.all():
            season_counts[row[0]] = {"episodes": row[1], "issues": row[2]}

    for season in sorted(show.seasons, key=lambda s: s.season_number):
        counts = season_counts.get(season.id, {"episodes": 0, "issues": 0})
        season_responses.append(
            SeasonResponse(
                id=season.id,
                season_number=season.season_number,
                episode_count=counts["episodes"],
                issues_count=counts["issues"],
            )
        )
        total_episode_count += counts["episodes"]
        total_season_issues += counts["issues"]

    # Build direct file responses (movies — files linked via show_id, no season)
    direct_files = [mf for mf in show.media_files if mf.season_id is None]
    media_file_responses = [_build_media_file_response(mf) for mf in direct_files]
    direct_issues = sum(1 for mf in direct_files if mf.has_issues)

    return ShowDetailResponse(
        id=show.id,
        title=show.title,
        media_type=show.media_type,
        base_media_type=show.base_media_type,
        is_anime=show.is_anime,
        anime_source=show.anime_source,
        thumb_url=artwork_url(show),
        season_count=len(season_responses),
        episode_count=total_episode_count,
        file_count=len(media_file_responses),
        issues_count=total_season_issues + direct_issues,
        created_at=show.created_at,
        updated_at=show.updated_at,
        seasons=season_responses,
        media_files=media_file_responses,
    )


@router.patch("/shows/{show_id}", response_model=ShowResponse)
async def update_show(
    show_id: int,
    updates: ShowUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update title properties."""
    result = await db.execute(select(Show).where(Show.id == show_id, Show.user_id == current_user.id))
    show = result.scalar_one_or_none()

    if not show:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Title not found",
        )

    if updates.media_type is not None or updates.is_anime is not None:
        base_type = updates.media_type.value if updates.media_type in ("tv", "movie") else show.base_media_type
        is_anime = updates.is_anime if updates.is_anime is not None else updates.media_type == "anime"
        classify_show(show, is_anime, "manual", base_type)
        # Re-evaluate cached tracks immediately; classification does not edit media.
        engine = PreferenceEngine(await _load_user_audio_preferences(db, current_user.id))
        files = (await db.scalars(select(MediaFile).options(selectinload(MediaFile.audio_tracks)).where(
            MediaFile.show_id == show.id, MediaFile.user_id == current_user.id))).all()
        for media_file in files:
            apply_evaluation(media_file, engine, [_audio_track_to_dict(track) for track in media_file.audio_tracks], show.is_anime)
    await db.flush()

    # Counts
    season_count = await db.scalar(
        select(func.count(Season.id)).where(Season.show_id == show.id)
    ) or 0
    episode_count = await db.scalar(
        select(func.count(MediaFile.id)).join(Season).where(
            Season.show_id == show.id,
            MediaFile.user_id == current_user.id,
        )
    ) or 0
    file_count = await db.scalar(
        select(func.count(MediaFile.id)).where(
            MediaFile.show_id == show.id,
            MediaFile.season_id.is_(None),
            MediaFile.user_id == current_user.id,
        )
    ) or 0
    issues_count = await db.scalar(
        select(func.count(MediaFile.id)).where(
            or_(
                MediaFile.season_id.in_(select(Season.id).where(Season.show_id == show.id)),
                and_(MediaFile.show_id == show.id, MediaFile.season_id.is_(None)),
            ),
            MediaFile.has_issues == True,
            MediaFile.user_id == current_user.id,
        )
    ) or 0

    return ShowResponse(
        id=show.id,
        title=show.title,
        media_type=show.media_type,
        base_media_type=show.base_media_type,
        is_anime=show.is_anime,
        anime_source=show.anime_source,
        thumb_url=artwork_url(show),
        season_count=season_count,
        episode_count=episode_count,
        file_count=file_count,
        issues_count=issues_count,
        created_at=show.created_at,
        updated_at=show.updated_at,
    )


# ============== Seasons ==============


@router.get("/shows/{show_id}/seasons/{season_number}", response_model=SeasonDetailResponse)
async def get_season(
    show_id: int,
    season_number: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get season details with episodes."""
    result = await db.execute(
        select(Season)
        .options(selectinload(Season.media_files).selectinload(MediaFile.audio_tracks))
        .where(
            Season.show_id == show_id,
            Season.season_number == season_number,
            Season.show.has(Show.user_id == current_user.id),
        )
    )
    season = result.scalar_one_or_none()

    if not season:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Season not found",
        )

    media_files = [
        _build_media_file_response(mf)
        for mf in sorted(season.media_files, key=lambda m: m.episode_number or 0)
    ]

    return SeasonDetailResponse(
        id=season.id,
        season_number=season.season_number,
        episode_count=len(media_files),
        issues_count=sum(1 for mf in media_files if mf.has_issues),
        media_files=media_files,
    )


# ============== Media Files ==============


@router.get("/files", response_model=MediaFileListResponse)
async def list_media_files(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    has_issues: Optional[bool] = None,
    show_id: Optional[int] = None,
    search: Optional[str] = None,
    issue_category: Optional[IssueCategory] = None,
    media_type: Optional[Literal["tv", "movie", "anime"]] = None,
    file_id: Optional[int] = None,
    anime_filter: Optional[AnimeFilter] = None,
):
    """List media files with pagination and filters."""
    filters = _build_media_file_filters(
        current_user=current_user,
        has_issues=has_issues,
        show_id=show_id,
        search=search,
        issue_category=issue_category,
        media_type=media_type,
        file_id=file_id,
        anime_filter=anime_filter,
    )

    query = select(MediaFile).options(selectinload(MediaFile.audio_tracks)).where(*filters)

    count_query = select(func.count()).select_from(query.subquery())
    total = await db.scalar(count_query) or 0

    query = query.order_by(MediaFile.file_path).offset((page - 1) * page_size).limit(page_size)

    result = await db.execute(query)
    files = result.scalars().all()

    file_responses = [_build_media_file_response(mf) for mf in files]

    return MediaFileListResponse(
        items=file_responses,
        total=total,
        page=page,
        page_size=page_size,
        pages=ceil(total / page_size) if total > 0 else 1,
    )


@router.patch("/files/{file_id}/language-review", response_model=MediaFileResponse)
async def update_language_review(file_id: int, request: LanguageReviewRequest,
    current_user: Annotated[User, Depends(get_current_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    """Save a catalog note only; never change measured language or media bytes."""
    mf = await db.scalar(select(MediaFile).options(selectinload(MediaFile.audio_tracks))
                         .where(MediaFile.id == file_id, MediaFile.user_id == current_user.id))
    if mf is None:
        raise HTTPException(status_code=404, detail="Media file not found")
    mf.language_review_note = request.note.strip() or None
    await db.flush()
    return _build_media_file_response(mf)


@router.get("/files/{file_id}", response_model=MediaFileResponse)
async def get_media_file(
    file_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get media file details with audio tracks."""
    result = await db.execute(
        select(MediaFile)
        .options(selectinload(MediaFile.audio_tracks))
        .where(MediaFile.id == file_id, MediaFile.user_id == current_user.id)
    )
    mf = result.scalar_one_or_none()

    if not mf:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media file not found",
        )

    return _build_media_file_response(mf)


async def update_media_file_default_audio(
    file_id: int,
    request: UpdateDefaultAudioRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Manually set default audio language for a media file."""
    result = await db.execute(
        select(MediaFile)
        .options(selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show))
        .where(MediaFile.id == file_id, MediaFile.user_id == current_user.id)
    )
    mf = result.scalar_one_or_none()

    if not mf:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media file not found")

    await asyncio.to_thread(_require_editable_current_file, mf, "default")
    track_dicts = [_audio_track_to_dict(track) for track in mf.audio_tracks]
    if not track_dicts:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No audio tracks found")

    target = request.track_index
    if request.expected_last_scanned is not None:
        _require_current_selection(mf, request.expected_last_scanned)
    if target is not None:
        _require_current_selection(mf, request.expected_last_scanned)
    else:
        preferences = await _load_user_audio_preferences(db, current_user.id)
        target = select_main_track(track_dicts, request.language, preferences.preferred_codecs)
    if target is None or target not in {track["index"] for track in track_dicts}:
        raise HTTPException(status_code=400, detail="No suitable main audio track matches. Review and select an exact track.")
    await db.commit()
    if not await asyncio.to_thread(set_default_track_by_index, mf.file_path, track_dicts, target):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The default audio change could not be applied or verified. Flags may have changed; rescan the file before editing again.",
        )

    try:
        await _refresh_media_file_analysis(db, mf, current_user)
    except HTTPException as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=f"Default audio was updated, but its metadata could not be refreshed. Rescan before editing again. {exc.detail}",
        ) from exc

    if [track.track_index for track in mf.audio_tracks if track.is_default] != [target]:
        raise HTTPException(status_code=409, detail="Default flags changed, but refreshed analysis did not confirm the selected track. Rescan before editing again.")
    return UpdateDefaultAudioResponse(
        message=f"Default audio updated to track #{target}.",
        media_file=_build_media_file_response(mf),
    )


@router.get("/files/{file_id}/audio-tracks/plan", response_model=AudioTrackRemovalPlan)
async def plan_media_file_audio_tracks(
    file_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    keep_track_indices: Annotated[Optional[list[int]], Query()] = None,
    preview: bool = False,
):
    result = await db.execute(
        select(MediaFile).options(selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show))
        .where(MediaFile.id == file_id, MediaFile.user_id == current_user.id)
    )
    mf = result.scalar_one_or_none()
    if not mf:
        raise HTTPException(status_code=404, detail="Media file not found")
    keep_languages = await _load_user_audio_track_keep_languages(db, current_user.id)
    engine = PreferenceEngine(await _load_user_audio_preferences(db, current_user.id))
    is_anime = bool(mf.show and mf.show.is_anime)
    tracks = [_audio_track_to_dict(track) for track in mf.audio_tracks]
    required = engine.required_languages(is_anime)
    if preview and keep_track_indices is None:
        keep_track_indices = []
    if keep_track_indices is None:
        keep_track_indices = build_keep_audio_track_indices(tracks, list(set(keep_languages) | required))
    elif set(keep_track_indices) - {track["index"] for track in tracks}:
        raise HTTPException(status_code=400, detail="The selection contains unknown audio tracks. Refresh the file.")
    return AudioTrackRemovalPlan(
        file_id=mf.id,
        last_scanned=mf.last_scanned,
        keep_track_indices=sorted(set(keep_track_indices)),
        required_languages=sorted(required),
        warnings=removal_warnings(engine, tracks, keep_track_indices, is_anime),
        policy_revision=policy_revision(engine, keep_languages, is_anime),
    )


async def remove_media_file_audio_tracks(
    file_id: int,
    request: AudioTrackRemovalRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove unwanted audio tracks from an MKV file using mkvmerge.

    Users can either provide exact TrackHound audio track indexes to keep or let
    TrackHound select tracks from language settings. The default language policy
    keeps English plus undefined tracks (`und`) because undefined could be a
    useful track until reviewed manually.
    """
    result = await db.execute(
        select(MediaFile)
        .options(selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show))
        .where(MediaFile.id == file_id, MediaFile.user_id == current_user.id)
    )
    mf = result.scalar_one_or_none()

    if not mf:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media file not found")

    await asyncio.to_thread(_require_editable_current_file, mf, "remove")
    track_dicts = [_audio_track_to_dict(track) for track in mf.audio_tracks]
    if not track_dicts:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No audio tracks found")

    keep_track_indices = request.keep_track_indices
    engine = PreferenceEngine(await _load_user_audio_preferences(db, current_user.id))
    is_anime = bool(mf.show and mf.show.is_anime)
    saved_keep_languages = await _load_user_audio_track_keep_languages(db, current_user.id)
    revision = policy_revision(engine, saved_keep_languages, is_anime)
    if request.expected_policy_revision is not None and request.expected_policy_revision != revision:
        raise HTTPException(status_code=409, detail="Audio preferences changed. Refresh the removal plan and review it again.")
    if keep_track_indices is not None or request.expected_last_scanned is not None:
        _require_current_selection(mf, request.expected_last_scanned)
    if keep_track_indices is None:
        keep_languages = request.keep_languages
        if keep_languages is None:
            keep_languages = list(set(saved_keep_languages) | engine.required_languages(is_anime))
        keep_track_indices = build_keep_audio_track_indices(
            track_dicts,
            keep_languages=keep_languages,
        )

    if set(keep_track_indices) - {track["index"] for track in track_dicts}:
        raise HTTPException(status_code=400, detail="Requested audio track indexes do not exist. Refresh the file.")
    warnings = removal_warnings(engine, track_dicts, keep_track_indices, is_anime)
    if warnings and (not request.acknowledge_policy_warnings or request.expected_policy_revision != revision):
        raise HTTPException(status_code=409, detail={
            "message": "This selection introduces audio policy issues. Review the removal plan and acknowledge its warnings.",
            "warnings": warnings,
        })

    await db.commit()
    try:
        removal_result = await asyncio.to_thread(
            remove_unwanted_audio_tracks,
            mf.file_path,
            track_dicts,
            keep_track_indices=keep_track_indices,
            keep_backup=request.keep_backup,
        )
    except AudioTrackRemovalError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        await _refresh_media_file_analysis(db, mf, current_user)
    except HTTPException as exc:
        if not removal_result.removed_track_indices:
            raise
        backup_note = f" Original backup: {removal_result.backup_path}." if removal_result.backup_path else ""
        raise HTTPException(
            status_code=exc.status_code,
            detail=f"Audio tracks were removed, but metadata could not be refreshed. Rescan before editing again.{backup_note} {exc.detail}",
        ) from exc

    return AudioTrackRemovalResponse(
        message="Audio tracks removed." if removal_result.removed_track_indices else "No audio tracks needed removal.",
        kept_track_indices=removal_result.kept_track_indices,
        removed_track_indices=removal_result.removed_track_indices,
        backup_path=removal_result.backup_path,
        media_file=_build_media_file_response(mf),
    )


async def rescan_media_file(
    file_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Re-analyze a single media file and refresh its stored metadata."""
    result = await db.execute(
        select(MediaFile)
        .options(selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show))
        .where(MediaFile.id == file_id, MediaFile.user_id == current_user.id)
    )
    mf = result.scalar_one_or_none()

    if not mf:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media file not found")

    await _refresh_media_file_analysis(db, mf, current_user)

    return UpdateDefaultAudioResponse(
        message="File rescan complete.",
        media_file=_build_media_file_response(mf),
    )


async def rescan_show_files(
    show_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Re-analyze every media file in a show for the current user."""
    show_result = await db.execute(
        select(Show.id).where(Show.id == show_id, Show.user_id == current_user.id)
    )
    if show_result.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Show not found")

    files_result = await db.execute(
        select(MediaFile)
        .options(selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show))
        .where(MediaFile.show_id == show_id, MediaFile.user_id == current_user.id)
        .order_by(MediaFile.id)
    )
    media_files = files_result.scalars().all()

    for media_file in media_files:
        await _refresh_media_file_analysis(db, media_file, current_user)

    return BulkRescanResponse(
        message="Series rescan complete.",
        files_rescanned=len(media_files),
    )


@router.get("/files-export")
async def export_media_files(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    format: str = Query("csv", pattern="^(csv|json)$"),
    has_issues: Optional[bool] = None,
    show_id: Optional[int] = None,
    search: Optional[str] = None,
    issue_category: Optional[IssueCategory] = None,
    media_type: Optional[Literal["tv", "movie", "anime"]] = None,
    file_id: Optional[int] = None,
    anime_filter: Optional[AnimeFilter] = None,
):
    """Export filtered media files in CSV or JSON format."""
    filters = _build_media_file_filters(
        current_user=current_user,
        has_issues=has_issues,
        show_id=show_id,
        search=search,
        issue_category=issue_category,
        media_type=media_type,
        file_id=file_id,
        anime_filter=anime_filter,
    )

    result = await db.execute(
        select(MediaFile)
        .options(selectinload(MediaFile.audio_tracks))
        .where(*filters)
        .order_by(MediaFile.file_path)
    )
    files = result.scalars().all()

    if format == "json":
        payload = Exporter.export_media_files_json(files)
        media_type = "application/json"
        filename = "trackhound-files-export.json"
    else:
        payload = Exporter.export_media_files_csv(files)
        media_type = "text/csv"
        filename = "trackhound-files-export.csv"

    return Response(
        content=payload,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/files", status_code=status.HTTP_200_OK, dependencies=[Depends(catalog_idle)])
async def reset_media_library(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Reset scanned library data for the current user."""
    media_deleted = (
        await db.execute(delete(MediaFile).where(MediaFile.user_id == current_user.id))
    ).rowcount or 0

    await db.execute(
        delete(Season).where(Season.show_id.in_(select(Show.id).where(Show.user_id == current_user.id)))
    )
    shows_deleted = (
        await db.execute(delete(Show).where(Show.user_id == current_user.id))
    ).rowcount or 0

    scan_locations = (
        await db.execute(select(ScanLocation).where(ScanLocation.user_id == current_user.id))
    ).scalars().all()
    for location in scan_locations:
        location.file_count = 0
        location.last_scanned = None

    return {
        "message": "Scanned library data reset.",
        "deleted_files": media_deleted,
        "deleted_shows": shows_deleted,
    }


async def _queue_file_job(db, current_user, file_id, kind, request=None):
    mf = await db.scalar(select(MediaFile).where(MediaFile.id == file_id, MediaFile.user_id == current_user.id))
    if not mf:
        raise HTTPException(404, "Media file not found")
    payload = {"file_id": file_id}
    if request is not None:
        # Admission checks server capabilities without touching a potentially
        # stalled media mount. The worker performs full filesystem preflight.
        caps = get_media_edit_capabilities()
        reason = caps.default_audio_reason if kind == "default_audio" else caps.track_removal_reason
        if reason:
            raise HTTPException(403, reason)
        if request.expected_last_scanned is not None:
            _require_current_selection(mf, request.expected_last_scanned)
        else:
            request.expected_last_scanned = mf.last_scanned
        payload["request"] = request.model_dump(mode="json")
    return await job_manager.enqueue(db, current_user.id, kind, payload)


@router.post("/files/{file_id}/default-audio", response_model=JobResponse, status_code=202)
async def queue_default_audio(file_id: int, request: UpdateDefaultAudioRequest,
                             current_user: Annotated[User, Depends(get_current_user)],
                             db: Annotated[AsyncSession, Depends(get_db)]):
    return await _queue_file_job(db, current_user, file_id, "default_audio", request)


@router.post("/files/{file_id}/audio-tracks/remove", response_model=JobResponse, status_code=202)
async def queue_audio_removal(file_id: int, request: AudioTrackRemovalRequest,
                             current_user: Annotated[User, Depends(get_current_user)],
                             db: Annotated[AsyncSession, Depends(get_db)]):
    return await _queue_file_job(db, current_user, file_id, "remove_audio", request)


@router.post("/files/{file_id}/rescan", response_model=JobResponse, status_code=202)
async def queue_file_rescan(file_id: int, current_user: Annotated[User, Depends(get_current_user)],
                            db: Annotated[AsyncSession, Depends(get_db)]):
    return await _queue_file_job(db, current_user, file_id, "rescan_file")


@router.post("/shows/{show_id}/rescan", response_model=JobResponse, status_code=202)
async def queue_show_rescan(show_id: int, current_user: Annotated[User, Depends(get_current_user)],
                            db: Annotated[AsyncSession, Depends(get_db)]):
    if not await db.scalar(select(Show.id).where(Show.id == show_id, Show.user_id == current_user.id)):
        raise HTTPException(404, "Show not found")
    return await job_manager.enqueue(db, current_user.id, "rescan_show", {"show_id": show_id})
