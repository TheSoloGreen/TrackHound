"""Account-scoped labels and read-only timelines for the durable queue."""
from collections import defaultdict
from pathlib import Path

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import selectinload

from app.core.analyzer import ANALYSIS_VERSION
from app.core.audio_roles import audio_role
from app.models.entities import EditRecord, Job, MediaFile, Show
from app.models.schemas import JobListResponse, JobResponse

ACTIVE = ("queued", "running")


async def _files_at_paths(db, uid, paths):
    # Batch across the whole page. A scan can have up to 50 saved warnings.
    unique = list(set(paths))
    ids = {}
    for start in range(0, len(unique), 500):
        ids.update((await db.execute(select(MediaFile.file_path, MediaFile.id).where(
            MediaFile.user_id == uid, MediaFile.file_path.in_(unique[start:start + 500])))).all())
    return ids


async def warning_targets(db, uid, paths):
    paths = paths or {}
    ids = await _files_at_paths(db, uid, paths.values())
    return {int(i): ids[path] for i, path in paths.items() if path in ids}


def job_order():
    return (case((Job.status == "running", 0), (Job.status == "queued", 1), else_=2),
            case((Job.status.in_(ACTIVE), Job.id), else_=0),
            Job.finished_at.desc().nulls_last(), Job.id.desc())


async def jobs_page(db, uid, offset, limit, search="", attention=False, job_id=None):
    scope = Job.user_id == uid
    path = Job.payload["target_path"].as_string()
    file_id = Job.payload["file_id"].as_integer()
    edit_id = Job.payload["edit_id"].as_integer()
    query = (select(Job, MediaFile.filename, MediaFile.file_path, Show.title)
        .outerjoin(MediaFile, and_(MediaFile.user_id == uid, MediaFile.id == file_id,
                                   or_(path.is_(None), MediaFile.file_path == path)))
        .outerjoin(Show, and_(Show.user_id == uid, Show.id == func.coalesce(
            MediaFile.show_id, Job.payload["show_id"].as_integer()))).where(scope))
    if job_id is not None:
        query = query.where(Job.id == job_id)
    if attention:
        query = query.where(Job.status.in_(("failed", "interrupted", "completed_with_errors", "completed_with_warnings")))
    term = search.strip()
    if term:
        match = or_(MediaFile.filename.icontains(term, autoescape=True), Show.title.icontains(term, autoescape=True),
                    path.icontains(term, autoescape=True), Job.kind.icontains(term, autoescape=True),
                    select(EditRecord.id).where(EditRecord.user_id == uid,
                        or_(EditRecord.job_id == Job.id, EditRecord.id == edit_id),
                        EditRecord.path.icontains(term, autoescape=True)).exists())
        number = term.removeprefix("#").strip()
        if number.isascii() and number.isdigit() and len(number) < 10:
            match = Job.id == int(number) if term.startswith("#") else or_(match, Job.id == int(number), file_id == int(number))
        query = query.where(match)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    latest = await db.scalar(select(func.max(Job.finished_at)).where(scope))
    rows = (await db.execute(query.order_by(*job_order()).offset(offset).limit(limit))).all()
    ids = [job.id for job, *_ in rows]
    explicit = [job.payload["edit_id"] for job, *_ in rows if job.payload.get("edit_id")]
    linked = defaultdict(list)
    by_id = {}
    if rows:
        for edit in (await db.execute(select(EditRecord.id, EditRecord.job_id, EditRecord.path, EditRecord.stage,
                EditRecord.evidence["reverified_by"].as_integer().label("rescan")).where(
                    EditRecord.user_id == uid, or_(EditRecord.job_id.in_(ids), EditRecord.id.in_(explicit),
                    EditRecord.evidence["reverified_by"].as_integer().in_(ids))).order_by(EditRecord.id.desc()))):
            linked[edit.job_id].append(edit)
            if edit.rescan:
                linked[edit.rescan].append(edit)
            by_id[edit.id] = edit
    warning_files = await _files_at_paths(db, uid, (
        path for job, *_ in rows if job.kind == "scan"
        for path in (job.progress.get("warning_paths") or {}).values()))
    items = []
    for job, filename, current_path, title in rows:
        item = JobResponse.model_validate(job)
        direct = by_id.get(job.payload.get("edit_id"))
        edits = [direct] if direct else linked[job.id]
        item.edit_ids = [e.id for e in edits]
        recorded = job.payload.get("target_path") or (edits[0].path if edits and job.target_file_id else None)
        if recorded and recorded != current_path:
            item.target_file_id = None
            title = None
        item.target_name = Path(recorded).name if recorded else filename or title
        item.target_title = title
        if job.status == "running" and job.kind in ("remove_audio", "default_audio", "language_tag", "restore", "delete_backup"):
            stage = edits[0].stage if edits else None
            item.stage = (stage if stage in ("writing", "replacing", "deleting", "restoring") else
                          "refreshing" if edits and edits[0].job_id == job.id and stage == "completed" else "checking")
        if job.kind == "scan":
            item.warning_files = {int(i): warning_files[path]
                                  for i, path in (job.progress.get("warning_paths") or {}).items()
                                  if path in warning_files}
        items.append(item)
    return JobListResponse(items=items, total=total, latest_finished_at=latest)


