"""A single, validated set of filters for review, streaming and batch selection."""

import os
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import select, and_, func, or_

from app.core.analyzer import normalize_language
from app.core.issue_filters import NEEDS_REVIEW, SCAN_FAILED, issue_predicate
from app.models.entities import AudioTrack, MediaFile, Show, Season, ScanLocation, MediaCoverage
from app.models.schemas import IssueCategory


AnimeFilter = Literal["dub_missing", "dub_available", "dub_unknown", "sub_missing", "sub_unknown", "sub_unchecked"]
SUB_UNCHECKED = or_(MediaFile.subtitle_tracks.is_(None), MediaFile.english_subtitles.is_(None))
ANIME_FILTERS = {
    "dub_missing": MediaFile.dub_status == "missing",
    "dub_available": MediaFile.dub_status == "available",
    "dub_unknown": or_(MediaFile.dub_status.is_(None), MediaFile.dub_status == "unknown"),
    "sub_missing": and_(~SUB_UNCHECKED, MediaFile.english_subtitles == "missing"),
    "sub_unknown": and_(~SUB_UNCHECKED, MediaFile.english_subtitles == "unknown"),
    "sub_unchecked": SUB_UNCHECKED,
}

ANIME_FILTERS = {key: and_(~SCAN_FAILED, expr) for key, expr in ANIME_FILTERS.items()}


class FileCriteria(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    has_issues: bool | None = None
    show_id: PositiveInt | None = None
    season_id: PositiveInt | None = None
    search: str | None = Field(None, max_length=512)
    issue_category: IssueCategory | None = None
    media_type: Literal["tv", "movie", "anime"] | None = None
    file_id: PositiveInt | None = None
    anime_filter: AnimeFilter | None = None
    coverage_kind: Literal["follow", "audio", "subtitle", "optional_sub"] | None = None
    coverage_language: str | None = Field(None, pattern="^[a-z]{2}$")
    coverage_status: Literal["available", "missing", "unknown", "unchecked"] | None = None
    information: bool | None = None
    location_id: PositiveInt | None = None
    language: str | None = Field(None, min_length=1, max_length=50)
    codec: str | None = Field(None, min_length=1, max_length=50)
    channels: int | None = Field(None, ge=1, le=256)
    default_status: Literal["default", "other", "none", "multiple"] | None = None
    sort: Literal["path", "filename", "size", "scanned", "modified", "issues"] = "path"
    direction: Literal["asc", "desc"] = "asc"

    def predicates(self, uid):
        filters = [MediaFile.user_id == uid]
        if self.has_issues is not None:
            filters.append(NEEDS_REVIEW == self.has_issues)
        if self.show_id:
            filters.append(or_(
                MediaFile.season.has(and_(Season.show_id == self.show_id, Season.show.has(Show.user_id == uid))),
                MediaFile.show.has(and_(Show.id == self.show_id, Show.user_id == uid)),
            ))
        if self.season_id:
            filters.append(MediaFile.season.has(and_(Season.id == self.season_id, Season.show.has(Show.user_id == uid))))
        if self.search:
            filters.append(MediaFile.filename.icontains(self.search, autoescape=True))
        if self.issue_category:
            filters.append(issue_predicate(self.issue_category))
        if self.media_type:
            filters.append(MediaFile.show.has(and_(Show.user_id == uid, Show.media_type == self.media_type)))
        if self.anime_filter:
            filters.extend((MediaFile.show.has(and_(Show.user_id == uid, Show.is_anime.is_(True))),
                            ANIME_FILTERS[self.anime_filter]))
        if self.coverage_kind or self.coverage_language or self.coverage_status:
            coverage = []
            if self.coverage_kind:
                coverage.append(MediaCoverage.kind == self.coverage_kind)
            if self.coverage_language:
                coverage.append(MediaCoverage.language == self.coverage_language)
            if self.coverage_status:
                coverage.append(MediaCoverage.status == self.coverage_status)
            filters.extend((~SCAN_FAILED, MediaFile.coverage.any(and_(*coverage))))
        if self.information is not None:
            filters.extend((~SCAN_FAILED, MediaFile.information.is_not(None) if self.information
                            else MediaFile.information.is_(None)))
        if self.file_id:
            filters.append(MediaFile.id == self.file_id)
        if self.location_id:
            prefix = ScanLocation.path + os.sep
            filters.append(select(ScanLocation.id).where(
                ScanLocation.user_id == uid, ScanLocation.id == self.location_id,
                func.substr(MediaFile.file_path, 1, func.length(prefix)) == prefix,
            ).exists())
        # All track-specific constraints must describe the same track.
        tracks = []
        if self.language:
            language = normalize_language(self.language) or self.language.lower()
            effective = func.coalesce(AudioTrack.verified_language, AudioTrack.language)
            tracks.append(or_(effective.is_(None), func.lower(effective) == "und")
                          if language == "und" else func.lower(effective) == language)
        if self.codec:
            tracks.append(func.lower(AudioTrack.codec) == self.codec.lower())
        if self.channels:
            tracks.append(AudioTrack.channels == self.channels)
        if self.default_status in ("default", "other"):
            tracks.append(AudioTrack.is_default == (self.default_status == "default"))
        if tracks:
            filters.append(MediaFile.audio_tracks.any(and_(*tracks)))
        if self.default_status in ("none", "multiple"):
            count = select(func.count()).select_from(AudioTrack).where(
                AudioTrack.media_file_id == MediaFile.id, AudioTrack.is_default.is_(True)
            ).scalar_subquery()
            filters.append(count == 0 if self.default_status == "none" else count > 1)
        return filters

    def order(self):
        column = {"path": MediaFile.file_path, "filename": MediaFile.filename, "size": MediaFile.file_size,
                  "modified": MediaFile.last_modified, "scanned": MediaFile.last_scanned,
                  "issues": NEEDS_REVIEW}[self.sort]
        return (column.desc() if self.direction == "desc" else column.asc(), MediaFile.id)


class FilePage(FileCriteria):
    page: PositiveInt = 1
    page_size: int = Field(50, ge=1, le=100)


class FileExport(FileCriteria):
    format: Literal["csv", "json"] = "csv"


class SavedView(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=64)
    filters: FileCriteria
