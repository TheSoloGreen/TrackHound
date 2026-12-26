"""Export service for generating CSV and JSON reports."""

import csv
import json
import io
from typing import Any
from app.core.issue_catalog import legacy_issues
from app.core.analyzer import FAILED_ANALYSIS
from app.core.issue_filters import SCAN_MESSAGE, failed_issue
from app.core.audio_roles import audio_role
from app.core.verification import public_reviews

EXPORT_BATCH = 128
FILE_COLUMNS = (
    "id", "filename", "file_path", "episode_number", "episode_end", "episode_source", "episode_review", "episode_title",
    "file_size_mb", "container", "audio_track_count", "audio_languages",
    "audio_codecs", "has_issues", "issue_details", "issue_codes",
    "show_id", "title", "media_type", "season", "plex_rating_key",
    "last_scanned", "language_review_note", "dub_status", "english_subtitles",
    "audio_tracks", "subtitle_tracks", "profile_snapshot", "language_reviews", "issues", "coverage", "information", "evaluated_rule",
)


def spreadsheet_cell(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, default=str, ensure_ascii=False)
    if isinstance(value, str) and (value.startswith(("\t", "\r", "\n"))
                                  or value.lstrip(" \t\r\n\ufeff").startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))):
        return "'" + value
    return value


async def stream_files(db, query, format):
    """Use a server-side cursor and batched eager loading. No unbounded ORM list."""
    result = await db.stream_scalars(query.execution_options(yield_per=EXPORT_BATCH))
    first = True
    try:
        if format == "json":
            yield "["
        else:
            yield Exporter.to_csv([], FILE_COLUMNS)
        async for batch in result.partitions(EXPORT_BATCH):
            records = Exporter.media_files_to_export_format(batch)
            if format == "json":
                yield ("" if first else ",") + ",".join(json.dumps(r, default=str) for r in records)
            else:
                yield Exporter.to_csv(records, FILE_COLUMNS, header=False)
            first = False
        if format == "json":
            yield "]"
    finally:
        await result.close()



