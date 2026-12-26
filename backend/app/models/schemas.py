"""Pydantic schemas for API request/response models."""

from datetime import datetime
from enum import Enum
from pathlib import Path
import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.viewing import ViewingRules


MEDIA_ROOT = Path("/media").resolve()


class ScanMediaType(str, Enum):
    """Allowed scan media types."""

    TV = "tv"
    MOVIE = "movie"
    ANIME = "anime"


def validate_media_root_path(path: str) -> str:
    """Validate a normalized absolute path that must stay under /media."""
    try:
        resolved = Path(path).resolve()
    except (TypeError, ValueError, OSError) as exc:
        raise ValueError("Path is invalid. Provide an absolute, normalized path under /media.") from exc

    if not resolved.is_absolute():
        raise ValueError("Path must be absolute and under /media.")

    try:
        resolved.relative_to(MEDIA_ROOT)
    except ValueError as exc:
        raise ValueError("Path must be under /media.") from exc

    normalized = str(resolved)
    if path != normalized:
        raise ValueError(f"Path must be normalized. Use '{normalized}'.")

    return normalized


# ============== Auth Schemas ==============


class AuthModeUpdate(BaseModel):
    mode: Literal["none", "login"]
    username: Optional[str] = Field(default=None, min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: Optional[str] = Field(default=None, min_length=12, max_length=128)


class PasswordLogin(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class AccountUpdate(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    current_password: str = Field(default="", max_length=128)
    new_password: Optional[str] = Field(default=None, min_length=12, max_length=128)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value):
        return value.lower()


class PlexPinResponse(BaseModel):
    """Response when initiating Plex OAuth."""

    pin_id: int
    pin_code: str
    auth_url: str


class TokenResponse(BaseModel):
    """JWT token response."""

    access_token: str
    token_type: str = "bearer"


class UserResponse(BaseModel):
    """User information response."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    plex_username: str
    username: Optional[str] = None
    must_change_password: bool = False
    has_local_password: bool = False
    plex_connected: bool = False
    plex_email: Optional[str] = None
    plex_thumb_url: Optional[str] = None
    created_at: datetime
    last_login: datetime


# ============== Scan Location Schemas ==============


class ScanLocationCreate(BaseModel):
    """Create a new scan location."""

    path: str
    label: str = Field(min_length=1, max_length=255, pattern=r"\S")
    media_type: ScanMediaType = ScanMediaType.TV
    enabled: bool = True

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        """Require normalized scan locations under /media."""
        return validate_media_root_path(value)


class ScanLocationUpdate(BaseModel):
    """Update an existing scan location."""

    label: Optional[str] = Field(None, min_length=1, max_length=255, pattern=r"\S")
    media_type: Optional[ScanMediaType] = None
    enabled: Optional[bool] = None


class ScanLocationResponse(BaseModel):
    """Scan location response."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    path: str
    label: str
    media_type: str
    enabled: bool
    last_scanned: Optional[datetime] = None
    file_count: int
    created_at: datetime


class DirectoryEntry(BaseModel):
    """A directory entry for browsing."""

    name: str
    path: str


class DirectoryBrowseResponse(BaseModel):
    """Response from directory browse endpoint."""

    current_path: str
    directories: list[DirectoryEntry]


# ============== Scan Schemas ==============


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    target_file_id: Optional[int] = None
    target_show_id: Optional[int] = None
    target_name: str | None = None
    target_title: str | None = None
    edit_ids: list[int] = Field(default_factory=list)
    stage: str | None = None
    warning_files: dict[int, int] = Field(default_factory=dict)
    status: str
    progress: dict
    result: dict
    error: Optional[str] = None
    cancel_requested: bool
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class JobListResponse(BaseModel):
    items: list[JobResponse]
    total: int
    latest_finished_at: Optional[datetime] = None


class EvaluationStatus(BaseModel):
    policy_revision: str
    files_total: int
    files_current: int
    files_pending: int
    files_needing_scan: int
    latest_job: Optional[JobResponse] = None


class ScanStatus(BaseModel):
    """Current scan status."""

    is_running: bool
    job_id: Optional[int] = None
    job_status: Optional[str] = None
    cancel_requested: bool = False
    current_location: Optional[str] = None
    files_scanned: int = 0
    files_total: int = 0
    current_file: Optional[str] = None
    started_at: Optional[datetime] = None
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error_count: int = 0
    warning_count: int = 0
    warning_paths: dict[int, str] = Field(default_factory=dict)
    warning_files: dict[int, int] = Field(default_factory=dict)
    changes: dict = Field(default_factory=dict)
    files_removed: int = 0
    finished_at: Optional[datetime] = None
    outcome: Literal["idle", "running", "completed", "completed_with_warnings", "completed_with_errors", "cancelled", "failed"] = "idle"


class ScanStartRequest(BaseModel):
    """Request to start a scan."""

    location_ids: Optional[list[int]] = None  # None = scan all enabled locations
    incremental: bool = True  # Only scan new/modified files


# ============== Audio Track Schemas ==============


class AudioTrackResponse(BaseModel):
    """Audio track information."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    track_index: int
    language: Optional[str] = None
    measured_language: Optional[str] = None
    verified_language: Optional[str] = None
    estimated_bytes: Optional[int] = None
    language_raw: Optional[str] = None
    codec: Optional[str] = None
    channels: Optional[int] = None
    channel_layout: Optional[str] = None
    bitrate: Optional[int] = None
    is_default: bool
    is_forced: bool
    title: Optional[str] = None
    role: Literal["main", "commentary", "audio_description", "music"] = "main"


# ============== Media File Schemas ==============


class MediaEditCapabilities(BaseModel):
    """Available file edits and actionable reasons when disabled."""

    set_default_audio: bool
    remove_audio_tracks: bool
    default_audio_reason: Optional[str] = None
    track_removal_reason: Optional[str] = None


class IssueResponse(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    message: str
    details: dict = Field(default_factory=dict)


class SubtitleTrack(BaseModel):
    source: Literal["embedded", "external"]
    track_index: int | None = None
    filename: str | None = None
    language: str | None = None
    language_raw: str | None = None
    title: str | None = None
    format: str | None = None
    is_default: bool
    is_forced: bool
    is_sdh: bool
    dialogue: bool
    dialogue_uncertain: bool = False


class MediaFileResponse(BaseModel):
    """Media file information."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    file_path: str
    filename: str
    episode_number: Optional[int] = None
    episode_end: Optional[int] = None
    episode_source: Optional[str] = None
    episode_review: Optional[str] = None
    episode_title: Optional[str] = None
    file_size: int
    container_format: Optional[str] = None
    duration_ms: Optional[int] = None
    last_scanned: datetime
    has_issues: bool
    issue_details: Optional[str] = None
    issues: list[IssueResponse] = Field(default_factory=list)
    issue_evaluation_version: Optional[int] = None
    dub_status: Optional[str] = None
    plex_match: Optional[dict] = None
    language_reviews: list[dict] = Field(default_factory=list)
    profile_snapshot: dict | None = None
    evaluated_rule: dict | None = None
    next_rule: dict | None = None
    rule_status: Literal["current", "pending", "needs_scan"] | None = None
    coverage: list[dict] = Field(default_factory=list)
    information: list[dict] = Field(default_factory=list)
    subtitle_tracks: list[SubtitleTrack] | None = None
    english_subtitles: Optional[str] = None
    analysis_version: Optional[int] = None
    issue_policy_revision: Optional[str] = None
    language_review_note: Optional[str] = None
    audio_tracks: list[AudioTrackResponse] = []
    edit_capabilities: Optional[MediaEditCapabilities] = None


class MediaFileListResponse(BaseModel):
    """Paginated media file list."""

    items: list[MediaFileResponse]
    total: int
    page: int
    page_size: int
    pages: int


# ============== Season Schemas ==============


class SeasonResponse(BaseModel):
    """Season information."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    season_number: int
    episode_count: int = 0
    issues_count: int = 0


class SeasonDetailResponse(SeasonResponse):
    """Season with episodes."""

    media_files: list[MediaFileResponse] = []


# ============== Show Schemas ==============


class ShowResponse(BaseModel):
    """Show information."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    media_type: str = "tv"
    base_media_type: str = "tv"
    is_anime: bool
    anime_source: Optional[str] = None
    thumb_url: Optional[str] = None
    season_count: int = 0
    episode_count: int = 0
    file_count: int = 0
    issues_count: int = 0
    created_at: datetime
    updated_at: datetime


class ShowDetailResponse(ShowResponse):
    """Show with seasons and direct files (for movies)."""

    seasons: list[SeasonResponse] = []
    media_files: list[MediaFileResponse] = []


class ShowUpdate(BaseModel):
    """Update show properties."""

    media_type: Optional[ScanMediaType] = None
    is_anime: Optional[bool] = None
    anime_source: Optional[Literal["manual"]] = None

    @model_validator(mode="after")
    def consistent_classification(self):
        if self.media_type is not None and self.is_anime is not None:
            if self.is_anime != (self.media_type == ScanMediaType.ANIME):
                raise ValueError("media_type and is_anime describe conflicting classifications")
        return self


class ShowListResponse(BaseModel):
    """Paginated show list."""

    items: list[ShowResponse]
    total: int
    page: int
    page_size: int
    pages: int


# ============== Settings Schemas ==============


class AudioPreferences(BaseModel):
    """User audio preference rules."""

    require_english_non_anime: bool = True
    require_japanese_anime: bool = True
    require_dual_audio_anime: bool = True
    require_english_subtitles_anime: bool = False
    check_default_track: bool = True
    preferred_codecs: list[str] = []  # Empty = no preference
    auto_fix_english_default_non_anime: bool = False
    audio_track_keep_languages: list[str] = ["en", "und"]


class AnimeDetectionSettings(BaseModel):
    """Anime detection configuration."""

    use_plex_genres: bool = True
    anime_genres: list[str] = ["anime", "アニメ"]
    anime_folder_keywords: list[str] = ["anime"]

    @field_validator("anime_folder_keywords", "anime_genres")
    @classmethod
    def normalize_keywords(cls, keywords):
        return list(dict.fromkeys(keyword.strip().casefold() for keyword in keywords if keyword.strip()))


def normalize_file_extensions(extensions):
    if not isinstance(extensions, list) or not extensions:
        raise ValueError("Choose at least one file extension")
    normalized = []
    for extension in extensions:
        if not isinstance(extension, str):
            raise ValueError("File extensions must be text")
        extension = "." + extension.strip().lower().lstrip(".")
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", extension):
            raise ValueError("Use file extensions such as .mkv or .mp4, without paths or wildcards")
        if extension not in normalized:
            normalized.append(extension)
    return normalized


class UserSettingsResponse(BaseModel):
    """User settings response."""

    audio_preferences: AudioPreferences
    viewing_rules: ViewingRules | None = None
    setup_complete: bool = False
    anime_detection: AnimeDetectionSettings
    file_extensions: list[str] = [".mkv", ".mp4", ".avi", ".m4v"]

    _normalize_extensions = field_validator("file_extensions")(normalize_file_extensions)


class UserSettingsUpdate(BaseModel):
    """Update user settings."""

    audio_preferences: Optional[AudioPreferences] = None
    anime_detection: Optional[AnimeDetectionSettings] = None
    file_extensions: Optional[list[str]] = None

    @field_validator("file_extensions")
    @classmethod
    def validate_extensions(cls, extensions):
        return normalize_file_extensions(extensions) if extensions is not None else None


IssueCategory = Literal["scan_failed", "missing_required_audio", "preferred_not_default", "missing_english", "missing_japanese", "missing_dual_audio", "unknown_language", "preferred_codec", "quality", "supplemental", "dialogue_subtitles"]


class LanguageReviewRequest(BaseModel):
    note: str = Field(max_length=2000)


class UpdateDefaultAudioRequest(BaseModel):
    """Select an exact reviewed track, or a suitable main track by language."""

    language: Optional[str] = Field(default=None, min_length=2, max_length=10)
    track_index: Optional[int] = Field(default=None, ge=0)
    expected_last_scanned: Optional[datetime] = None

    @model_validator(mode="after")
    def one_selection(self):
        if (self.language is None) == (self.track_index is None):
            raise ValueError("Select either a language or an exact track index")
        return self


class UpdateDefaultAudioResponse(BaseModel):
    """Response after applying a default audio update."""

    backup_path: Optional[str] = None

    message: str
    media_file: MediaFileResponse


class AudioTrackRemovalRequest(BaseModel):
    """Request to remove unwanted audio tracks from an MKV file."""

    default_track_index: int | None = None
    write_languages: dict[int, str] = Field(default_factory=dict)
    keep_track_indices: Optional[list[int]] = None
    keep_languages: Optional[list[str]] = None
    keep_backup: bool = True
    expected_last_scanned: Optional[datetime] = None
    acknowledge_policy_warnings: bool = False
    expected_policy_revision: Optional[str] = None


class AudioTrackRemovalPlan(BaseModel):
    """Default selection computed from the user's saved policy."""

    file_id: int
    last_scanned: datetime
    keep_track_indices: list[int]
    required_languages: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    policy_revision: str


class AudioTrackRemovalResponse(BaseModel):
    """Response after removing unwanted audio tracks from an MKV file."""

    message: str
    kept_track_indices: list[int]
    removed_track_indices: list[int]
    backup_path: Optional[str] = None
    media_file: MediaFileResponse


class BulkRescanResponse(BaseModel):
    """Response after bulk rescanning files."""

    message: str
    files_rescanned: int


# ============== Stats Schemas ==============


class DashboardStats(BaseModel):
    coverage: list[dict] = Field(default_factory=list)
    review_counts: dict[str, int] = Field(default_factory=dict)
    anime_counts: dict[str, int] = Field(default_factory=dict)
    """Dashboard statistics."""

    total_titles: int
    total_files: int
    total_files_with_issues: int
    movie_count: int
    tv_count: int
    anime_count: int
    missing_english_count: int
    missing_japanese_count: int
    missing_dual_audio_count: int
    missing_english_movies_count: int
    missing_english_tv_count: int
    missing_english_anime_count: int
    missing_japanese_movies_count: int
    missing_japanese_tv_count: int
    missing_japanese_anime_count: int
    missing_dual_audio_movies_count: int
    missing_dual_audio_tv_count: int
    missing_dual_audio_anime_count: int
    preferred_not_default_count: int = 0
    preferred_not_default_movies_count: int = 0
    preferred_not_default_tv_count: int = 0
    preferred_not_default_anime_count: int = 0
    last_scan: Optional[datetime] = None
