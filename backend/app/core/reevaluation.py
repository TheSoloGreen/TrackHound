"""Evaluate saved audio evidence only. Never inspect, probe, or edit media."""

import asyncio
import hashlib
import json
import sqlite3

from sqlalchemy import and_, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import selectinload

from app.core.analyzer import ANALYSIS_VERSION, FAILED_ANALYSIS
from app.core.issue_catalog import apply_evaluation, evaluate_evidence
from app.core.job_context import current_job
from app.core.policy_revision import evaluation_policy, evaluation_revision
from app.core.preference_engine import AudioPreferences, EVALUATION_VERSION
from app.core.profiles import load_policies
from app.core.verification import track_evidence
from app.core.user_settings import load_user_settings
from app.models.database import async_session_maker
from app.models.entities import Job, MediaFile, Show
from app.models.schemas import EvaluationStatus

BATCH_SIZE = 200


def policy_key(preferences, viewing=None):
    if not viewing:
        return evaluation_revision(preferences)
    return hashlib.sha256(json.dumps({"viewing": viewing, "version": EVALUATION_VERSION},
                                     sort_keys=True).encode()).hexdigest()


def reevaluation_payload(settings):
    viewing = settings.viewing_rules.model_dump() if settings.viewing_rules else None
    return {"policy": evaluation_policy(settings.audio_preferences),
            **({"viewing": viewing} if viewing else {}),
            "policy_revision": policy_key(settings.audio_preferences, viewing)}


async def preview_rules(db, user_id, proposed):
    """Only read cached evidence. Count files, not individual reasons."""
    settings = await load_user_settings(db, user_id)
    settings.viewing_rules = proposed
    policies = await load_policies(db, user_id, settings)
    counts = dict(total=0, before=0, after=0, newly_flagged=0, cleared=0, needs_scan=0)
    files = await db.stream_scalars(select(MediaFile).where(MediaFile.user_id == user_id).options(
        selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show)).execution_options(yield_per=BATCH_SIZE))
    async for file in files:
        counts["total"] += 1
        anime = bool(file.show and file.show.is_anime)
        engine = policies.resolve(file.file_path, file.show_id)
        before = file.has_issues or file.analysis_version == FAILED_ANALYSIS
        after = before
        if file.analysis_version == ANALYSIS_VERSION:
            issues, _, _, _ = evaluate_evidence(file, engine, [track_evidence(t) for t in file.audio_tracks], anime)
            after = bool(issues)
        if file.analysis_version != ANALYSIS_VERSION or engine.needs_inventory(file, anime):
            counts["needs_scan"] += 1
        counts["before"] += int(before)
        counts["after"] += int(after)
        counts["newly_flagged"] += int(after and not before)
        counts["cleared"] += int(before and not after)
    return counts


async def evaluation_status(db, user_id, settings=None):
    settings = settings or await load_user_settings(db, user_id)
    revision = reevaluation_payload(settings)["policy_revision"]
    policies = await load_policies(db, user_id, settings)
    if policies.shows or policies.folders or settings.viewing_rules:
        # A narrow cursor avoids loading ORM graphs or generating an unbounded SQL CASE.
        total = available = fresh = 0
        rows = await db.stream(select(MediaFile.file_path, MediaFile.show_id, MediaFile.analysis_version,
            MediaFile.issue_policy_revision, MediaFile.issue_evaluation_version, MediaFile.english_subtitles,
            MediaFile.subtitle_tracks.is_(None).label("unchecked"), Show.is_anime)
            .outerjoin(Show, and_(Show.id == MediaFile.show_id, Show.user_id == user_id))
            .where(MediaFile.user_id == user_id).execution_options(yield_per=500))
        async for row in rows:
            total += 1
            policy = policies.resolve(row.file_path, row.show_id)
            subtitles = policy.checked_subtitles(row.is_anime)
            if row.analysis_version != ANALYSIS_VERSION or (subtitles and (
                    row.unchecked or ("en" in subtitles and row.english_subtitles is None))):
                continue
            available += 1
            if row.issue_policy_revision == policy.revision and row.issue_evaluation_version == EVALUATION_VERSION:
                fresh += 1
    else:
        eligible = MediaFile.analysis_version == ANALYSIS_VERSION
        if settings.audio_preferences.require_english_subtitles_anime:
            unchecked = MediaFile.english_subtitles.is_(None) | MediaFile.subtitle_tracks.is_(None)
            eligible = and_(eligible, ~(unchecked & MediaFile.show.has(Show.is_anime.is_(True))))
        current = and_(eligible, MediaFile.issue_policy_revision == revision,
                       MediaFile.issue_evaluation_version == EVALUATION_VERSION)
        total, available, fresh = (await db.execute(select(
            func.count(MediaFile.id), func.count(MediaFile.id).filter(eligible),
            func.count(MediaFile.id).filter(current)).where(MediaFile.user_id == user_id))).one()
    latest = await db.scalar(select(Job).where(Job.user_id == user_id, Job.kind == "reevaluate").order_by(
        Job.status.in_(("queued", "running")).desc(), Job.id.desc()).limit(1))
    return EvaluationStatus(policy_revision=revision, files_total=total, files_current=fresh,
                            files_pending=available - fresh, files_needing_scan=total - available, latest_job=latest)


