"""Run due work through the single queue and persist delivery attempts."""
import asyncio
from datetime import timedelta
from http.client import HTTPConnection, HTTPSConnection
import json
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import select, update

from app.config import get_settings
from app.models.entities import InstanceSettings, Job, ScanAlert, ScanLocation, ScanSchedule, User, UserPreference

PREFERENCE = "scan-notifications"
DELAYS = (60, 300, 1800)


async def eligible(db, uid):
    """Authorizations can change between queue admission and background work."""
    from app.api.auth import require_session_plex_user
    user = await db.get(User, uid)
    if not user:
        return False
    instance = await db.get(InstanceSettings, 1)
    if instance and not instance.auth_required:
        return instance.owner_user_id == uid
    if user.must_change_password:
        return False
    if user.password_hash:
        return True
    if not user.plex_user_id:
        return False
    try:
        await require_session_plex_user(user.plex_user_id, db)
    except HTTPException as exc:
        if exc.status_code == 403:
            return False
        raise
    return True


def destination(channel):
    settings = get_settings()
    if channel == "webhook":
        url, token = settings.scan_webhook_url, settings.scan_webhook_token
    elif channel == "ntfy":
        url, token = settings.ntfy_url, settings.ntfy_token
    else:
        return None
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.fragment or parsed.port == 0 or "\\" in url
                or any(ord(c) < 33 for c in url + token) or channel == "ntfy" and not parsed.path.strip("/")):
            return None
    except ValueError:
        return None
    return parsed, token


def send(channel, event):
    """Use one fixed administrator endpoint. No redirects or request logging."""
    target = destination(channel)
    if not target:
        return False
    parsed, token = target
    client = (HTTPSConnection if parsed.scheme == "https" else HTTPConnection)(parsed.hostname, parsed.port, timeout=8)
    try:
        headers = {"Content-Type": "application/json", "Idempotency-Key": "trackhound-scan-" + str(event["job_id"])}
        if token:
            headers["Authorization"] = "Bearer " + token
        data = json.dumps(event)
        if channel == "ntfy":
            headers.update({"Content-Type": "text/plain; charset=utf-8", "Title": "TrackHound scan"})
            data = (f"Scan #{event['job_id']} {event['outcome'].replace('_', ' ')}. "
                    f"{event['new_issues']} new issues, {event['errors']} errors. Review Jobs for details.")
            if event.get("audio_added"):
                data += " New audio " + ", ".join(f"{lang.upper()} ({count})" for lang, count in event["audio_added"].items()) + "."
        path = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
        client.request("POST", path, body=data.encode(), headers=headers)
        return 200 <= client.getresponse().status < 300
    finally:
        client.close()


async def preference(db, uid):
    return await db.scalar(select(UserPreference.value).where(
        UserPreference.user_id == uid, UserPreference.key == PREFERENCE)) or "off"


def event_for(job_id, outcome, result):
    if outcome not in ("completed", "completed_with_warnings", "completed_with_errors", "failed", "interrupted"):
        return None
    changes = result.get("changes", {})
    errors = max(result.get("errors", 0), changes.get("failed", 0), int(outcome in ("failed", "interrupted")))
    new = changes.get("new_issues", 0)
    arrivals = changes.get("audio_added")
    if not (new or errors or arrivals):
        return None
    return dict(job_id=job_id, outcome=outcome, new_issues=new, errors=errors, **({"audio_added": arrivals} if arrivals else {}))


async def record(db, uid, job_id, outcome, result, now):
    if event_for(job_id, outcome, result):
        channel = await preference(db, uid)
        if channel in ("webhook", "ntfy") and not await db.get(ScanAlert, job_id):
            db.add(ScanAlert(job_id=job_id, channel=channel, due=now))


async def deliver_one(now):
    from app.core import jobs
    async with jobs.async_session_maker() as db:
        row = (await db.execute(select(ScanAlert, Job).join(Job, Job.id == ScanAlert.job_id)
            .where(ScanAlert.status == "pending", ScanAlert.due <= now)
            .order_by(ScanAlert.due, ScanAlert.job_id).limit(1))).first()
        if not row:
            return
        alert, job = row
        event = event_for(job.id, job.status, job.result)
        if not event or not await eligible(db, job.user_id) or await preference(db, job.user_id) != alert.channel:
            alert.status = "cancelled"
            await db.commit()
            return
        # Reserve the attempt durably before network I/O. Receivers can
        # deduplicate a retry after a crash using the stable job ID.
        alert.attempts += 1
        if alert.attempts > len(DELAYS):
            alert.status = "failed"
        else:
            alert.due = now + timedelta(seconds=DELAYS[alert.attempts - 1])
        await db.commit()
        try:
            success = await asyncio.to_thread(send, alert.channel, event)
        except Exception:
            success = False  # Never persist or log an exception with a secret path.
        if success:
            await db.execute(update(ScanAlert).where(ScanAlert.job_id == job.id,
                ScanAlert.status != "cancelled").values(status="sent"))
            await db.commit()


async def run_due(manager, now):
    """Coalesce missed intervals. Keep the next due time aligned to the original cadence."""
    from app.core import jobs
    async with manager.coordination, jobs.async_session_maker() as db:
        query = select(ScanSchedule, ScanLocation.user_id).join(ScanLocation,
            ScanLocation.id == ScanSchedule.location_id).where(
            ScanLocation.enabled.is_(True), ScanSchedule.next_run <= now).order_by(ScanSchedule.next_run)
        groups = {}
        for schedule, uid in await db.execute(query):
            groups.setdefault((uid, schedule.incremental), []).append(schedule)
        for (uid, incremental), schedules in groups.items():
            if not await eligible(db, uid) or await db.scalar(select(Job.id).where(Job.active_key == f"scan:{uid}")):
                continue
            for schedule in schedules:
                interval = timedelta(hours=schedule.interval_hours)
                schedule.next_run += (1 + (now - schedule.next_run) // interval) * interval
            try:
                await manager.enqueue_locked(db, uid, "scan", dict(location_ids=[s.location_id for s in schedules],
                                                                   incremental=incremental, scheduled=True))
            except HTTPException as exc:
                await db.rollback()
                if exc.status_code not in (409, 429):
                    raise
                return