class Exporter:
    """Service for exporting media data to various formats."""

    @staticmethod
    def to_csv(data: list[dict], columns=None, *, header=True) -> str:
        """
        Export data to CSV format.
        
        Args:
            data: List of dictionaries to export
            columns: Optional list of column names to include (default: all keys)
        
        Returns:
            CSV string
        """
        if not data and columns is None:
            return ""
        
        # Determine columns
        if columns is None:
            columns = list(data[0].keys())
        
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction='ignore')
        if header:
            writer.writeheader()
        for record in data:
            writer.writerow({key: spreadsheet_cell(record.get(key)) for key in columns})
        
        return output.getvalue()

    @staticmethod
    def to_json(data: list[dict], pretty: bool = True) -> str:
        """
        Export data to JSON format.
        
        Args:
            data: List of dictionaries to export
            pretty: Whether to format with indentation
        
        Returns:
            JSON string
        """
        if pretty:
            return json.dumps(data, indent=2, default=str)
        return json.dumps(data, default=str)

    @staticmethod
    def media_files_to_export_format(media_files: list[Any]) -> list[dict]:
        """
        Convert media file objects to export-friendly dictionaries.
        
        Args:
            media_files: List of MediaFile ORM objects or response models
        
        Returns:
            List of flat dictionaries suitable for export
        """
        result = []
        
        for mf in media_files:
            # Handle both ORM objects and Pydantic models
            if hasattr(mf, '__dict__'):
                data = {
                    "id": getattr(mf, 'id', None),
                    "file_path": getattr(mf, 'file_path', None),
                    "filename": getattr(mf, 'filename', None),
                    "episode_number": getattr(mf, 'episode_number', None),
                    "episode_end": getattr(mf, "episode_end", None),
                    "episode_source": getattr(mf, "episode_source", None),
                    "episode_review": getattr(mf, "episode_review", None),
                    "episode_title": getattr(mf, 'episode_title', None),
                    "file_size_mb": round((getattr(mf, 'file_size', None) or 0) / (1024 * 1024), 2),
                    "container": getattr(mf, 'container_format', None),
                    "has_issues": getattr(mf, 'has_issues', False),
                    "issue_details": getattr(mf, 'issue_details', None),
                }
                records = getattr(mf, "issue_records", None) or getattr(mf, "issues", [])
                issues = ([{"code": issue.code, "severity": issue.severity, "message": issue.message, "details": issue.details}
                           for issue in records] if getattr(mf, "issue_evaluation_version", None) is not None else
                          [issue.to_dict() for issue in legacy_issues(data["issue_details"], data["has_issues"])])
                if getattr(mf, "analysis_version", None) == FAILED_ANALYSIS:
                    data.update(has_issues=True, issue_details=SCAN_MESSAGE)
                    issues = [failed_issue()]
                data["issues"] = issues
                data["issue_codes"] = ", ".join(issue["code"] for issue in issues)
                
                show = vars(mf).get("show")
                season = vars(mf).get("season")
                data.update(
                    show_id=getattr(show, "id", None),
                    title=getattr(show, "title", None),
                    media_type=getattr(show, "media_type", None),
                    plex_rating_key=getattr(show, "plex_rating_key", None),
                    season=getattr(season, "season_number", None),
                    last_scanned=getattr(mf, "last_scanned", None),
                    language_review_note=getattr(mf, "language_review_note", None),
                    dub_status=getattr(mf, "dub_status", None),
                    language_reviews=public_reviews(mf),
                    profile_snapshot=getattr(mf, "profile_snapshot", None),
                    evaluated_rule=getattr(mf, "profile_snapshot", None) or getattr(mf, "legacy_rule", None),
                    coverage=[r.public() for r in getattr(mf, "coverage", [])] if getattr(mf, "analysis_version", None) != FAILED_ANALYSIS else [],
                    information=(getattr(mf, "information", None) or []) if getattr(mf, "analysis_version", None) != FAILED_ANALYSIS else [],
                    subtitle_tracks=getattr(mf, "subtitle_tracks", None),
                    english_subtitles=getattr(mf, "english_subtitles", None),
                )
                tracks = sorted(getattr(mf, "audio_tracks", []), key=lambda t: t.track_index)
                data["audio_tracks"] = [
                    {**{field: getattr(t, field, None) for field in (
                        "track_index", "language", "language_raw", "codec", "channels",
                        "channel_layout", "bitrate", "is_default", "is_forced", "title")},
                     "verified_language": t.verified_language, "effective_language": t.verified_language or t.language,
                     "role": audio_role({"title": t.title, "language_raw": t.language_raw})} for t in tracks
                ]
                data["audio_languages"] = ", ".join(t.verified_language or t.language or t.language_raw or "und" for t in tracks)
                data["audio_codecs"] = ", ".join(t.codec for t in tracks if t.codec)
                data["audio_track_count"] = len(tracks)
                result.append(data)
            elif isinstance(mf, dict):
                result.append(mf)
        
        return result

    @staticmethod
    def shows_to_export_format(shows: list[Any]) -> list[dict]:
        """
        Convert show objects to export-friendly dictionaries.
        
        Args:
            shows: List of Show ORM objects or response models
        
        Returns:
            List of flat dictionaries suitable for export
        """
        result = []
        
        for show in shows:
            if hasattr(show, '__dict__'):
                data = {
                    "id": getattr(show, 'id', None),
                    "title": getattr(show, 'title', None),
                    "is_anime": getattr(show, 'is_anime', False),
                    "anime_source": getattr(show, 'anime_source', None),
                    "season_count": getattr(show, 'season_count', 0),
                    "episode_count": getattr(show, 'episode_count', 0),
                    "issues_count": getattr(show, 'issues_count', 0),
                }
                result.append(data)
            elif isinstance(show, dict):
                result.append(show)
        
        return result

    @classmethod
    def export_media_files_csv(cls, media_files: list[Any]) -> str:
        """Export media files to CSV."""
        data = cls.media_files_to_export_format(media_files)
        return cls.to_csv(data, FILE_COLUMNS)

    @classmethod
    def export_media_files_json(cls, media_files: list[Any]) -> str:
        """Export media files to JSON."""
        data = cls.media_files_to_export_format(media_files)
        return cls.to_json(data)

    @classmethod
    def export_shows_csv(cls, shows: list[Any]) -> str:
        """Export shows to CSV."""
        data = cls.shows_to_export_format(shows)
        columns = [
            "id", "title", "is_anime", "anime_source",
            "season_count", "episode_count", "issues_count"
        ]
        return cls.to_csv(data, columns)

    @classmethod
    def export_shows_json(cls, shows: list[Any]) -> str:
        """Export shows to JSON."""
        data = cls.shows_to_export_format(shows)
        return cls.to_json(data)