async def reevaluate_catalog(user_id, payload, save_progress):
    preferences = AudioPreferences(**payload["policy"])
    revision = policy_key(preferences, payload.get("viewing"))
    if revision != payload["policy_revision"]:
        raise ValueError("Invalid policy revision in reevaluation job")
    async with async_session_maker() as db:
        maximum, total = (await db.execute(select(func.max(MediaFile.id), func.count(MediaFile.id)).where(
            MediaFile.user_id == user_id))).one()
    counts = {"files_total": total, "files_scanned": 0, "reevaluated": 0, "unchanged": 0, "needs_scan": 0,
              "policy_revision": revision}
    await save_progress(counts, force=True)
    cursor = 0
    outcome = "completed"
    while cursor < (maximum or 0):
        if current_job.get().cancelled.is_set():
            outcome = "cancelled"
            break
        for attempt in range(4):
            try:
                async with async_session_maker() as db:
                    settings = await load_user_settings(db, user_id)
                    if reevaluation_payload(settings)["policy_revision"] != revision:
                        outcome = "superseded"
                        break
                    policies = await load_policies(db, user_id, settings)
                    files = (await db.scalars(select(MediaFile).where(MediaFile.user_id == user_id,
                        MediaFile.id > cursor, MediaFile.id <= maximum).order_by(MediaFile.id).limit(BATCH_SIZE).options(
                            selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show)))).all()
                    if not files:
                        cursor = maximum
                        break
                    batch = {"reevaluated": 0, "unchanged": 0, "needs_scan": 0}
                    for media_file in files:
                        if media_file.analysis_version != ANALYSIS_VERSION:
                            # Preserve old findings when the cache is absent/untrusted.
                            batch["needs_scan"] += 1
                            continue
                        anime = bool(media_file.show and media_file.show.is_anime)
                        engine = policies.resolve(media_file.file_path, media_file.show_id)
                        current = (media_file.issue_policy_revision == engine.revision
                                   and media_file.issue_evaluation_version == EVALUATION_VERSION)
                        if not current:
                            apply_evaluation(media_file, engine, [track_evidence(t) for t in media_file.audio_tracks], anime)
                        if engine.needs_inventory(media_file, anime):
                            batch["needs_scan"] += 1
                        else:
                            batch["unchanged" if current else "reevaluated"] += 1
                    if current_job.get().cancelled.is_set():
                        outcome = "cancelled"
                        break  # The context rolls back this batch; prior commits remain.
                    await db.commit()
                    cursor = files[-1].id
                    counts = {**counts, "files_scanned": counts["files_scanned"] + len(files),
                              **{key: counts[key] + value for key, value in batch.items()}}
                await save_progress(counts, force=True)
                break
            except OperationalError as exc:
                code = getattr(getattr(exc, "orig", None), "sqlite_errorcode", 0) or 0
                if code & 0xff not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or attempt == 3:
                    raise
                await asyncio.sleep(0.1 * 2 ** attempt)
        if outcome != "completed":
            break
    message = ("Audio rules changed again; this job was superseded by the newer policy." if outcome == "superseded"
               else f"Cached audio reevaluation {outcome}. No media files were read or edited.")
    if counts["needs_scan"]:
        message += f" {counts['needs_scan']} files need a physical scan because cached analysis is unavailable."
    if "viewing" in payload:
        counts["rule"] = payload["viewing"]["account"]["name"]
    return {**counts, "message": message}, outcome
