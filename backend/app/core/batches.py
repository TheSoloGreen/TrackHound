"""Bounded, account-owned batch review and sequential execution."""
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core import media_access
from app.core.analyzer import normalize_language
from app.core.audio_policy import policy_revision, removal_warnings, suggested_indices
from app.core.audio_roles import audio_role, select_main_track
from app.core.job_context import current_job, finish_write_verification
from app.core.profiles import load_policies
from app.core.recovery import identity
from app.core.review import FileCriteria
from app.core.storage import estimate
from app.core.audio_fixer import verify_inventory, AudioTrackRemovalError
from app.core.verification import track_evidence
from app.models.entities import MediaFile, User
from app.models.schemas import AudioTrackRemovalRequest, UpdateDefaultAudioRequest

LIMIT = 100
OVERHEAD = 64 * 1024 * 1024


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["rescan", "default", "remove"]
    filters: FileCriteria
    ids: list[PositiveInt] | None = Field(None, min_length=1, max_length=LIMIT)
    language: str | None = Field(None, max_length=24)

    @model_validator(mode="after")
    def valid_selection(self):
        if self.ids and len(set(self.ids)) != len(self.ids):
            raise ValueError("Each file may appear only once.")
        if self.action == "default":
            self.language = normalize_language(self.language)
            if not self.language:
                raise ValueError("Choose a default language.")
        elif self.language is not None:
            raise ValueError("Language only applies to the default action.")
        return self


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selection: Selection
    key: str = Field(pattern="^[a-f0-9]{64}$")
    confirm: Literal[True]


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def inspect(file, policy, selection):
    from app.api.media import _require_editable_current_file
    path, action = Path(file.file_path), selection.action
    anime = bool(file.show and file.show.is_anime)
    tracks = sorted((track_evidence(t) for t in file.audio_tracks), key=lambda t: t["index"])
    revision = policy_revision(policy, policy.keep_languages, anime, tracks)
    row = dict(id=file.id, path=str(path), size=file.file_size, scanned=file.last_scanned.isoformat(),
               policy=revision, required=sorted(policy.required_languages(anime)), action=action,
               tracks=[dict(t, role=audio_role(t)) for t in tracks], backup=None, warnings=[])

    def skip(reason):
        return dict(row, skip=reason)

    try:
        if path.resolve(strict=True) != path or not path.is_relative_to(media_access.MEDIA_ROOT):
            return skip("Review the real path under the media mount.")
        row["source"] = identity(path)
        if action == "rescan":
            return row
        _require_editable_current_file(file, action)
        if file.source_identity != row["source"]:
            return skip("Rescan this file to confirm its identity.")
        if [t["index"] for t in tracks] != list(range(len(tracks))) or not tracks:
            return skip("Rescan to verify track indices.")
        if action == "default":
            target = select_main_track(tracks, selection.language, policy.preferences.preferred_codecs)
            if target is None:
                return skip("No suitable main track.")
            row["target"] = target
            if [t["index"] for t in tracks if t["is_default"]] == [target]:
                return skip("Already the only default.")
            verify_inventory(str(path), tracks, [target])
            row["backup"] = str(path) + ".bak"
            if os.path.lexists(row["backup"]):
                return skip("A recovery backup already exists.")
            row["required_bytes"] = 2 * file.file_size + OVERHEAD
            return row
        # No batch can discard unresolved or untagged audio, including tracks
        # inferred from a title, even if the user removed UND from their policy.
        keep = set(suggested_indices(policy, tracks, anime))
        keep.update(t["index"] for t in tracks if not normalize_language(t["language_raw"])
                    or not normalize_language(t["language"]) or t["is_default"])
        row["keep"] = sorted(keep)
        row["remove"] = [t["index"] for t in tracks if t["index"] not in keep]
        if not keep or not row["remove"]:
            return skip("No safe tracks to remove.")
        if not any(t["index"] in keep and audio_role(t) == "main" for t in tracks):
            return skip("No main audio would remain. Review individually.")
        verify_inventory(str(path), tracks, keep)
        sizes = [estimate(file.duration_ms, t["bitrate"], file.file_size)
                 for t in tracks if t["index"] not in keep]
        row["estimated_bytes"] = sum(sizes) if all(sizes) and sum(sizes) <= file.file_size else None
        row["warnings"] = removal_warnings(policy, tracks, keep, anime)
        if row["warnings"]:
            return skip("Would introduce a policy issue. Review individually.")
        row["backup"] = str(path) + ".bak"
        if os.path.lexists(row["backup"]):
            return skip("A recovery backup already exists.")
        row["required_bytes"] = 2 * file.file_size + OVERHEAD
        return row
    except AudioTrackRemovalError as exc:
        return skip(str(exc))
    except HTTPException as exc:
        return skip(str(exc.detail))
    except (OSError, ValueError, RuntimeError):
        return skip("File unavailable or unsafe. Rescan before editing.")


