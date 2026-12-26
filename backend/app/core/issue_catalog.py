"""Persist evaluator output and conservatively translate historical issue text."""

import re

from app.core.anime import ambiguous_forced, dub_status, subtitle_status

from app.core.preference_engine import EVALUATION_VERSION, Issue
from app.models.entities import MediaCoverage, MediaIssue


def evaluate_evidence(media_file, engine, tracks, is_anime=False):
    """Use the same pure evaluation in a preview, cached recheck or fresh scan."""
    information = []
    issues = engine.evaluate_detailed(tracks, is_anime, information=information)
    subtitles = getattr(media_file, "subtitle_tracks", None)
    english = getattr(media_file, "english_subtitles", None)
    if english == "missing" and any(ambiguous_forced(t) for t in subtitles or []):
        english = "unknown"
    coverage = {}
    if engine.profile:
        for kind, languages in (("audio", engine.profile.required_audio), ("follow", engine.profile.follow_audio)):
            for language in languages:
                coverage[kind, language] = dub_status(tracks, language)
    for language in engine.checked_subtitles(is_anime):
        if language == "en":
            status = english
            code, label = "MISSING_ENGLISH_SUBTITLES", "English"
        else:
            status = subtitle_status(subtitles, language) if subtitles is not None else None
            if status == "missing" and media_file.external_subtitles == "unknown":
                status = "unknown"
            code, label = "MISSING_SUBTITLES_" + language.upper(), language.upper()
        optional = engine.profile and language in engine.profile.follow_subtitles
        if engine.profile:
            coverage["optional_sub" if optional else "subtitle", language] = (
                "available" if status in ("embedded", "external") else status or "unchecked")
        if optional:
            continue
        if status == "missing":
            issues.append(Issue("error", code, f"Missing {label} dialogue subtitles", {"language": language}))
        elif status == "unknown":
            unknown = "UNKNOWN_SUBTITLES" if language == "en" else "UNKNOWN_SUBTITLES_" + language.upper()
            message = (f"{label} subtitles marked default and forced. Check dialogue coverage."
                       if any(ambiguous_forced(t, language) for t in subtitles or [])
                       else f"{label} subtitle language needs review")
            issues.append(Issue("warning", unknown, message, {"language": language}))
    return issues, information, coverage, english


def apply_evaluation(media_file, engine, tracks, is_anime=False):
    issues, information, coverage, english = evaluate_evidence(media_file, engine, tracks, is_anime)
    media_file.dub_status = dub_status(tracks)
    media_file.english_subtitles = english
    media_file.profile_snapshot = engine.snapshot(is_anime) if engine.profile else None
    media_file.legacy_rule = None if engine.profile else engine.snapshot(is_anime)
    media_file.information = information or None
    previous_statuses = {(r.kind, r.language): r for r in getattr(media_file, "coverage", [])}
    statuses = []
    for (kind, language), status in coverage.items():
        row = previous_statuses.get((kind, language)) or MediaCoverage(kind=kind, language=language)
        row.status = status
        statuses.append(row)
    media_file.coverage = statuses
    previous = {record.code: record for record in media_file.issue_records}
    records = []
    for issue in issues:
        record = previous.get(issue.code) or MediaIssue(code=issue.code)
        record.severity, record.message, record.details = issue.severity, issue.message, issue.details
        records.append(record)
    media_file.issue_records = records
    media_file.issue_evaluation_version = EVALUATION_VERSION
    media_file.issue_policy_revision = engine.revision
    media_file.has_issues = bool(issues)
    media_file.issue_details = "; ".join(issue.message for issue in issues) or None
    return issues


def legacy_issues(message, has_issues=True):
    """Retain unknown historical findings instead of silently dismissing them."""
    if not message:
        return [Issue("warning", "LEGACY_REVIEW", "Previously flagged issue needs reevaluation", {"legacy": True})] if has_issues else []
    records = {}
    for part in re.split(r"; (?=Missing |No track |Default |Unknown |No audio |No preferred )", message):
        lower = part.casefold()
        if "dual audio" in lower or "missing_dual_audio" in lower:
            code = "MISSING_DUAL_ENGLISH" if "english audio" in lower or "tagged english" in lower else "MISSING_DUAL_JAPANESE" if "japanese audio" in lower or "tagged japanese" in lower else "MISSING_DUAL_AUDIO"
        elif "missing english" in lower or "missing_english" in lower or "tagged english" in lower:
            code = "MISSING_ENGLISH"
        elif "missing japanese" in lower or "missing_japanese" in lower or "tagged japanese" in lower:
            code = "MISSING_JAPANESE"
        elif "no audio tracks" in lower:
            code = "NO_AUDIO"
        elif "default audio" in lower:
            code = "WRONG_DEFAULT_ANIME" if "anime" in lower else "WRONG_DEFAULT"
        elif "unknown" in lower and "language" in lower:
            code = "UNKNOWN_LANGUAGE"
        elif "no preferred audio codec" in lower:
            code = "NO_PREFERRED_CODEC"
        else:
            code = "LEGACY_REVIEW"
        # Multiple legacy descriptions for a code retain all of their wording.
        if code in records:
            records[code].message += "; " + part
        else:
            records[code] = Issue("error" if code.startswith("MISSING_") or code == "NO_AUDIO" else "warning", code, part, {"legacy": True})
    return list(records.values())
