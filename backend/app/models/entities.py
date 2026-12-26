"""SQLAlchemy ORM entity models."""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, BigInteger, Text, Index, UniqueConstraint, CheckConstraint, JSON
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    """Return UTC without an offset for the existing TIMESTAMP columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    """Base class for all models."""

    pass


class User(Base):
    """User account with optional local and Plex credentials."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plex_user_id: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True)
    plex_username: Mapped[str] = mapped_column(String(255), nullable=False)
    plex_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    plex_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    plex_thumb_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, nullable=False
    )
    last_login: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, onupdate=_utcnow, nullable=False
    )

    username: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    password_hash: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)
    auth_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    @property
    def has_local_password(self) -> bool:
        return bool(self.password_hash)

    @property
    def plex_connected(self) -> bool:
        return bool(self.plex_user_id and self.plex_token)

    # Relationships
    preferences: Mapped[list["UserPreference"]] = relationship(
        "UserPreference", back_populates="user", cascade="all, delete-orphan"
    )
    shows: Mapped[list["Show"]] = relationship(
        "Show", back_populates="user", cascade="all, delete-orphan"
    )
    media_files: Mapped[list["MediaFile"]] = relationship(
        "MediaFile", back_populates="user", cascade="all, delete-orphan"
    )
    scan_locations: Mapped[list["ScanLocation"]] = relationship(
        "ScanLocation", back_populates="user", cascade="all, delete-orphan"
    )


class InstanceSettings(Base):
    """One authentication policy and public-mode owner per installation."""
    __tablename__ = "instance_settings"
    __table_args__ = (CheckConstraint("id = 1", name="ck_instance_singleton"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    auth_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", nullable=False)


class UserPreference(Base):
    """User preferences key-value store."""

    __tablename__ = "user_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(255), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="preferences")


class Show(Base):
    """Media title model (movie, TV show, or anime)."""

    __tablename__ = "shows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    base_media_type: Mapped[str] = mapped_column(String(20), default="tv", nullable=False)
    media_type: Mapped[str] = mapped_column(
        String(20), default="tv", nullable=False
    )  # tv, movie, anime
    plex_server_id: Mapped[Optional[str]] = mapped_column(String(128))
    plex_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    plex_rating_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    is_anime: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    anime_source: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )  # plex_genre, folder, manual
    thumb_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, onupdate=_utcnow, nullable=False
    )

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="shows")
    seasons: Mapped[list["Season"]] = relationship(
        "Season", back_populates="show", cascade="all, delete-orphan"
    )
    media_files: Mapped[list["MediaFile"]] = relationship(
        "MediaFile",
        back_populates="show",
        foreign_keys="MediaFile.show_id",
        cascade="all, delete-orphan",
    )


class Season(Base):
    """TV season model."""

    __tablename__ = "seasons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    show_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("shows.id", ondelete="CASCADE"), nullable=False
    )
    season_number: Mapped[int] = mapped_column(Integer, nullable=False)
    plex_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    plex_rating_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Relationships
    show: Mapped["Show"] = relationship("Show", back_populates="seasons")
    media_files: Mapped[list["MediaFile"]] = relationship(
        "MediaFile", back_populates="season", cascade="all, delete-orphan"
    )