def summary(job):
    return dict(id=job.id, kind=job.kind, status=job.status, rejected=bool(job.result.get("rejected")),
                message=job.result.get("message") if job.kind == "rescan_file" else None,
                error=job.error, finished_at=job.finished_at.isoformat() if job.finished_at else None)


async def timeline(db, uid, entries):
    if not entries:
        return []
    paths = {row.path for row in entries}
    related = {row.id for row in entries}
    ids = {row.job_id for row in entries} | {
        row.evidence["reverified_by"] for row in entries if row.evidence.get("reverified_by")}
    jobs = list(await db.scalars(select(Job).where(Job.user_id == uid,
        or_(Job.id.in_(ids), Job.payload["edit_id"].as_integer().in_(related))).order_by(*job_order())))
    files = {f.file_path: f for f in await db.scalars(select(MediaFile).where(
        MediaFile.user_id == uid, MediaFile.file_path.in_(paths)).options(selectinload(MediaFile.audio_tracks)))}
    result = []
    for row in entries:
        evidence = row.evidence
        media = files.get(row.path)
        verified = bool(media and media.analysis_version == ANALYSIS_VERSION and evidence.get("scanned")
                        and evidence.get("output") and evidence["output"] == media.source_identity)
        jobs_for_edit = [summary(j) for j in jobs if j.id == row.job_id or j.id == evidence.get("reverified_by")
                         or j.payload.get("edit_id") == row.id]
        jobs_for_edit.extend(dict(j, archived=True) for j in row.past_jobs or [])
        tracks = []
        if verified:
            for t in sorted(media.audio_tracks, key=lambda t: t.track_index):
                tracks.append(dict(index=t.track_index, language=t.verified_language or t.language,
                    role=audio_role({"language_raw": t.language_raw, "title": t.title, "verified_language": t.verified_language}),
                    is_default=t.is_default, codec=t.codec))
        result.append(dict(id=row.id, job=row.job_id, kind=row.kind, stage=row.stage, path=row.path,
            created_at=row.created_at, flags=evidence.get("original_flags", []), saved=evidence.get("saved"),
            temporary=evidence.get("temporary"), backup=evidence.get("backup"),
            verified_output=bool(evidence.get("output")), reverified_by=evidence.get("reverified_by"),
            file_id=media.id if media else None, last_scanned=media.last_scanned if media else None,
            verified_tracks=tracks, jobs=jobs_for_edit, output_sha256=evidence.get("output_sha256"),
            backup_sha256=evidence.get("backup_sha256")))
    return result


async def archive_outcomes(db, uid, old):
    """Keep original outcomes when detailed jobs age out. Never persist request keys."""
    jobs = list(await db.scalars(select(Job).where(Job.user_id == uid, Job.id.in_(old))))
    if not jobs:
        return
    entries = await db.scalars(select(EditRecord).where(EditRecord.user_id == uid, or_(
        EditRecord.job_id.in_([j.id for j in jobs]),
        EditRecord.evidence["reverified_by"].as_integer().in_([j.id for j in jobs]),
        EditRecord.id.in_([j.payload.get("edit_id") for j in jobs if j.payload.get("edit_id")]))))
    for entry in entries:
        e = entry.evidence
        past = [summary(j) for j in jobs if j.id == entry.job_id or j.id == e.get("reverified_by")
                or j.payload.get("edit_id") == entry.id]
        entry.past_jobs = past + (entry.past_jobs or [])
