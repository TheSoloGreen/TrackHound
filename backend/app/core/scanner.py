"""Media file scanner for discovering and processing media files."""

import asyncio
import logging
import stat as stat_module
import os
from app.core.episodes import parse_show_info, prefer_plex
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import update, select, func, delete, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import OperationalError

from app.models.database import async_session_maker
from app.models.entities import MediaFile, Show, Season, ScanLocation, AudioTrack, EditRecord
from app.core.analyzer import FAILED_ANALYSIS, ANALYSIS_VERSION, AudioAnalyzer, require_successful_analysis
from app.core.artwork import artwork_reference
from app.core.media_access import get_media_edit_capabilities
from app.core.plex_connector import AmbiguousPlexMatch, PlexConnector, PlexShowMatch
from app.core.plex_settings import configuration as plex_configuration
from app.core.anime import index_sidecars, external_changed, record_subtitles, sidecar_tracks
from app.core.preference_engine import PreferenceEngine, AudioPreferences
from app.core.audio_fixer import set_default_track_by_index
from app.models.schemas import AnimeDetectionSettings, normalize_file_extensions
from app.core.user_settings import load_user_settings
from app.core.profiles import load_policies
from app.core import scan_history
from app.core.verification import file_identity, reconcile_tracks
from app.core.classification import anime_folder_match, classify_show
from app.core.audio_roles import audio_role, select_main_track
from app.core.issue_catalog import apply_evaluation
from app.core.scan_state import scan_state_manager
from app.core.job_context import current_job, finish_write_verification

logger = logging.getLogger(__name__)

# Default supported extensions
DEFAULT_EXTENSIONS = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv"}

def parse_movie_title(file_path: str, base_path: str) -> str:
    """
    Parse movie title from a file path.

    For movies, the parent folder name is typically the movie title,
    or the filename itself if it's directly in the base path.
    """
    relative_path = os.path.relpath(file_path, base_path)
    parts = Path(relative_path).parts

    if len(parts) >= 2:
        # Use the top-level folder as the movie title
        return parts[0].strip().replace(".", " ")

    # File is directly in the base path — use filename without extension
    return Path(file_path).stem.strip().replace(".", " ")