class MediaFile(Base):
    """Media file model."""

    __tablename__ = "media_files"
    __table_args__ = (
        UniqueConstraint("user_id", "file_path", name="uq_media_files_user_path"),
        Index("ix_files_storage", "user_id", "file_size", "content_sha256"),
        Index("ix_files_owner_show", "user_id", "show_id"),
        Index("ix_files_season", "season_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    show_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("shows.id", ondelete="SET NULL"), nullable=True
    )
    season_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("seasons.id", ondelete="SET NULL"), nullable=True
    )
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    episode_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    episode_end: Mapped[Optional[int]] = mapped_column(Integer)
    episode_source: Mapped[Optional[str]] = mapped_column(String(16))
    episode_review: Mapped[Optional[str]] = mapped_column(String(255))
    episode_title: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    container_format: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    duration_ms: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    last_scanned: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, nullable=False
    )
    last_modified: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    has_issues: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    issue_details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    issue_evaluation_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    dub_status: Mapped[Optional[str]] = mapped_column(String(16))
    plex_match: Mapped[Optional[dict]] = mapped_column(JSON(none_as_null=True))
    content_sha256: Mapped[Optional[str]] = mapped_column(String(64))
    hash_identity: Mapped[Optional[list]] = mapped_column(JSON(none_as_null=True))
    source_identity: Mapped[Optional[list]] = mapped_column(JSON(none_as_null=True))
    language_reviews: Mapped[Optional[list[dict]]] = mapped_column(JSON(none_as_null=True))
    profile_snapshot: Mapped[Optional[dict]] = mapped_column(JSON(none_as_null=True))
    legacy_rule: Mapped[Optional[dict]] = mapped_column(JSON(none_as_null=True))
    information: Mapped[Optional[list]] = mapped_column(JSON(none_as_null=True))
    subtitle_tracks: Mapped[Optional[list[dict]]] = mapped_column(JSON(none_as_null=True))
    english_subtitles: Mapped[Optional[str]] = mapped_column(String(16))
    external_subtitles: Mapped[Optional[str]] = mapped_column(String(16))
    analysis_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    issue_policy_revision: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    language_review_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="media_files")
    show: Mapped[Optional["Show"]] = relationship(
        "Show", back_populates="media_files", foreign_keys=[show_id]
    )
    season: Mapped[Optional["Season"]] = relationship(
        "Season", back_populates="media_files"
    )
    audio_tracks: Mapped[list["AudioTrack"]] = relationship(
        "AudioTrack", back_populates="media_file", cascade="all, delete-orphan"
    )
    issue_records: Mapped[list["MediaIssue"]] = relationship(
        "MediaIssue", cascade="all, delete-orphan", lazy="selectin", order_by="MediaIssue.code"
    )

    coverage: Mapped[list["MediaCoverage"]] = relationship(
        "MediaCoverage", cascade="all, delete-orphan", lazy="selectin",
        order_by="(MediaCoverage.kind, MediaCoverage.language)"
    )


