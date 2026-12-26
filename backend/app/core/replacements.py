"""Opt-in replacement jobs. Managers own acquisition and import. TrackHound only reads media."""
import asyncio
from datetime import timedelta
import hashlib
import os
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.core import schedules
from app.core.analyzer import ANALYSIS_VERSION, normalize_language
from app.core.audio_roles import audio_role
from app.core.encryption import decrypt_value
from app.core.issue_filters import issue_predicate
from app.core.job_context import current_job
from app.core.managers import Manager, binding, connection_url, requests_allowed
from app.core.profiles import load_policies
from app.core.recovery import identity
from app.core.replacement_provider import Skip, find_release, inspect_target, queued, target_title
from app.models.entities import (EditRecord, InstanceSettings, Job, ManagedTitle, ManagerConnection, MediaFile,
                                 ReplacementAttempt, ReplacementPlan, ScanLocation, Show, User)

INTERVAL = timedelta(hours=1)
COOLDOWN = timedelta(days=7)
MAX_SEARCHES = 3
WAITING = ("submitted", "uncertain", "queued")


def preview_key(conn, folder, dubs):
    # Bind confirmation to the displayed connection and options, including reconnects with reused IDs.
    data = (conn.id, conn.user_id, conn.credential, conn.endpoint_digest, conn.root, folder, dubs)
    return hashlib.sha256(repr(data).encode()).hexdigest()


async def pause_all(db, uid=None):
    stmt = delete(ReplacementPlan)
    if uid is not None:
        stmt = stmt.where(ReplacementPlan.connection_id.in_(select(ManagerConnection.id).where(
            ManagerConnection.user_id == uid)))
    await db.execute(stmt)


async def owner(db, uid):
    settings = await db.get(InstanceSettings, 1)
    return bool(settings and settings.owner_user_id == uid)


async def context(db, uid, conn_id):
    if not await owner(db, uid):
        raise HTTPException(403, "Replacement requests require owner access and server opt-in.")
    row = (await db.execute(select(ManagerConnection, ScanLocation.path)
        .join(ScanLocation, ScanLocation.id == ManagerConnection.location_id)
        .where(ManagerConnection.user_id == uid, ManagerConnection.id == conn_id,
               ScanLocation.user_id == uid, ScanLocation.enabled.is_(True)))).first()
    if row and not requests_allowed(row[0]):
        raise HTTPException(403, "Automatic requests are disabled for this server.")
    if not row or not connection_url(row[0]) or binding(connection_url(row[0])) != row[0].endpoint_digest:
        raise HTTPException(409, "Manager connection or folder changed. Reconnect before enabling requests.")
    return row


async def authorized(db, uid, payload):
    plan = await db.get(ReplacementPlan, payload["connection_id"])
    if not plan or plan.generation != payload["generation"] or not await schedules.eligible(db, uid):
        raise Skip("Automatic requests disabled or settings changed.")
    conn, folder = await context(db, uid, plan.connection_id)
    if folder != plan.folder:
        raise Skip("Mapped folder changed. Review the connection again.")
    return plan, conn


def candidate_query(conn, folder, include_dubs):
    prefix = os.path.join(folder, "")
    missing = issue_predicate("missing_required_audio")
    if include_dubs:
        missing = or_(missing, Show.is_anime.is_(True) & (MediaFile.dub_status == "missing"))
    movie = Show.base_media_type == "movie"
    return (select(MediaFile).join(Show, Show.id == MediaFile.show_id)
        .where(MediaFile.user_id == conn.user_id, Show.user_id == conn.user_id,
               movie if conn.service == "radarr" else ~movie,
               func.substr(MediaFile.file_path, 1, len(prefix)) == prefix, missing)
        .options(selectinload(MediaFile.audio_tracks), selectinload(MediaFile.show)).order_by(MediaFile.id))


def dialogue(file):
    languages = set()
    for t in file.audio_tracks:
        role = audio_role({"title": t.title, "language_raw": t.language_raw, "verified_language": t.verified_language})
        if role == "music" and t.verified_language:
            raise Skip("Review the conflicting music title and verified language first.")
        if role == "main":
            languages.add(normalize_language(t.verified_language or t.language_raw))
    return languages


