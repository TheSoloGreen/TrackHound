"""Media API endpoints for querying shows, seasons, and files."""

import asyncio
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import Path
from math import ceil
from typing import Annotated, Optional, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select, func, and_, or_, delete, case, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.auth import get_current_user
from app.api.jobs import catalog_idle
from app.api.languages import router as language_router
from app.api.coverage import router as coverage_router
from app.core.jobs import job_manager
from app.models.database import get_db
from app.models.entities import User, Show, Season, MediaFile, AudioTrack, ScanLocation, UserPreference, MediaCoverage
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
from app.services.exporter import stream_files
from fastapi.responses import StreamingResponse
from app.core.issue_filters import SCAN_FAILED, NEEDS_REVIEW, SCAN_MESSAGE, failed_issue, issue_predicate
from app.core.review import ANIME_FILTERS, FilePage, FileExport, FileCriteria, SavedView
from app.core.artwork import artwork_reference, artwork_url
from app.core.encryption import decrypt_value
from app.core.plex_connector import artwork_connector, PlexArtworkError
from app.models.schemas import LanguageReviewRequest

router = APIRouter()
from app.api.batches import router as batch_router
from app.api.storage import router as storage_router
from app.core.storage import estimate
router.include_router(storage_router)
router.include_router(batch_router)
router.include_router(language_router)
router.include_router(coverage_router)

from app.core.analyzer import FAILED_ANALYSIS, ANALYSIS_VERSION, AudioAnalyzer, AudioAnalysisError, require_successful_analysis
from app.core.media_access import get_media_edit_capabilities
from app.core.classification import classify_show
from app.core.anime import record_subtitles, sidecar_tracks
from app.core.audio_roles import audio_role, select_main_track
from app.core.issue_catalog import apply_evaluation, legacy_issues
from app.core.audio_policy import policy_revision, removal_warnings, suggested_indices
from app.core.profiles import load_policies
from app.core.verification import file_identity, public_reviews, reconcile_tracks, track_evidence as _audio_track_to_dict
from app.core.audio_fixer import (
    AudioTrackRemovalError,
    verify_inventory,
    build_keep_audio_track_indices,
    remove_unwanted_audio_tracks,
    set_default_track_by_index,
)


def _owned_view(user_id):
    return select(UserPreference).where(UserPreference.user_id == user_id,
                                        UserPreference.key.startswith("review-view/"))


