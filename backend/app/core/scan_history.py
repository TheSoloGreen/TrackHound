"""Attach per-file changes to their scan in the same catalog transaction."""
from collections import Counter

from sqlalchemy import delete, func, select, case

from app.core.job_context import current_job
from app.models.entities import Job, ScanOutcome

DETAIL_RUNS = 20


def snapshot(file):
    if file is None:
        return None
    languages = {r.language: r.status for r in file.coverage if r.kind in ("follow", "audio")}
    # Include the legacy English lens only when relevant. Profiles can track
    # other languages exclusively or choose inventory only.
    legacy = file.legacy_rule or {}
    if not file.profile_snapshot and (not legacy or "en" in legacy.get("required_audio", [])
                                      or "en" in legacy.get("follow_audio", [])):
        languages["en"] = file.dub_status
    return (frozenset(issue.code for issue in file.issue_records), file.dub_status, file.source_identity,
            file.file_size, file.last_modified, file.show_id, file.season_id, file.episode_number,
            file.episode_end, file.container_format, file.duration_ms, file.subtitle_tracks,
            languages)


def record(db, path, state, previous=None, current=None):
    run = current_job.get()
    if not run or run.kind != "scan":
        return
    new, fixed, dub = [], [], False
    arrivals = {}
    if current is not None:
        prior = previous[0] if previous else frozenset()
        new = sorted(current[0] - prior)
        fixed = sorted(prior - current[0])
        # A new preference, new file or uncertain track is never proof of a new dub.
        if previous:
            arrivals = {language: True for language, status in current[-1].items()
                        if status == "available" and previous[-1].get(language) == "missing"}
        dub = "en" in arrivals  # Preserve the original English scan links.
        state = "added" if not previous else "changed" if previous != current else "unchanged"
    # A missing or unreadable file is never counted as a resolved issue.
    db.add(ScanOutcome(job_id=run.job_id, path=path, state=state, new_issues=new, resolved=fixed,
                       new_count=len(new), resolved_count=len(fixed), dub_arrived=dub, audio_added=arrivals or None))


async def counts(db, job_id):
    result = dict(added=0, changed=0, unchanged=0, missing=0, skipped=0, failed=0,
                  new_issues=0, resolved=0, english_added=0)
    for state, total, new, fixed, dubs in await db.execute(
        select(ScanOutcome.state, func.count(), func.sum(ScanOutcome.new_count),
               func.sum(ScanOutcome.resolved_count), func.sum(case((ScanOutcome.dub_arrived, 1), else_=0)))
        .where(ScanOutcome.job_id == job_id).group_by(ScanOutcome.state)
    ):
        result[state] = total
        result["new_issues"] += new
        result["resolved"] += fixed
        result["english_added"] += dubs
    arrivals = Counter()
    for added in await db.scalars(select(ScanOutcome.audio_added).where(
            ScanOutcome.job_id == job_id, ScanOutcome.audio_added.is_not(None))):
        arrivals.update(added.keys())
    if arrivals:
        result["audio_added"] = dict(arrivals)
    result["succeeded"] = result["added"] + result["changed"] + result["unchanged"]
    return result


async def trim(db, user_id):
    expired = select(Job.id).where(Job.user_id == user_id, Job.kind == "scan",
        Job.started_at.is_not(None), Job.finished_at.is_not(None)).order_by(
        Job.finished_at.desc(), Job.id.desc()).offset(DETAIL_RUNS)
    await db.execute(delete(ScanOutcome).where(ScanOutcome.job_id.in_(expired)))