def proposal(file, policies, dubs):
    policy = policies.for_file(file)
    anime = file.show.is_anime
    if (not file.source_identity or file.analysis_version != ANALYSIS_VERSION
            or policy.needs_inventory(file, anime)):
        raise Skip("Rescan to collect current track and file evidence.")
    languages = dialogue(file)
    if not languages or None in languages:
        raise Skip("Review missing or uncertain dialogue tags first.")
    required = policy.required_languages(anime)
    # A tracked dub is information only, even on an older plan with the dub switch on.
    if policy.any_audio and required.intersection(languages):
        raise Skip("Existing dialogue already meets one of the accepted languages.")
    if dubs and anime and not policy.profile and "en" not in languages:
        required = required | {"en"}
        if "ja" in languages:
            required.add("ja")
    missing = required - languages
    if not missing:
        raise Skip("Existing dialogue already meets the audio requirements.")
    return dict(path=file.file_path, identity=file.source_identity, policy=policy.revision, show=file.show_id,
                required=sorted(required), missing=sorted(missing), subtitles=policy.required_subtitles(anime),
                **({"any_audio": True} if policy.any_audio else {}))


def safe_identity(path, folder):
    try:
        root = Path(folder).resolve(strict=True)
        if (not path.is_relative_to(folder) or not path.resolve(strict=True).is_relative_to(root)
                or path.name.casefold().startswith(".trackhound-") or ".before-restore-" in path.name.casefold()
                or path.suffix.lower() == ".bak" or Path(str(path) + ".bak").exists()):
            raise Skip("File is outside the library or has recovery material.")
        return identity(path)
    except (ValueError, OSError, RuntimeError):
        raise Skip("File unavailable. Check the mount and rescan.") from None


async def check_source(db, uid, plan, file, source):
    if not file or file.user_id != uid or not file.show or file.show.user_id != uid:
        raise Skip("The local file is no longer available.")
    if (proposal(file, await load_policies(db, uid), plan.include_dubs) != source
            or await asyncio.to_thread(safe_identity, Path(file.file_path), plan.folder) != source["identity"]):
        raise Skip("File or policy changed. Rescan before requesting a replacement.")
    await check_recovery(db, uid, file.file_path)


async def check_recovery(db, uid, path):
    if await db.scalar(select(EditRecord.id).where(EditRecord.user_id == uid, EditRecord.path == path,
            EditRecord.stage.in_(("writing", "replacing", "restoring", "interrupted", "failed", "review"))).limit(1)):
        raise Skip("Review prior media edit recovery first.")


def cooling(attempt, source, now):
    if not attempt:
        return False
    if attempt.status in WAITING or (
            attempt.status in ("review", "unconfirmed") and attempt.source["identity"] == source["identity"]):
        return True
    if attempt.source != source:
        return attempt.due > now
    return attempt.status in ("verified", "review") or attempt.searches >= MAX_SEARCHES or attempt.due > now


async def preview(db, conn, folder, dubs, now, offset):
    policies = await load_policies(db, conn.user_id)
    rows = (await db.scalars(candidate_query(conn, folder, dubs).offset(offset).limit(51))).all()
    previous = {a.file_id: a for a in await db.scalars(select(ReplacementAttempt).where(
        ReplacementAttempt.connection_id == conn.id, ReplacementAttempt.file_id.in_([f.id for f in rows])))}
    items = []
    for file in rows[:50]:
        try:
            source = proposal(file, policies, dubs)
            await check_recovery(db, conn.user_id, file.file_path)
            if cooling(previous.get(file.id), source, now):
                raise Skip("Pending, cooling down or retry limit reached. See Jobs.")
            reason = "Missing main audio (" + ", ".join(source["missing"]).upper() + ")"
            eligible = True
        except Skip as exc:
            reason, eligible = str(exc), False
        items.append(dict(id=file.id, filename=file.filename, reason=reason, eligible=eligible))
    return dict(items=items, more=len(rows) > 50, confirmation=preview_key(conn, folder, dubs))


async def run_due(manager, now):
    from app.core import jobs
    async with manager.coordination, jobs.async_session_maker() as db:
        due = (await db.execute(select(ReplacementPlan, ManagerConnection.user_id)
            .join(ManagerConnection).where(ReplacementPlan.next_run <= now,
                or_(ManagerConnection.allow_requests.is_(True),
                    ManagerConnection.server_url.is_(None) & get_settings().replacement_requests_enabled))
            .order_by(ReplacementPlan.next_run).limit(1))).first()
        if not due:
            return
        plan, uid = due
        if not await owner(db, uid) or not await schedules.eligible(db, uid):
            await db.delete(plan)
            await db.commit()
            return
        if await db.scalar(select(Job.id).where(Job.active_key == f"replacement:{uid}")):
            return
        plan.next_run = now + INTERVAL
        await manager.enqueue_locked(db, uid, "replacement", dict(connection_id=plan.connection_id,
            generation=plan.generation, scheduled=True))