def capacity(rows):
    volumes = {}
    for row in rows:
        if not row.get("required_bytes") or row.get("skip"):
            continue
        volume = row["source"][0]
        if volume not in volumes:
            path = Path(row["path"]).parent
            try:
                free = shutil.disk_usage(path).free
            except OSError as exc:
                raise HTTPException(409, "Unable to verify free space on a media volume.") from exc
            volumes[volume] = dict(folder=str(path), free=free, required=0)
        volumes[volume]["required"] += row["required_bytes"]
    return list(volumes.values())


async def plan(db, uid, selection):
    query = select(MediaFile).options(selectinload(MediaFile.show), selectinload(MediaFile.audio_tracks)).where(
        *selection.filters.predicates(uid))
    if selection.ids:
        query = query.where(MediaFile.id.in_(selection.ids))
    files = (await db.scalars(query.order_by(MediaFile.id).limit(LIMIT + 1))).all()
    if len(files) > LIMIT:
        raise HTTPException(400, f"Narrow the filters or select at most {LIMIT} files.")
    if not files or (selection.ids and len(files) != len(selection.ids)):
        raise HTTPException(409, "The selection is empty or has changed. Refresh the filters.")
    policies = await load_policies(db, uid)
    rows = [await asyncio.to_thread(inspect, file, policies.resolve(file.file_path, file.show_id), selection)
            for file in files]
    volumes = await asyncio.to_thread(capacity, rows)
    ready = [r for r in rows if not r.get("skip")]
    # Free bytes can vary between requests. Recheck the limit on admission
    # and during each native write, without signing a transient reading.
    return dict(key=digest([uid, selection.model_dump(), rows]), items=rows, volumes=volumes,
                enough_space=all(v["free"] >= v["required"] for v in volumes),
                ready=len(ready), skipped=len(rows) - len(ready),
                backup_bytes=sum(r["size"] for r in ready if r["backup"]))


async def perform(db, user, spec, item):
    from app.api import media
    file = await db.scalar(select(MediaFile).options(selectinload(MediaFile.show), selectinload(MediaFile.audio_tracks))
                           .where(MediaFile.id == item["id"], MediaFile.user_id == user.id))
    if not file:
        raise HTTPException(409, "File no longer in the catalog.")
    policy = (await load_policies(db, user.id)).resolve(file.file_path, file.show_id)
    row = await asyncio.to_thread(inspect, file, policy, spec)
    if digest(row) != item["key"] or row.get("skip"):
        raise HTTPException(409, "Plan changed. Review this file again.")
    if spec.action == "rescan":
        await media.rescan_media_file(file.id, user, db)
        return
    with finish_write_verification():
        if spec.action == "default":
            await media.update_media_file_default_audio(file.id, UpdateDefaultAudioRequest(
                expected_last_scanned=file.last_scanned, track_index=row["target"]), user, db)
        else:
            await media.remove_media_file_audio_tracks(file.id, AudioTrackRemovalRequest(
                keep_track_indices=row["keep"], expected_last_scanned=file.last_scanned,
                expected_policy_revision=row["policy"], keep_backup=True), user, db)


async def execute_batch(uid, payload, save):
    from app.core import jobs
    spec = Selection.model_validate(payload["selection"])
    results = []
    items = payload["items"]
    for item in items:
        if current_job.get().cancelled.is_set():
            break
        entry = {"id": item["id"], "path": item["path"]}
        if item.get("skip"):
            entry.update(state="skipped", message=item["skip"])
        else:
            async with jobs.async_session_maker() as db:
                try:
                    await perform(db, await db.get(User, uid), spec, item)
                    await db.commit()
                    entry.update(state="completed")
                except HTTPException as exc:
                    await db.rollback()
                    entry.update(state="failed", message=str(exc.detail))
                except Exception:
                    await db.rollback()
                    entry.update(state="failed", message="Could not finish. Check edit history and rescan before retrying.")
        results.append(entry)
        await save(dict(files_scanned=len(results), files_total=len(items), items=results), force=True)
    failed = sum(r["state"] == "failed" for r in results)
    succeeded = sum(r["state"] == "completed" for r in results)
    outcome = "cancelled" if len(results) < len(items) else "completed_with_errors" if failed else "completed"
    return {"message": f"{succeeded} completed, {failed} failed, {len(results)-failed-succeeded} skipped."}, outcome