class MediaCoverage(Base):
    """One status per selected language, separate from review failures."""

    __tablename__ = "media_coverage"
    __table_args__ = (Index("ix_coverage_lookup", "kind", "language", "status", "media_file_id"),)
    media_file_id: Mapped[int] = mapped_column(ForeignKey("media_files.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), primary_key=True)
    language: Mapped[str] = mapped_column(String(8), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)

    def public(self):
        return {"kind": self.kind, "language": self.language, "status": self.status}


class MediaIssue(Base):
    """Stable issue codes and evidence, independent of display wording."""

    __tablename__ = "media_issues"
    __table_args__ = (Index("ix_media_issues_code_file", "code", "media_file_id"),)
    media_file_id: Mapped[int] = mapped_column(ForeignKey("media_files.id", ondelete="CASCADE"), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class AudioTrack(Base):
    """Audio track model."""

    __tablename__ = "audio_tracks"
    __table_args__ = (Index("ix_audio_file_track", "media_file_id", "track_index"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    media_file_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("media_files.id", ondelete="CASCADE"), nullable=False
    )
    track_index: Mapped[int] = mapped_column(Integer, nullable=False)
    language: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )  # Normalized to ISO 639-1
    verified_language: Mapped[Optional[str]] = mapped_column(String(16))
    language_raw: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True
    )  # Original from file
    codec: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    channels: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    channel_layout: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    bitrate: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_forced: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Relationships
    media_file: Mapped["MediaFile"] = relationship(
        "MediaFile", back_populates="audio_tracks"
    )


class ScanLocation(Base):
    """Scan location configuration."""

    __tablename__ = "scan_locations"
    __table_args__ = (Index("uq_scan_locations_user_path", "user_id", "path", unique=True),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(
        String(20), default="tv", nullable=False
    )  # tv, movie, anime
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_scanned: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    file_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=_utcnow, nullable=False
    )

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="scan_locations")


class Job(Base):
    """Durable work queue. Payloads contain IDs/options, never credentials."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_user_status_id", "user_id", "status", "id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    # A unique nullable reservation prevents duplicate library scans, including queued scans.
    active_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    progress: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    result: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    @property
    def target_file_id(self) -> Optional[int]:
        return self.payload.get("file_id")

    @property
    def target_show_id(self) -> Optional[int]:
        return self.payload.get("show_id")


class RevokedSession(Base):
    __tablename__ = "revoked_sessions"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires: Mapped[int] = mapped_column(BigInteger, index=True)


class EditRecord(Base):
    """Independent of job pruning and catalog rescans."""
    __tablename__ = "edit_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(32))
    stage: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[dict] = mapped_column(JSON)
    past_jobs: Mapped[Optional[list]] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ReviewProfile(Base):
    __tablename__ = "review_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    rules: Mapped[dict] = mapped_column(JSON)


class ProfileAssignment(Base):
    __tablename__ = "profile_assignments"
    __table_args__ = (CheckConstraint(
        "(show_id IS NULL AND location_id IS NOT NULL) OR (show_id IS NOT NULL AND location_id IS NULL)",
        name="ck_profile_one_target"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("review_profiles.id", ondelete="CASCADE"), index=True)
    show_id: Mapped[Optional[int]] = mapped_column(ForeignKey("shows.id", ondelete="CASCADE"), unique=True)
    location_id: Mapped[Optional[int]] = mapped_column(ForeignKey("scan_locations.id", ondelete="CASCADE"), unique=True)


class ScanOutcome(Base):
    """Per-path evidence survives catalog reconciliation, scoped through the owning job."""
    __tablename__ = "scan_outcomes"
    __table_args__ = (Index("ix_scan_outcomes_job_state_id", "job_id", "state", "id"),
                      Index("ix_scan_outcomes_job_id", "job_id", "id"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16))
    new_issues: Mapped[list] = mapped_column(JSON, default=list)
    resolved: Mapped[list] = mapped_column(JSON, default=list)
    new_count: Mapped[int] = mapped_column(Integer, default=0)
    resolved_count: Mapped[int] = mapped_column(Integer, default=0)
    dub_arrived: Mapped[bool] = mapped_column(Boolean, default=False)
    audio_added: Mapped[Optional[dict]] = mapped_column(JSON(none_as_null=True))


class ManagerConnection(Base):
    __tablename__ = "manager_connections"
    __table_args__ = (UniqueConstraint("user_id", "service", "location_id", name="uq_manager_folder"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    service: Mapped[str] = mapped_column(String(8))
    # Null for legacy environment-bound connections.
    server_url: Mapped[Optional[str]] = mapped_column(Text)
    server_name: Mapped[Optional[str]] = mapped_column(String(80))
    allow_requests: Mapped[Optional[bool]] = mapped_column(Boolean)
    endpoint_digest: Mapped[str] = mapped_column(String(64))
    credential: Mapped[str] = mapped_column(Text)
    root: Mapped[str] = mapped_column(Text)
    location_id: Mapped[int] = mapped_column(ForeignKey("scan_locations.id", ondelete="CASCADE"))


class ManagedTitle(Base):
    __tablename__ = "managed_titles"
    show_id: Mapped[int] = mapped_column(ForeignKey("shows.id", ondelete="CASCADE"), primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("manager_connections.id", ondelete="CASCADE"), index=True)
    remote_id: Mapped[int] = mapped_column(Integer)
    external_id: Mapped[Optional[int]] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON)
    refreshed: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class ScanSchedule(Base):
    __tablename__ = "scan_schedules"
    location_id: Mapped[int] = mapped_column(ForeignKey("scan_locations.id", ondelete="CASCADE"), primary_key=True)
    interval_hours: Mapped[int] = mapped_column(Integer)
    incremental: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run: Mapped[datetime] = mapped_column(DateTime, index=True)


class ScanAlert(Base):
    __tablename__ = "scan_alerts"
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    channel: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    due: Mapped[datetime] = mapped_column(DateTime, index=True)


class BackupPlan(Base):
    """The entire database has one backup schedule, controlled by its owner."""
    __tablename__ = "backup_plan"
    __table_args__ = (CheckConstraint("id = 1", name="ck_backup_singleton"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    interval_days: Mapped[Optional[int]] = mapped_column(Integer)
    retention: Mapped[int] = mapped_column(Integer, default=7)
    next_run: Mapped[Optional[datetime]] = mapped_column(DateTime)


class CatalogBackup(Base):
    """Only verified, registered snapshots qualify for automatic retention."""
    __tablename__ = "catalog_backups"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(128), unique=True)
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ReplacementPlan(Base):
    __tablename__ = "replacement_plans"
    connection_id: Mapped[int] = mapped_column(ForeignKey("manager_connections.id", ondelete="CASCADE"), primary_key=True)
    generation: Mapped[str] = mapped_column(String(32))
    folder: Mapped[str] = mapped_column(Text)
    include_dubs: Mapped[bool] = mapped_column(Boolean)
    after_id: Mapped[int] = mapped_column(Integer, default=0)
    next_run: Mapped[datetime] = mapped_column(DateTime, index=True)


class ReplacementAttempt(Base):
    """Survives job pruning and rescans. A lost POST response is never blindly replayed."""
    __tablename__ = "replacement_attempts"
    connection_id: Mapped[int] = mapped_column(ForeignKey("manager_connections.id", ondelete="CASCADE"), primary_key=True)
    file_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[dict] = mapped_column(JSON)
    target: Mapped[Optional[dict]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24))
    searches: Mapped[int] = mapped_column(Integer)
    due: Mapped[datetime] = mapped_column(DateTime, index=True)
    expires: Mapped[datetime] = mapped_column(DateTime)