async def reserve(db, plan, conn, now):
    waiting = await db.scalar(select(ReplacementAttempt).where(ReplacementAttempt.connection_id == conn.id,
        ReplacementAttempt.status.in_(WAITING), ReplacementAttempt.due <= now)
        .order_by(ReplacementAttempt.due).limit(1))
    if waiting:
        waiting.due = now + INTERVAL
        await db.commit()
        return waiting, True
    policies = await load_policies(db, conn.user_id)
    rows = (await db.scalars(candidate_query(conn, plan.folder, plan.include_dubs)
        .where(MediaFile.id > plan.after_id).limit(100))).all()
    previous = {a.file_id: a for a in await db.scalars(select(ReplacementAttempt).where(
        ReplacementAttempt.connection_id == conn.id, ReplacementAttempt.file_id.in_([f.id for f in rows])))}
    reason = "No eligible files in this pass."
    for file in rows:
        plan.after_id = file.id
        try:
            source = proposal(file, policies, plan.include_dubs)
            attempt = previous.get(file.id)
            if cooling(attempt, source, now):
                reason = "Requests pending, cooling down or at retry limit."
                continue
            await check_source(db, conn.user_id, plan, file, source)
        except Skip as exc:
            reason = str(exc)
            continue
        if not attempt:
            attempt = ReplacementAttempt(connection_id=conn.id, file_id=file.id)
            db.add(attempt)
        attempt.searches = attempt.searches if attempt.source == source else 0
        attempt.source, attempt.target = source, None
        attempt.status, attempt.due, attempt.expires = "checking", now + timedelta(hours=12), now + timedelta(days=3)
        await db.commit()
        return attempt, False
    if len(rows) < 100:
        plan.after_id = 0
    await db.commit()
    raise Skip(reason)


async def submit(db, uid, plan, conn, client, attempt, now, payload):
    from app.core import jobs
    source = attempt.source
    path = Path(source["path"])
    saved = await db.get(ManagedTitle, source["show"])
    await db.commit()
    titles = await client.get("movie" if conn.service == "radarr" else "series")
    title = target_title(titles, conn, plan.folder, path, saved)
    target = await inspect_target(client, title, conn, plan.folder, path)
    # A rescan can assign a new catalog ID even while the previous import
    # is unconfirmed. Do not retry the same managed movie or episode.
    pending = await db.scalars(select(ReplacementAttempt.target).where(
        ReplacementAttempt.connection_id == conn.id, ReplacementAttempt.file_id != attempt.file_id,
        ReplacementAttempt.status.in_((*WAITING, "unconfirmed"))))
    if any(other and all(other.get(k) == target.get(k) for k in ("external", "episode"))
           for other in pending):
        raise Skip("Prior request still unconfirmed for this managed title. Check Jobs.")
    if await queued(client, target):
        attempt.target, attempt.status, attempt.due = target, "queued", now + INTERVAL
        await db.commit()
        return "Already queued by manager. Waiting for import."
    if current_job.get().cancelled.is_set():
        raise Skip("Cancelled before search.")
    # Only a real release search spends the retry budget.
    attempt.searches += 1
    attempt.status, attempt.due = "searching", now + COOLDOWN
    await db.commit()
    indexer, guid = await find_release(client, target, set(source["required"]), any_audio=source.get("any_audio", False))
    if await inspect_target(client, title, conn, plan.folder, path) != target:
        raise Skip("Manager file changed during search. Rescan before requesting.")
    if await queued(client, target):
        attempt.target, attempt.status, attempt.due = target, "queued", now + INTERVAL
        await db.commit()
        return "Already queued by manager. Waiting for import."
    attempt_key = (conn.id, attempt.file_id)
    # Serialize the final authorization with opt-out, reconnect and catalog changes.
    async with jobs.job_manager.coordination:
        db.expire_all()
        plan, conn = await authorized(db, uid, payload)
        attempt = await db.get(ReplacementAttempt, attempt_key)
        file = await db.get(MediaFile, attempt.file_id, options=[
            selectinload(MediaFile.show), selectinload(MediaFile.audio_tracks)])
        await check_source(db, uid, plan, file, source)
        if current_job.get().cancelled.is_set():
            raise Skip("Cancelled before submission.")
        attempt.target, attempt.status, attempt.due = target, "uncertain", now + INTERVAL
        await db.commit()
        # A crash or timeout after this point leaves a durable, poll-only reservation.
        try:
            await client.request_release(indexer, guid)
        except HTTPException:
            return "Submission unconfirmed. Checking for import without resubmitting."
        attempt.status = "submitted"
        await db.commit()
    return "Replacement requested. Waiting for the manager to import it."