@router.get("/views")
async def review_views(current_user: Annotated[User, Depends(get_current_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    rows = await db.scalars(_owned_view(current_user.id).order_by(UserPreference.id))
    return [dict(id=row.id, **SavedView.model_validate_json(row.value).model_dump(exclude_none=True)) for row in rows]


@router.post("/views", status_code=201)
async def create_view(view: SavedView, current_user: Annotated[User, Depends(get_current_user)],
                      db: Annotated[AsyncSession, Depends(get_db)]):
    uid = current_user.id
    if view.filters.location_id and not await db.scalar(select(ScanLocation.id).where(
            ScanLocation.user_id == uid, ScanLocation.id == view.filters.location_id)):
        raise HTTPException(404, "Folder not found.")
    row = UserPreference(user_id=uid, key="review-view/" + uuid4().hex, value=view.model_dump_json())
    db.add(row)
    await db.commit()
    return dict(id=row.id, **view.model_dump(exclude_none=True))


@router.delete("/views/{view_id}")
async def delete_view(view_id: int, current_user: Annotated[User, Depends(get_current_user)],
                      db: Annotated[AsyncSession, Depends(get_db)]):
    row = await db.scalar(_owned_view(current_user.id).where(UserPreference.id == view_id))
    if not row:
        raise HTTPException(404, "View not found.")
    await db.delete(row)
    await db.commit()
    return {"id": view_id}


def _build_audio_track_responses(audio_tracks: list, duration=None, size=0) -> list[AudioTrackResponse]:
    """Build AudioTrackResponse list from ORM objects."""
    return [
        AudioTrackResponse(
            id=at.id,
            track_index=at.track_index,
            language=at.verified_language or at.language,
            measured_language=at.language,
            verified_language=at.verified_language,
            language_raw=at.language_raw,
            codec=at.codec,
            channels=at.channels,
            channel_layout=at.channel_layout,
            bitrate=at.bitrate,
            estimated_bytes=estimate(duration, at.bitrate, size),
            is_default=at.is_default,
            is_forced=at.is_forced,
            title=at.title,
            role=audio_role({"title": at.title, "language_raw": at.language_raw}),
        )
        for at in sorted(audio_tracks, key=lambda a: a.track_index)
    ]


def _build_media_file_response(mf: MediaFile, policies=None) -> MediaFileResponse:
    """Build MediaFileResponse from ORM object."""
    capabilities = get_media_edit_capabilities(mf.file_path)
    failed = mf.analysis_version == FAILED_ANALYSIS
    if failed:
        reason = SCAN_MESSAGE
        capabilities = MediaEditCapabilities(set_default_audio=False, remove_audio_tracks=False,
                                             default_audio_reason=reason, track_removal_reason=reason)
    evaluated = mf.profile_snapshot or mf.legacy_rule
    rule_status = next_rule = None
    if policies:
        from app.core.preference_engine import EVALUATION_VERSION
        engine = policies.resolve(mf.file_path, mf.show_id)
        anime = bool(mf.show and mf.show.is_anime)
        current = mf.issue_policy_revision == engine.revision and mf.issue_evaluation_version == EVALUATION_VERSION
        rule_status = ("needs_scan" if mf.analysis_version != ANALYSIS_VERSION or engine.needs_inventory(mf, anime)
                       else "current" if current else "pending")
        if current and not evaluated:
            evaluated = engine.snapshot(anime)
        if not current:
            next_rule = engine.snapshot(anime)
        # Only link an assignment resolved in this account today. A historical
        # profile might have been removed or reassigned since the last scan.
        if engine.profile_id is not None:
            if current:
                evaluated = dict(evaluated, profile_id=engine.profile_id)
            else:
                next_rule["profile_id"] = engine.profile_id
    return MediaFileResponse(
        id=mf.id,
        file_path=mf.file_path,
        filename=mf.filename,
        episode_number=mf.episode_number,
        episode_end=mf.episode_end,
        episode_source=mf.episode_source,
        episode_review=mf.episode_review,
        episode_title=mf.episode_title,
        file_size=mf.file_size,
        container_format=mf.container_format,
        duration_ms=mf.duration_ms,
        last_scanned=mf.last_scanned,
        has_issues=failed or mf.has_issues,
        issue_details=SCAN_MESSAGE if failed else mf.issue_details,
        language_review_note=mf.language_review_note,
        issues=[failed_issue()] if failed else [{"code": issue.code, "severity": issue.severity, "message": issue.message, "details": issue.details}
                for issue in mf.issue_records] if mf.issue_evaluation_version is not None else
               [issue.to_dict() for issue in legacy_issues(mf.issue_details, mf.has_issues)],
        issue_evaluation_version=mf.issue_evaluation_version,
        analysis_version=mf.analysis_version,
        dub_status=mf.dub_status,
        english_subtitles=mf.english_subtitles,
        subtitle_tracks=mf.subtitle_tracks,
        profile_snapshot=mf.profile_snapshot,
        evaluated_rule=evaluated, next_rule=next_rule, rule_status=rule_status,
        coverage=[] if failed else [r.public() for r in mf.coverage],
        information=[] if failed else mf.information or [],
        plex_match={k: v for k, v in mf.plex_match.items() if k != "revision"} if mf.plex_match else None,
        language_reviews=public_reviews(mf),
        issue_policy_revision=mf.issue_policy_revision,
        audio_tracks=_build_audio_track_responses(mf.audio_tracks, mf.duration_ms, mf.file_size),
        edit_capabilities=capabilities,
    )


async def _refresh_media_file_analysis(db: AsyncSession, mf: MediaFile, current_user: User, *,
                                       release_snapshot=True) -> str | None:
    """Re-analyze one media file and refresh audio track + issue metadata."""
    from app.core.job_context import current_job
    from app.core.edit_recheck import pending_install, recheck_install, record_rescan
    from app.core.recovery import verify_install
    from app.models.engine import reserve_sqlite_writer
    from app.models.entities import EditRecord
    job = current_job.get()
    entry = None
    prior = None
    warning = None
    if job and job.kind in ("remove_audio", "default_audio", "language_tag", "batch"):
        entry = await db.scalar(select(EditRecord).where(
            EditRecord.job_id == job.job_id, EditRecord.user_id == current_user.id,
            EditRecord.path == mf.file_path, EditRecord.stage == "completed"))
    elif job and job.kind == "rescan_file" and job.user_id == current_user.id:
        prior = await pending_install(db, mf, current_user.id)
    analyzer = AudioAnalyzer()
    # Worker sessions use expire_on_commit=False. Release the read snapshot
    # before probing so queue admissions cannot invalidate a SQLite WAL upgrade.
    if release_snapshot:
        await db.commit()
    try:
        before = await asyncio.to_thread(Path(mf.file_path).stat)
        refreshed_audio = require_successful_analysis(
            await asyncio.to_thread(analyzer.analyze, mf.file_path)
        )
        after = await asyncio.to_thread(Path(mf.file_path).stat)
        if entry:
            verified = await asyncio.to_thread(verify_install, entry, file_identity(before), file_identity(after))
            if file_identity(before) != file_identity(after):
                # Discard the unstable probe. A second change always fails closed.
                before = after
                refreshed_audio = require_successful_analysis(await asyncio.to_thread(analyzer.analyze, mf.file_path))
                after = await asyncio.to_thread(Path(mf.file_path).stat)
                if file_identity(before) != file_identity(after):
                    raise AudioAnalysisError("File changed again during analysis. Preserve the backup and rescan.")
                verified = await asyncio.to_thread(verify_install, entry, file_identity(before), file_identity(after))
        if file_identity(before) != file_identity(after):
            raise AudioAnalysisError("File changed during analysis. Please rescan it again.")
    except (AudioAnalysisError, OSError) as exc:
        if release_snapshot:
            mf.analysis_version = FAILED_ANALYSIS
            await db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Analysis could not be refreshed; previous metadata was preserved. {exc}",
        ) from exc
    refreshed_tracks = refreshed_audio.get("audio_tracks", [])
    sidecars = await asyncio.to_thread(sidecar_tracks, mf.file_path)
    if prior:
        try:
            verified = await asyncio.to_thread(recheck_install, prior, file_identity(before), file_identity(after),
                                               refreshed_tracks, job.job_id)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            # Recovery is optional. Persist a successful, stable catalog probe
            # independently, leaving the failed edit and all evidence untouched.
            verified = None
            warning = "Catalog refreshed. The previous edit could not be verified. Keep any backup for manual review."
            try:
                current = await asyncio.to_thread(Path(mf.file_path).stat)
            except OSError as error:
                raise HTTPException(409, "File unavailable during verification. Please rescan.") from error
            if file_identity(current) != file_identity(after):
                raise HTTPException(409, "File changed during verification. Please rescan.") from exc
    if release_snapshot:
        # Only reserve a writer for the short catalog update, never for a
        # native probe, share access or checksum. Commit the evidence with it.
        await reserve_sqlite_writer(db)
    if entry:
        entry.evidence = dict(verified, scanned=True)
    if prior:
        await record_rescan(db, job, prior, verified)
    await db.refresh(mf, attribute_names=["show", "issue_records"])

    await db.execute(delete(AudioTrack).where(AudioTrack.media_file_id == mf.id))
    overrides, effective = reconcile_tracks(mf, after, refreshed_tracks)
    for track_info in refreshed_tracks:
        db.add(
            AudioTrack(
                media_file_id=mf.id,
                track_index=track_info.get("index", 0),
                language=track_info.get("language"),
                verified_language=overrides.get(track_info.get("index")),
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
    record_subtitles(mf, refreshed_audio, sidecars)
    mf.last_scanned = datetime.now(timezone.utc).replace(tzinfo=None)
    mf.file_size = after.st_size
    mf.last_modified = datetime.fromtimestamp(after.st_mtime)

    preference_engine = (await load_policies(db, current_user.id)).resolve(mf.file_path, mf.show_id)
    is_anime = bool(mf.show and mf.show.is_anime)
    apply_evaluation(mf, preference_engine, effective, is_anime)

    await db.flush()
    await db.refresh(mf, attribute_names=["audio_tracks", "show"])
    return warning

# ============== Dashboard Stats ==============


@router.get("/capabilities", response_model=MediaEditCapabilities)
async def media_edit_capabilities(
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Report instance-level editing capabilities; files may have stricter access."""
    return get_media_edit_capabilities()


def _require_editable_current_file(mf: MediaFile, operation: Literal["default", "remove"], writing=()) -> None:
    capabilities = get_media_edit_capabilities(mf.file_path)
    reason = capabilities.default_audio_reason if operation == "default" else capabilities.track_removal_reason
    if reason:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=reason)
    try:
        stat = Path(mf.file_path).stat()
        if stat.st_nlink != 1 or Path(mf.file_path).resolve(strict=True) != Path(mf.file_path):
            raise HTTPException(409, "Linked media needs manual review.")
        if writing is not None and any(r["status"] == "active" and r.get("index") not in writing for r in mf.language_reviews or []):
            raise HTTPException(409, "Write or clear verified language decisions before changing audio.")
        if mf.analysis_version == FAILED_ANALYSIS or mf.source_identity != file_identity(stat):
            raise HTTPException(status_code=409, detail="The file has changed since its last scan. Rescan before editing.")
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
    """One title summary and one grouped file pass, including unclassified files."""
    uid = current_user.id
    summary = select(
        func.count(Show.id).label("total_titles"),
        *(func.count().filter(Show.media_type == kind).label(f"{kind}_count")
          for kind in ("movie", "anime", "tv")),
        select(func.max(ScanLocation.last_scanned)).where(ScanLocation.user_id == uid)
        .scalar_subquery().label("last_scan"),
    ).where(Show.user_id == uid).subquery()
    languages = select(MediaCoverage.kind, MediaCoverage.language, MediaCoverage.status,
        func.count().label("count")).join(MediaFile, MediaFile.id == MediaCoverage.media_file_id
        ).where(MediaFile.user_id == uid, ~SCAN_FAILED).group_by(
        MediaCoverage.kind, MediaCoverage.language, MediaCoverage.status).subquery()
    # Join the two small summaries after aggregation. Files with many tracked
    # languages must not multiply title or issue totals.
    grouped = (await db.execute(select(summary, languages).select_from(summary.outerjoin(languages, true()))
        .order_by(languages.c.kind, languages.c.language, languages.c.status))).mappings().all()
    titles = {key: grouped[0][key] for key in summary.c.keys()}
    coverage = [{key: row[key] for key in languages.c.keys()} for row in grouped if row.kind]

    categories = ("missing_english", "missing_japanese", "missing_dual_audio", "preferred_not_default")
    reviews = ("missing_required_audio", "dialogue_subtitles", "unknown_language", "scan_failed", "quality", "supplemental")
    rows = (await db.execute(select(
        Show.media_type, Show.is_anime,
        func.count().label("files"),
        func.count().filter(NEEDS_REVIEW).label("flagged"),
        func.max(MediaFile.last_scanned).label("scanned"),
        *(func.count().filter(issue_predicate(key)).label(key) for key in categories + reviews),
        *(func.count().filter(test).label(key) for key, test in ANIME_FILTERS.items()),
    ).select_from(MediaFile)
        .outerjoin(Show, and_(Show.id == MediaFile.show_id, Show.user_id == uid))
        .where(MediaFile.user_id == uid)
        .group_by(Show.media_type, Show.is_anime))).mappings().all()

    counts = {}
    for key in categories:
        counts[f"{key}_count"] = sum(row[key] for row in rows)
        for kind, suffix in (("movie", "movies"), ("tv", "tv"), ("anime", "anime")):
            counts[f"{key}_{suffix}_count"] = sum(row[key] for row in rows if row.media_type == kind)
    return DashboardStats(
        coverage=coverage,
        review_counts={key: sum(row[key] for row in rows) for key in reviews + ("preferred_not_default",)},
        **{**titles, "last_scan": titles["last_scan"] or max((r.scanned for r in rows), default=None)},
        total_files=sum(r.files for r in rows),
        total_files_with_issues=sum(r.flagged for r in rows),
        anime_counts={key: sum(r[key] for r in rows if r.is_anime) for key in ANIME_FILTERS},
        **counts,
    )


# ============== Shows / Library ==============


async def _season_totals(db, user_id, show_ids, season_id=None):
    """Count distinct episode numbers per season, even across overlapping editions.

    The running end of earlier ranges lets each file contribute only the new
    part of its interval. Keep the window limited to the displayed titles.
    """
    if not show_ids:
        return {}
    first = MediaFile.episode_number
    last = case((MediaFile.episode_end > first, MediaFile.episode_end), else_=first)
    previous = func.max(last).over(partition_by=Season.id, order_by=(first, MediaFile.id), rows=(None, -1))
    query = (select(Season.show_id, Season.id.label("season_id"), first.label("start_number"),
                    last.label("end_number"), previous.label("covered"), NEEDS_REVIEW.label("has_issues"))
             .join(MediaFile, MediaFile.season_id == Season.id)
             .where(Season.show_id.in_(show_ids), MediaFile.user_id == user_id))
    if season_id is not None:
        query = query.where(Season.id == season_id)
    spans = query.subquery().c
    added = case(
        (spans.start_number.is_(None), 0),
        (spans.covered >= spans.end_number, 0),
        (spans.covered >= spans.start_number, spans.end_number - spans.covered),
        else_=spans.end_number - spans.start_number + 1,
    )
    rows = await db.execute(select(spans.show_id, spans.season_id, func.sum(added).label("episodes"),
                                   func.count().label("files"), func.count().filter(spans.has_issues).label("issues"))
                            .group_by(spans.show_id, spans.season_id))
    result = {}
    for row in rows:
        result.setdefault(row.show_id, {})[row.season_id] = row
    return result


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
    season_issues_sq = (
        select(Season.show_id, func.count(MediaFile.id).label("season_issues"))
        .join(MediaFile, MediaFile.season_id == Season.id)
        .join(Show, Show.id == Season.show_id)
        .where(NEEDS_REVIEW, Show.user_id == current_user.id, MediaFile.user_id == current_user.id)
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
            NEEDS_REVIEW,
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
            func.coalesce(season_issues_sq.c.season_issues, 0).label("season_issues"),
            func.coalesce(direct_file_count_sq.c.direct_file_count, 0).label("direct_file_count"),
            func.coalesce(direct_issues_sq.c.direct_issues, 0).label("direct_issues"),
        )
        .outerjoin(season_count_sq, season_count_sq.c.show_id == Show.id)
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
    query = query.order_by(Show.title, Show.id).offset((page - 1) * page_size).limit(page_size)

    result = await db.execute(query)
    rows = result.all()

    show_responses = []
    totals = await _season_totals(db, current_user.id, [row[0].id for row in rows if row[1]])
    for show, season_count, s_issues, direct_files, d_issues in rows:
        seasons = totals.get(show.id, {}).values()
        episode_count = sum(s.episodes for s in seasons)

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
                file_count=direct_files + sum(s.files for s in seasons),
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
        from app.core.plex_settings import saved_choice
        choice = await saved_choice(db, current_user.id)
        if choice and choice.server_id != show.plex_server_id:
            raise PlexArtworkError("Refresh metadata before loading artwork for this server.")
        token = decrypt_value(current_user.plex_token)
        content, content_type = await asyncio.to_thread(artwork_connector(token, show.plex_server_id).fetch_artwork, reference)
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

    season_counts = (await _season_totals(db, current_user.id, [show.id])).get(show.id, {})
    for season in sorted(show.seasons, key=lambda s: s.season_number):
        counts = season_counts.get(season.id)
        season_responses.append(SeasonResponse(
            id=season.id,
            season_number=season.season_number,
            episode_count=counts.episodes if counts else 0,
            issues_count=counts.issues if counts else 0,
        ))
        if counts:
            total_episode_count += counts.episodes
            total_season_issues += counts.issues

    # Build direct file responses (movies — files linked via show_id, no season)
    direct_files = [mf for mf in show.media_files if mf.season_id is None]
    media_file_responses = [_build_media_file_response(mf) for mf in direct_files]
    direct_issues = sum(1 for mf in direct_files if mf.has_issues or mf.analysis_version == FAILED_ANALYSIS)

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
        file_count=len(media_file_responses) + sum(s.files for s in season_counts.values()),
        issues_count=total_season_issues + direct_issues,
        created_at=show.created_at,
        updated_at=show.updated_at,
        seasons=season_responses,
        media_files=media_file_responses,
    )


@router.patch("/shows/{show_id}", response_model=ShowResponse, dependencies=[Depends(catalog_idle, scope="function")])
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
        policies = await load_policies(db, current_user.id)
        files = (await db.scalars(select(MediaFile).options(selectinload(MediaFile.audio_tracks)).where(
            MediaFile.show_id == show.id, MediaFile.user_id == current_user.id))).all()
        for media_file in files:
            engine = policies.resolve(media_file.file_path, media_file.show_id, show.media_type)
            apply_evaluation(media_file, engine, [_audio_track_to_dict(track) for track in media_file.audio_tracks], show.is_anime)
    await db.flush()

    # Counts
    season_count = await db.scalar(
        select(func.count(Season.id)).where(Season.show_id == show.id)
    ) or 0
    seasons = (await _season_totals(db, current_user.id, [show.id])).get(show.id, {}).values()
    episode_count = sum(s.episodes for s in seasons)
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
            NEEDS_REVIEW,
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
        file_count=file_count + sum(s.files for s in seasons),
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
        if mf.user_id == current_user.id
    ]
    counts = (await _season_totals(db, current_user.id, [show_id], season.id)).get(show_id, {}).get(season.id)
    return SeasonDetailResponse(
        id=season.id,
        season_number=season.season_number,
        episode_count=counts.episodes if counts else 0,
        issues_count=sum(1 for mf in media_files if mf.has_issues or mf.analysis_version == FAILED_ANALYSIS),
        media_files=media_files,
    )


# ============== Media Files ==============


@router.get("/files", response_model=MediaFileListResponse)
async def files_page(current_user: Annotated[User, Depends(get_current_user)],
                     db: Annotated[AsyncSession, Depends(get_db)], params: Annotated[FilePage, Query()]):
    return await list_media_files(current_user, db, **params.model_dump())


async def list_media_files(current_user, db, page=1, page_size=50, **options):
    criteria = FileCriteria(**options)
    filters = criteria.predicates(current_user.id)
    query = select(MediaFile).options(selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show)).where(*filters)

    count_query = select(func.count()).select_from(query.subquery())
    total = await db.scalar(count_query) or 0

    query = query.order_by(*criteria.order()).offset((page - 1) * page_size).limit(page_size)

    result = await db.execute(query)
    files = result.scalars().all()

    policies = await load_policies(db, current_user.id)
    file_responses = [_build_media_file_response(mf, policies) for mf in files]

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
    await db.commit()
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
        .options(selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show))
        .where(MediaFile.id == file_id, MediaFile.user_id == current_user.id)
    )
    mf = result.scalar_one_or_none()

    if not mf:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media file not found",
        )

    return _build_media_file_response(mf, await load_policies(db, current_user.id))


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
        preferences = (await load_policies(db, current_user.id)).resolve(mf.file_path, mf.show_id).preferences
        target = select_main_track(track_dicts, request.language, preferences.preferred_codecs)
    if target is None or target not in {track["index"] for track in track_dicts}:
        raise HTTPException(status_code=400, detail="No suitable main audio track matches. Review and select an exact track.")
    await db.commit()
    try:
        updated = await asyncio.to_thread(set_default_track_by_index, mf.file_path, track_dicts, target,
                                          expected_identity=mf.source_identity, raise_on_error=True)
    except AudioTrackRemovalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Default audio could not be verified. Check for a .bak, free space and supplementary audio flags. Rescan before retrying.",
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
        backup_path=mf.file_path + ".bak",
        media_file=_build_media_file_response(mf),
    )


@router.get("/files/{file_id}/audio-tracks/plan", response_model=AudioTrackRemovalPlan)
async def plan_media_file_audio_tracks(
    file_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    keep_track_indices: Annotated[Optional[list[int]], Query()] = None,
    preview: bool = False,
    default_track_index: int | None = None,
):
    result = await db.execute(
        select(MediaFile).options(selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show))
        .where(MediaFile.id == file_id, MediaFile.user_id == current_user.id)
    )
    mf = result.scalar_one_or_none()
    if not mf:
        raise HTTPException(status_code=404, detail="Media file not found")
    engine = (await load_policies(db, current_user.id)).resolve(mf.file_path, mf.show_id)
    is_anime = bool(mf.show and mf.show.is_anime)
    tracks = [_audio_track_to_dict(track) for track in mf.audio_tracks]
    required = engine.required_languages(is_anime)
    initial = not preview and keep_track_indices is None
    if preview and keep_track_indices is None:
        keep_track_indices = []
    if keep_track_indices is None:
        keep_track_indices = suggested_indices(engine, tracks, is_anime)
    elif set(keep_track_indices) - {track["index"] for track in tracks}:
        raise HTTPException(status_code=400, detail="The selection contains unknown audio tracks. Refresh the file.")
    if tracks and get_media_edit_capabilities(mf.file_path).remove_audio_tracks:
        await asyncio.to_thread(_require_editable_current_file, mf, "remove", None)  # Read-only plan
        try:
            # A suggested removal is not the initial user selection. Verify the
            # original inventory first and check a proposed subset only on request.
            selected = [t["index"] for t in tracks] if initial or not keep_track_indices else keep_track_indices
            await asyncio.to_thread(verify_inventory, mf.file_path, tracks, selected)
        except AudioTrackRemovalError as exc:
            raise HTTPException(409, str(exc)) from exc
    return AudioTrackRemovalPlan(
        file_id=mf.id,
        last_scanned=mf.last_scanned,
        keep_track_indices=sorted(set(keep_track_indices)),
        required_languages=sorted(required),
        warnings=removal_warnings(engine, tracks, keep_track_indices, is_anime, default_track_index),
        policy_revision=policy_revision(engine, engine.keep_languages, is_anime, tracks),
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

    await asyncio.to_thread(_require_editable_current_file, mf, "remove", request.write_languages)
    if not request.keep_backup:
        raise HTTPException(409, "Track removal requires an original backup.")
    track_dicts = [_audio_track_to_dict(track) for track in mf.audio_tracks]
    if not track_dicts:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No audio tracks found")

    keep_track_indices = request.keep_track_indices
    engine = (await load_policies(db, current_user.id)).resolve(mf.file_path, mf.show_id)
    is_anime = bool(mf.show and mf.show.is_anime)
    saved_keep_languages = engine.keep_languages
    revision = policy_revision(engine, saved_keep_languages, is_anime, track_dicts)
    if (keep_track_indices is not None and not request.expected_policy_revision
            and any(t["verified_language"] for t in track_dicts)):
        raise HTTPException(409, "Review the current verified languages before selecting tracks.")
    if request.expected_policy_revision is not None and request.expected_policy_revision != revision:
        raise HTTPException(status_code=409, detail="Audio preferences changed or track languages were reviewed. Refresh the removal plan and review it again.")
    if keep_track_indices is not None or request.expected_last_scanned is not None:
        _require_current_selection(mf, request.expected_last_scanned)
    if keep_track_indices is None:
        keep_track_indices = (suggested_indices(engine, track_dicts, is_anime) if request.keep_languages is None
                              else build_keep_audio_track_indices(track_dicts, request.keep_languages))

    if set(keep_track_indices) - {track["index"] for track in track_dicts}:
        raise HTTPException(status_code=400, detail="Requested audio track indexes do not exist. Refresh the file.")
    target = request.default_track_index
    tags = set(request.write_languages)
    combined = target is not None or bool(tags)
    if combined and (request.keep_track_indices is None or request.expected_policy_revision != revision):
        raise HTTPException(409, "Review the exact tracks and audio policy before applying edits.")
    if (target is not None and target not in keep_track_indices) or tags - set(keep_track_indices):
        raise HTTPException(400, "Only kept tracks may be edited.")
    languages = {t["index"]: t["verified_language"] for t in track_dicts if t["index"] in tags}
    if not all(languages.values()) or languages != request.write_languages:
        raise HTTPException(409, "Verify each spoken language before writing its tag.")
    if tags:
        await asyncio.to_thread(_require_editable_current_file, mf, "default", request.write_languages)
    warnings = removal_warnings(engine, track_dicts, keep_track_indices, is_anime, target)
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
            keep_backup=request.keep_backup, expected_identity=mf.source_identity,
            **({"default_index": target, "languages": languages} if combined else {}),
        )
    except AudioTrackRemovalError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        await _refresh_media_file_analysis(db, mf, current_user)
    except HTTPException as exc:
        if combined:
            raise HTTPException(409, f"Audio changes installed. Keep the backup and rescan. {exc.detail}") from exc
        if not removal_result.removed_track_indices:
            raise
        backup_note = f" Original backup: {removal_result.backup_path}." if removal_result.backup_path else ""
        raise HTTPException(
            status_code=exc.status_code,
            detail=f"Audio tracks were removed, but metadata could not be refreshed. Rescan before editing again.{backup_note} {exc.detail}",
        ) from exc

    if combined:
        kept = removal_result.kept_track_indices
        actual = {t.track_index: t for t in mf.audio_tracks}
        if (set(actual) != set(range(len(kept)))
                or (target is not None and [i for i, t in actual.items() if t.is_default] != [kept.index(target)])
                or any(actual[kept.index(index)].language != lang for index, lang in languages.items())):
            raise HTTPException(409, "Scan did not confirm the installed edits. Preserve the backup and rescan.")
    return AudioTrackRemovalResponse(
        message="Audio changes applied and verified." if combined else "Audio tracks removed." if removal_result.removed_track_indices else "No audio tracks needed removal.",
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

    warning = await _refresh_media_file_analysis(db, mf, current_user)

    return UpdateDefaultAudioResponse(
        message=warning or "File rescan complete.",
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
async def export_page(current_user: Annotated[User, Depends(get_current_user)],
                      db: Annotated[AsyncSession, Depends(get_db)], params: Annotated[FileExport, Query()]):
    return await export_media_files(current_user, db, **params.model_dump())


async def export_media_files(current_user, db, format="csv", **options):
    criteria = FileCriteria(**options)
    filters = criteria.predicates(current_user.id)
    query = select(MediaFile).options(
        selectinload(MediaFile.audio_tracks),
        selectinload(MediaFile.show.and_(Show.user_id == current_user.id)),
        selectinload(MediaFile.season.and_(Season.show.has(Show.user_id == current_user.id))),
    ).where(*filters).order_by(*criteria.order())
    return StreamingResponse(
        stream_files(db, query, format),
        media_type="application/json" if format == "json" else "text/csv",
        headers={"Content-Disposition": f'attachment; filename="trackhound-files-export.{format}"',
                 "Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.delete("/files", status_code=status.HTTP_200_OK, dependencies=[Depends(catalog_idle, scope="function")])
async def reset_media_library(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Reset scanned library data for the current user."""
    from app.core.replacements import pause_all
    await pause_all(db, current_user.id)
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
    return await job_manager.enqueue(db, current_user.id, kind, payload,
                                     selection=(mf.file_path, mf.last_scanned))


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