class MediaScanner:
    """Scan one user's library using a snapshot of their saved preferences."""

    def __init__(self, extensions=None, plex_token=None, audio_preferences=None, anime_detection=None, *, plex_config=None):
        self.extensions = set(normalize_file_extensions(list(extensions))) if extensions is not None else DEFAULT_EXTENSIONS
        self._sidecars = {}
        self.analyzer = AudioAnalyzer()
        self.anime_detection = anime_detection or AnimeDetectionSettings()
        self.plex_revision = None
        self.plex_connector = PlexConnector(plex_token, anime_genres=self.anime_detection.anime_genres,
                                            **(plex_config or {})) if plex_token else None
        self.plex_failed = False
        self.preference_engine = PreferenceEngine(audio_preferences)
        self.policies = None

    def policy(self, path, show_id, media_type=None):
        return self.policies.resolve(path, show_id, media_type) if self.policies else self.preference_engine

    def _get_english_default_fix_index(self, audio_tracks: list[dict]) -> Optional[int]:
        """Return the English track index to promote as default, if needed."""
        defaults = [track for track in audio_tracks if track.get("is_default")]
        if len(defaults) == 1 and defaults[0].get("language") == "en" and audio_role(defaults[0]) == "main":
            return None
        return select_main_track(audio_tracks, "en", self.preference_engine.preferences.preferred_codecs)

    def _auto_fix_default_track(self, file_path: str, audio_info: dict, is_anime: bool, *,
                                expected_identity=None, verified_output=None) -> dict:
        """Try to set the English track as default for non-anime files when enabled."""
        if not self.preference_engine.preferences.auto_fix_english_default_non_anime:
            return audio_info

        audio_tracks = audio_info.get("audio_tracks", [])
        if is_anime or not audio_tracks:
            return audio_info

        if not get_media_edit_capabilities(file_path).set_default_audio:
            return audio_info

        english_index = self._get_english_default_fix_index(audio_tracks)
        if english_index is None:
            return audio_info

        if set_default_track_by_index(file_path, audio_tracks, english_index,
                                      expected_identity=expected_identity, verified_output=verified_output):
            logger.info("Auto-fixed default audio track to English: %s", file_path)
        else:
            logger.warning("Auto-fix skipped or failed for file: %s", file_path)
        # A failed verification may follow a partial native edit. Cancellation
        # waits for the bounded post-edit analysis so cached flags stay current.
        with finish_write_verification():
            return self.analyzer.analyze(file_path)

    def _guarded_auto_edit(self, file_path, prepared, is_anime):
        expected = file_identity(prepared["stat"])
        if file_identity(os.stat(file_path)) != expected:
            raise ValueError("Source changed before auto-edit. Rescan first.")
        output = []
        audio = self._auto_fix_default_track(
            file_path, prepared["audio"], is_anime, expected_identity=expected, verified_output=output)
        after = os.stat(file_path)
        if output and prepared.get("managed") and current_job.get():
            prepared["installed"] = output
        elif file_identity(after) != (output or expected):
            raise ValueError("Source changed during auto-edit. Rescan first.")
        prepared.update(audio=require_successful_analysis(audio), stat=after, fixed=True)

    def discover_files(self, location: str) -> list[str]:
        """Fail the location on unreadable directories instead of returning a partial list."""
        root_path = Path(location).resolve(strict=True)
        if not root_path.is_dir():
            raise ValueError(f"Location is not a directory: {location}")
        files = []

        def fail(error):
            raise error

        for root, folders, names in os.walk(root_path, onerror=fail):
            folders[:] = [folder for folder in folders if not folder.casefold().startswith(".trackhound-")]
            execution = current_job.get()
            if execution and execution.cancelled.is_set():
                raise InterruptedError("File discovery cancelled")
            self._sidecars[Path(root)] = index_sidecars(names, DEFAULT_EXTENSIONS | set(self.extensions))
            for name in names:
                lower = name.casefold()
                if (lower.startswith(".trackhound-") or lower.endswith(".bak")
                        or ".before-restore-" in lower or Path(lower).suffix not in self.extensions):
                    continue
                path = Path(root) / name
                resolved = path.resolve(strict=True)
                if resolved.is_relative_to(root_path) and resolved.is_file():
                    files.append(str(path))
        return sorted(files)

    async def process_file(self, file_path, base_path, media_type, user_id, db, *, incremental=True, managed=False):
        """Managed scans own the transaction; other callers retain their savepoint."""
        prepared = {}
        for attempt in range(4):
            if managed and await scan_state_manager.is_cancel_requested(user_id):
                return None
            try:
                match = (await db.execute(select(MediaFile, Show.media_type, Show.is_anime)
                    .outerjoin(Show, (Show.id == MediaFile.show_id) & (Show.user_id == user_id))
                    .where(MediaFile.file_path == file_path, MediaFile.user_id == user_id))).first()
                existing = match[0] if match else None
                before = await asyncio.to_thread(os.stat, file_path)
                location = Path(file_path)
                grouped = self._sidecars.get(location.parent)
                names = grouped.get(location.stem.casefold(), []) if grouped is not None else None
                external = await asyncio.to_thread(sidecar_tracks, file_path, names) if names != [] else []
                needs_subtitles = existing and external_changed(existing, external)
                if existing and (existing.english_subtitles is None or existing.subtitle_tracks is None):
                    policy = self.policy(file_path, existing.show_id, match.media_type)
                    if policy.profile:
                        needs_subtitles = needs_subtitles or policy.needs_inventory(existing, bool(match.is_anime))
                    elif policy.preferences.require_english_subtitles_anime:
                        needs_subtitles = needs_subtitles or match.is_anime
                if (incremental and existing and not needs_subtitles and existing.analysis_version == ANALYSIS_VERSION
                        and (not self.plex_revision or (existing.plex_match or {}).get("revision") == self.plex_revision)
                        and existing.last_modified == datetime.fromtimestamp(before.st_mtime) and existing.file_size == before.st_size
                        and existing.source_identity == file_identity(before)):
                    if managed:
                        scan_history.record(db, file_path, 'skipped')
                        await db.commit()
                    return existing
                if managed:
                    # Release the read snapshot before slow probes/network calls.
                    await db.rollback()
                if not prepared:
                    prepared.update(await self._prepare_file(file_path, base_path, media_type, user_id))
                if managed and await scan_state_manager.is_cancel_requested(user_id):
                    return None
                prepared["external"] = external
                prepared["managed"] = managed
                async with db.begin_nested():
                    result = await self._process_file(file_path, base_path, media_type, user_id, db, prepared)
                if prepared.pop("defer_edit", False):
                    # Journal writes use a separate durable transaction. Release
                    # the scan snapshot first, then re-read catalog state.
                    await db.rollback()
                    await asyncio.to_thread(self._guarded_auto_edit, file_path, prepared, False)
                    async with db.begin_nested():
                        result = await self._process_file(file_path, base_path, media_type, user_id, db, prepared)
                if managed:
                    await db.commit()
                return result
            except Exception as error:
                if managed:
                    # A savepoint rollback alone cannot refresh a WAL read snapshot.
                    await db.rollback()
                code = getattr(getattr(error, "orig", None), "sqlite_errorcode", 0) or 0
                transient = isinstance(error, OperationalError) and (code & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                if managed and transient and attempt < 3:
                    await asyncio.sleep(0.1 * 2 ** attempt)
                    continue
                logger.error("Error processing file %s: %s", file_path, error)
                message = "Database remained busy after retries; retry this file when other writes finish." if transient else str(error)
                if managed and not await scan_state_manager.is_cancel_requested(user_id):
                    # Keep prior results visible but revoke all write evidence until a fresh probe.
                    await db.execute(update(MediaFile).where(
                        MediaFile.user_id == user_id, MediaFile.file_path == file_path
                    ).values(analysis_version=FAILED_ANALYSIS))
                    scan_history.record(db, file_path, "failed")
                    await db.commit()
                await scan_state_manager.append_error(user_id, f"{file_path}: {message}")
                return None

    async def _prepare_file(self, file_path, base_path, media_type, user_id):
        before = await asyncio.to_thread(os.stat, file_path)
        audio = require_successful_analysis(await asyncio.to_thread(self.analyzer.analyze, file_path))
        after = await asyncio.to_thread(os.stat, file_path)
        if file_identity(before) != file_identity(after):
            raise ValueError("File changed during analysis; retry the scan when external writes finish.")
        base_type = "movie" if media_type == "movie" else "tv"
        info = ({"show": parse_movie_title(file_path, base_path), "season": None, "episode": None}
                if base_type == "movie" else parse_show_info(file_path, base_path))
        metadata = None
        metadata_ambiguous = False
        evidence = None
        if self.plex_connector:
            try:
                lookup = self.plex_connector.sync_movie_metadata if base_type == "movie" else self.plex_connector.sync_show_metadata
                metadata = await asyncio.to_thread(lookup, file_path=file_path, title_from_path=info["show"])
                ambiguity = getattr(self.plex_connector, "last_ambiguity", None)
                if metadata:
                    evidence = dict(metadata.get("match", {}), status="matched")
                elif isinstance(ambiguity, PlexShowMatch) and ambiguity.ambiguous:
                    metadata_ambiguous = True
                    evidence = dict(status="ambiguous", strategy=ambiguity.strategy, candidates=ambiguity.candidate_count)
                    await scan_state_manager.append_warning(user_id, f"{file_path}: Ambiguous Plex movie. Check mapping and year.", path=file_path)
                else:
                    evidence = {"status": "unmatched"}
            except AmbiguousPlexMatch as error:
                evidence = dict(status="ambiguous", strategy=error.match.strategy, candidates=error.match.candidate_count)
                metadata_ambiguous = True
                await scan_state_manager.append_warning(user_id, f"{file_path}: {error}", path=file_path)
            except Exception as error:
                logger.warning("Plex enrichment disabled for this scan (%s)", type(error).__name__)
                self.plex_connector = None
                self.plex_failed = True
                await scan_state_manager.append_warning(user_id, "Plex metadata is unavailable. Local scanning continues; check Plex server access or sign in again before the next scan.")

        if base_type != "movie":
            info = prefer_plex(info, metadata)
        if evidence:
            evidence["revision"] = self.plex_revision
        elif self.plex_failed:
            evidence = {"status": "unavailable"}
        return {"audio": audio, "info": info, "plex_match": evidence, "metadata": metadata, "metadata_ambiguous": metadata_ambiguous,
                "stat": after, "fixed": False}

    async def _verify_automatic_edit(self, file_path, prepared, user_id, db):
        from app.core.recovery import verify_install
        output = prepared["installed"]
        entry = await db.scalar(select(EditRecord).where(
            EditRecord.job_id == current_job.get().job_id, EditRecord.user_id == user_id,
            EditRecord.path == file_path, EditRecord.stage == "completed", EditRecord.kind == "default_audio"))
        if not entry or entry.evidence.get("output") != output:
            raise ValueError("Cannot verify automatic edit history.")
        after = file_identity(prepared["stat"])
        evidence = await asyncio.to_thread(verify_install, entry, output, after)
        if output != after:
            with finish_write_verification():
                audio = require_successful_analysis(await asyncio.to_thread(self.analyzer.analyze, file_path))
            final = await asyncio.to_thread(os.stat, file_path)
            if file_identity(final) != after:
                raise ValueError("File changed again during automatic edit verification.")
            prepared.update(audio=audio, stat=final)
        defaults = [t["index"] for t in prepared["audio"]["audio_tracks"] if t.get("is_default")]
        if defaults != [evidence["target"]]:
            raise ValueError("Analysis did not confirm the automatic default. Preserve the backup.")
        entry.evidence = dict(evidence, scanned=True)

    async def _process_file(self, file_path, base_path, media_type, user_id, db, prepared):
        if prepared.get("installed"):
            await self._verify_automatic_edit(file_path, prepared, user_id, db)
        existing = await db.scalar(select(MediaFile).where(MediaFile.file_path == file_path, MediaFile.user_id == user_id))
        audio, info, metadata = prepared["audio"], prepared["info"], prepared["metadata"]
        base_type = "movie" if media_type == "movie" else "tv"
        current = await asyncio.to_thread(os.stat, file_path)
        previous = prepared["stat"]
        if file_identity(current) != file_identity(previous):
            raise ValueError("File changed before persistence; retry the scan.")
        title = metadata.get("title") if metadata else info["show"]
        rating_key = metadata.get("plex_rating_key") if metadata else None
        server_id = metadata.get("server_id") if metadata else None
        show = await db.scalar(select(Show).where(Show.id == existing.show_id, Show.user_id == user_id)) if existing and existing.show_id else None
        previous_show = show
        if show and show.plex_rating_key and rating_key and (
                show.plex_rating_key != rating_key or (show.plex_server_id and show.plex_server_id != server_id)):
            # A replaced file or historically merged remake must follow its own identity.
            show = None
        if (show and show.plex_rating_key and self.plex_revision and not rating_key
                and (prepared.get("plex_match") or {}).get("status") in ("unmatched", "ambiguous")):
            # A changed library selection cannot re-authorize the old Plex identity.
            show = None
        if not show and rating_key:
            show = await db.scalar(select(Show).where(Show.plex_server_id == server_id, Show.plex_rating_key == rating_key, Show.user_id == user_id, Show.base_media_type == base_type).order_by(Show.id).limit(1))
        if not show and title:
            candidates = (await db.scalars(select(Show).where(
                Show.user_id == user_id, Show.title.in_([title, info["show"]]),
                Show.base_media_type == base_type, Show.plex_rating_key.is_(None)
            ).order_by(Show.id).limit(2))).all()
            # Local enrichment is permitted only when one unclaimed title matches.
            show = candidates[0] if len(candidates) == 1 else None

        # An anime location forces anime; other locations allow automatic hints.
        # Manual positive and negative overrides win, including before auto-fix.
        folder_hint = anime_folder_match(file_path, self.anime_detection.anime_folder_keywords)
        plex_hint = bool(self.anime_detection.use_plex_genres and metadata and metadata.get("is_anime"))
        is_anime = media_type == "anime" or folder_hint or plex_hint
        source = "location" if media_type == "anime" else "folder" if folder_hint else "plex_genre" if plex_hint else None
        if show and show.anime_source == "manual":
            is_anime, source, base_type = show.is_anime, "manual", show.base_media_type
        elif show and (self.plex_failed or prepared.get("metadata_ambiguous")) and self.anime_detection.use_plex_genres and show.anime_source == "plex_genre" and not is_anime:
            is_anime, source = show.is_anime, "plex_genre"

        policy = self.policy(file_path, show.id if show else None, "anime" if is_anime else base_type)
        scheduled = current_job.get() and current_job.get().scheduled
        prior_match = existing.plex_match if existing else None
        if not prepared.get("plex_match") and prior_match:
            # Disabling Plex cannot turn a lost match into permission for local auto-edits.
            prepared["plex_match"] = {"status": "unavailable"}
        match_status = (prepared.get("plex_match") or {}).get("status")
        uncertain = (self.plex_failed or prepared.get("metadata_ambiguous")
                     or match_status not in (None, "matched")
                     or (self.plex_revision and not rating_key)
                     or (previous_show and (previous_show is not show
                         or (previous_show.plex_rating_key and previous_show.plex_rating_key != rating_key)))
                     or (existing and existing.analysis_version == FAILED_ANALYSIS))
        can_auto_edit = not uncertain and not scheduled and not policy.profile and not (existing and any(
            r["status"] == "active" for r in existing.language_reviews or []))
        if (can_auto_edit and prepared.get("managed") and current_job.get() and not prepared["fixed"]
                and not prepared.get("metadata_ambiguous") and not is_anime
                and self.preference_engine.preferences.auto_fix_english_default_non_anime
                and self._get_english_default_fix_index(audio.get("audio_tracks", [])) is not None):
            prepared["defer_edit"] = True
            return None

        if title and not show:
            show = Show(user_id=user_id, title=title)
            db.add(show)
        if show:
            classify_show(show, is_anime, source, base_type)
            if metadata:
                show.title = title
                show.plex_rating_key = rating_key
                show.plex_server_id = server_id
                show.thumb_url = artwork_reference(metadata.get("thumb_url"))
            await db.flush()

        if not prepared["fixed"]:
            # Cache the resulting probe before any retriable database persistence.
            # Never repeat a physical edit when a later flush or commit is busy.
            if can_auto_edit and not prepared.get("metadata_ambiguous"):
                await asyncio.to_thread(self._guarded_auto_edit, file_path, prepared, is_anime)
            prepared["fixed"] = True
        audio, after = prepared["audio"], prepared["stat"]
        if file_identity(await asyncio.to_thread(os.stat, file_path)) != file_identity(after):
            raise ValueError("Source changed before catalog update. Retry the scan.")
        season = None
        if show and base_type != "movie" and info.get("season") is not None:
            season = await db.scalar(select(Season).where(Season.show_id == show.id, Season.season_number == info["season"]).order_by(Season.id).limit(1))
            if not season:
                season = Season(show_id=show.id, season_number=info["season"])
                db.add(season)
                await db.flush()

        prior = scan_history.snapshot(existing)
        media_file = existing or MediaFile(user_id=user_id, file_path=file_path)
        if existing:
            await db.execute(delete(AudioTrack).where(AudioTrack.media_file_id == existing.id))
        else:
            db.add(media_file)
        media_file.filename = Path(file_path).name
        media_file.plex_match = prepared.get("plex_match")
        media_file.show_id = show.id if show else None
        media_file.season_id = season.id if season else None
        media_file.episode_number = info.get("episode") if base_type != "movie" else None
        media_file.episode_end = info.get("episode_end")
        media_file.episode_source = info.get("source")
        media_file.episode_review = info.get("review")
        media_file.episode_title = info.get("episode_title")
        media_file.file_size = after.st_size
        media_file.container_format = audio.get("container")
        media_file.duration_ms = audio.get("duration_ms")
        media_file.analysis_version = ANALYSIS_VERSION
        record_subtitles(media_file, audio, prepared["external"])
        media_file.last_scanned = datetime.now(timezone.utc).replace(tzinfo=None)
        media_file.last_modified = datetime.fromtimestamp(after.st_mtime)
        overrides, effective = reconcile_tracks(media_file, after, audio.get("audio_tracks", []))
        apply_evaluation(media_file, policy, effective, is_anime)
        await db.flush()
        for track in audio.get("audio_tracks", []):
            db.add(AudioTrack(
                media_file_id=media_file.id, track_index=track.get("index", 0),
                verified_language=overrides.get(track.get("index")),
                is_default=track.get("is_default", False), is_forced=track.get("is_forced", False),
                **{key: track.get(key) for key in ("language", "language_raw", "codec", "channels", "channel_layout", "bitrate", "title")},
            ))
        await db.flush()
        if prepared.get("managed"):
            scan_history.record(db, file_path, None, prior, scan_history.snapshot(media_file))
        return media_file


def _root_identity(root):
    value = os.stat(root)
    if not stat_module.S_ISDIR(value.st_mode):
        raise ValueError(f"Scan location is not a directory: {root}")
    return value.st_dev, value.st_ino


def _missing_paths(rows, roots):
    """Only remove genuinely missing paths; ignored extensions remain indexed."""
    for root, identity in roots.items():
        if _root_identity(root) != identity:
            raise ValueError(f"Location changed or was unmounted during scanning: {root}")
    missing = []
    for row in rows:
        try:
            os.stat(row.file_path)
        except FileNotFoundError:
            missing.append(row.id)
        # Permission and other I/O errors abort cleanup, rather than implying deletion.
    return missing


async def _reconcile_missing_files(db, user_id, discovered, roots):
    if not roots:
        return 0
    scope = or_(*(MediaFile.file_path.startswith(root.rstrip("/\\") + os.sep, autoescape=True) for root in roots))
    rows = (await db.execute(select(MediaFile.id, MediaFile.file_path).where(MediaFile.user_id == user_id, scope))).all()
    missing = await asyncio.to_thread(_missing_paths, [row for row in rows if row.file_path not in discovered], roots)
    absent = set(missing)
    for row in rows:
        if row.id in absent:
            scan_history.record(db, row.file_path, "missing")
    # A disconnected network mount can look exactly like an empty directory.
    # Schedules report missing entries but never prune the catalog unattended.
    execution = current_job.get()
    if execution and execution.scheduled:
        if missing:
            await scan_state_manager.append_warning(user_id,
                f"Kept {len(missing)} missing files. Check the mount before a manual scan.")
        return 0
    if missing:
        pending = set((await db.scalars(select(EditRecord.path).where(
            EditRecord.user_id == user_id, EditRecord.stage.in_(("interrupted", "review", "restoring", "replacing", "writing"))
        ))).all())
        # A completed write may also have left a recoverable original.
        def protected():
            return {r.id for r in rows if r.id in absent
                    and (r.file_path in pending or os.path.lexists(r.file_path + ".bak"))}
        reserved = await asyncio.to_thread(protected)
        if reserved:
            missing = [key for key in missing if key not in reserved]
            await scan_state_manager.append_warning(user_id,
                f"Kept {len(reserved)} missing files with recovery evidence. Check Edit history.")
    for start in range(0, len(missing), 500):
        await db.execute(delete(MediaFile).where(MediaFile.user_id == user_id, MediaFile.id.in_(missing[start:start + 500])))
    await db.execute(delete(Season).where(Season.show_id.in_(select(Show.id).where(Show.user_id == user_id)),
                                         ~select(MediaFile.id).where(MediaFile.season_id == Season.id).exists()))
    await db.execute(delete(Show).where(Show.user_id == user_id,
                                       ~select(MediaFile.id).where(MediaFile.show_id == Show.id).exists(),
                                       ~select(Season.id).where(Season.show_id == Show.id).exists()))
    return len(missing)


async def run_scan(locations, location_media_types, user_id, incremental=True, user_plex_token=None, plex_warning=None):
    """Persist valid files, but reconcile only a complete, uncancelled local scan."""
    await scan_state_manager.update_status(user_id, is_running=True, outcome="running", files_scanned=0,
        files_total=0, files_removed=0, current_file=None, started_at=datetime.now(timezone.utc), finished_at=None,
        errors=[], warnings=[], warning_paths={}, warning_files={}, changes={}, error_count=0, warning_count=0)
    failed = False
    try:
        if plex_warning:
            await scan_state_manager.append_warning(user_id, plex_warning)
        async with async_session_maker() as db:
            settings = await load_user_settings(db, user_id)
            preferences = AudioPreferences(**settings.audio_preferences.model_dump(exclude={"audio_track_keep_languages"}))
            config, revision = await plex_configuration(db, user_id) if user_plex_token else ({}, None)
            scanner = MediaScanner(settings.file_extensions, user_plex_token, preferences, settings.anime_detection, plex_config=config)
            scanner.plex_revision = revision
            scanner.plex_failed = bool(plex_warning)
            scanner.policies = await load_policies(db, user_id, settings)
            configured = (await db.scalars(select(ScanLocation).where(ScanLocation.user_id == user_id, ScanLocation.enabled == True))).all()
            types = {location.path: location.media_type for location in configured}
            types.update(location_media_types)
            await db.rollback()  # No database snapshot during filesystem discovery.
            all_files, roots, complete = set(), {}, True
            for location in locations:
                if await scan_state_manager.is_cancel_requested(user_id):
                    break
                await scan_state_manager.update_status(user_id, current_location=location)
                try:
                    identity = await asyncio.to_thread(_root_identity, location)
                    found = await asyncio.to_thread(scanner.discover_files, location)
                    all_files.update(found)
                    roots[location] = identity
                except Exception as error:
                    complete = False
                    await scan_state_manager.append_error(user_id, f"Cannot fully read {location}: {error}")
            await scan_state_manager.update_status(user_id, files_total=len(all_files))
            if not roots and not await scan_state_manager.is_cancel_requested(user_id):
                raise ValueError("No scan location could be read completely.")
            for index, file_path in enumerate(sorted(all_files)):
                if await scan_state_manager.is_cancel_requested(user_id):
                    break
                # The deepest configured enabled root determines classification,
                # even when the user starts a scan from an overlapping parent.
                candidates = [root for root in types if Path(file_path).is_relative_to(root)]
                base_path = max(candidates, key=lambda root: len(Path(root).parts))
                await scan_state_manager.update_status(user_id, current_location=base_path, current_file=Path(file_path).name)
                result = await scanner.process_file(file_path, base_path, types[base_path], user_id, db, incremental=incremental, managed=True)
                complete = complete and result is not None
                await scan_state_manager.update_status(user_id, files_scanned=index + 1)
            reconciled = complete and len(roots) == len(locations) and not await scan_state_manager.is_cancel_requested(user_id)
            removed = await _reconcile_missing_files(db, user_id, all_files, roots) if reconciled else 0
            # Counts reflect the rows that were actually saved, even after a partial scan.
            current_locations = (await db.scalars(select(ScanLocation).where(ScanLocation.user_id == user_id))).all()
            for location in current_locations:
                location.file_count = await db.scalar(select(func.count(MediaFile.id)).where(MediaFile.user_id == user_id,
                    MediaFile.file_path.startswith(location.path.rstrip("/\\") + os.sep, autoescape=True))) or 0
                if reconciled and location.path in roots:
                    location.last_scanned = datetime.now(timezone.utc).replace(tzinfo=None)
            if reconciled and await scan_state_manager.is_cancel_requested(user_id):
                await db.rollback()
            else:
                await db.commit()
                await scan_state_manager.update_status(user_id, files_removed=removed)
    except asyncio.CancelledError:
        failed = True
        raise
    except Exception as error:
        failed = True
        logger.error("Scan failed for user %s: %s", user_id, error)
        await scan_state_manager.append_error(user_id, f"Scan failed: {error}")
    finally:
        await scan_state_manager.finish_scan(user_id, failed=failed)