async def verify_import(db, uid, plan, conn, client, attempt, now):
    from app.api.media import _refresh_media_file_analysis
    from app.core.scanner import DEFAULT_EXTENSIONS
    from app.core.anime import subtitle_status
    if now >= attempt.expires:
        attempt.status, attempt.due = "unconfirmed", now + COOLDOWN
        await db.commit()
        return "Import not confirmed within 72 hours. Check the manager before retrying."
    target, source = attempt.target, attempt.source
    updated = await inspect_target(client, target, conn, plan.folder)
    path = Path(updated["path"])
    if updated["manager_file"] == target["manager_file"]:
        return "Waiting for import. The original manager file is still registered."
    if path.suffix.lower() not in DEFAULT_EXTENSIONS:
        raise Skip("Unsupported import format. Review the managed file.")
    await check_recovery(db, uid, str(path))
    imported = await asyncio.to_thread(safe_identity, path, plan.folder)
    if imported == source["identity"]:
        raise Skip("Waiting for the replacement to appear on the media mount.")
    file = await db.scalar(select(MediaFile).where(MediaFile.user_id == uid, MediaFile.file_path == str(path)))
    renamed = file is None
    if renamed:
        file = await db.get(MediaFile, attempt.file_id)
        if (not file or file.user_id != uid or file.file_path != source["path"]
                or file.source_identity != source["identity"] or Path(source["path"]).exists()):
            raise Skip("Import path changed. Run a library scan to reconcile the catalog.")
    if file.show_id != source["show"]:
        raise Skip("Imported file belongs to a different title. Review the mapping.")
    if file.id != attempt.file_id:
        # A library scan can index a renamed import before the manager poll.
        # Move the reservation in the same transaction as the successful probe.
        existing = await db.get(ReplacementAttempt, (conn.id, file.id))
        if existing:
            if existing.status in WAITING:
                raise Skip("Import already awaiting verification under another reservation.")
            attempt.searches = max(attempt.searches, existing.searches)
            await db.delete(existing)
            await db.flush()
        attempt.file_id = file.id
    user = await db.get(User, uid)
    if renamed:
        # Do not commit the new path unless the native probe and catalog update both succeed.
        file.file_path, file.filename = str(path), path.name
    await _refresh_media_file_analysis(db, file, user, release_snapshot=False)
    if file.source_identity != imported:
        raise Skip("File changed during import verification. Waiting for a stable copy.")
    imported_languages = dialogue(file)
    missing = set(source["required"]) - imported_languages
    if source.get("any_audio") and imported_languages.intersection(source["required"]):
        missing.clear()
    subtitles = [lang for lang in source["subtitles"]
                 if subtitle_status(file.subtitle_tracks or [], lang) not in ("embedded", "external")]
    if file.english_subtitles in ("missing", "unknown", None) and "en" in source["subtitles"]:
        subtitles = sorted(set(subtitles) | {"en"})
    reasons = []
    if missing:
        reasons.append("audio " + ", ".join(sorted(missing)).upper())
    if subtitles:
        reasons.append("dialogue subtitles " + ", ".join(subtitles).upper())
    attempt.status, attempt.due = ("review" if reasons else "verified"), now + COOLDOWN
    # An unsuitable import should not immediately become a fresh automatic candidate.
    if reasons:
        attempt.source = dict(source, identity=imported, path=str(path), missing=sorted(missing))
    await db.commit()
    if reasons:
        return "Imported and rescanned. Still needs review for " + " and ".join(reasons) + "."
    return "Imported and verified required audio and subtitles."


async def execute(uid, payload):
    from app.core import jobs
    now = jobs.utcnow()
    label = "Replacement check"
    waiting = False
    async with jobs.async_session_maker() as db:
        try:
            plan, conn = await authorized(db, uid, payload)
            label = conn.service.capitalize()
            attempt, waiting = await reserve(db, plan, conn, now)
            label += " · " + Path(attempt.source["path"]).name + " · missing " + ", ".join(attempt.source["missing"]).upper()
            client = Manager(conn.service, connection_url(conn), decrypt_value(conn.credential))
            await client.verify()
            if waiting:
                message = await verify_import(db, uid, plan, conn, client, attempt, now)
            else:
                message = await submit(db, uid, plan, conn, client, attempt, now, payload)
            outcome = "completed"
        except Skip as exc:
            message, outcome = str(exc), "completed"
        except (HTTPException, KeyError, ValueError, TypeError, AttributeError, OSError, OverflowError):
            message = "Cannot verify manager, file or account. Check settings and the download queue."
            outcome = "completed_with_errors"
        if current_job.get().cancelled.is_set() and not waiting and "requested" not in message:
            outcome = "cancelled"
        return {"message": label + " · " + message}, outcome
