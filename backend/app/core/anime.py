"""Classify local tracks without assuming untagged tracks are absent."""

from pathlib import Path
import re

from app.core.analyzer import normalize_language, infer_language_from_title
from app.core.audio_roles import audio_role


def dub_status(tracks):
    languages = {normalize_language(t.get("language") or t.get("language_raw"))
                 for t in tracks if audio_role(t) == "main"}
    if "en" in languages:
        return "available"
    return "unknown" if not languages or None in languages else "missing"


def dialogue(title):
    title = (title or "").lower().replace("_", " ")
    if re.search(r"\b(forced|commentary|lyrics)\b", title):
        return False
    return not re.search(r"\b(signs?|songs?)\b", title) or bool(re.search(r"\b(full|dialogue)\b", title))


def _flag(track, name):
    return str(getattr(track, name, "")).lower() in ("yes", "true", "1")


def subtitle(source, raw, title, fmt, *, index=None, default=False, forced=False, sdh=False, filename=None):
    label = (title or "").lower().replace("_", " ")
    forced = forced or bool(re.search(r"\bforced\b", label))
    return dict(
        source=source, track_index=index, language_raw=raw,
        language=normalize_language(raw) or infer_language_from_title(title),
        title=title, format=fmt, is_default=default, is_forced=forced,
        is_sdh=sdh or bool(re.search(r"\b(sdh|cc|hearing[ .-]+impaired|closed captions?)\b", label)),
        dialogue=not forced and dialogue(title), filename=filename,
    )


def embedded_tracks(tracks):
    result = []
    for track in tracks:
        if track.track_type != "Text":
            continue
        other = getattr(track, "other_language", None)
        result.append(subtitle(
            "embedded", getattr(track, "language", None) or (other[0] if other else None),
            getattr(track, "title", None), getattr(track, "format", None) or getattr(track, "codec_id", None),
            index=len(result), default=_flag(track, "default"), forced=_flag(track, "forced"),
            sdh=_flag(track, "hearing_impaired") or _flag(track, "flag_hearing_impaired"),
        ))
    return result


def subtitle_status(tracks, language="en"):
    result = "missing"
    for track in tracks:
        if not track["dialogue"]:
            continue
        if track["language"] == language:
            return track["source"]
        if not track["language"]:
            result = "unknown"
    return result


def embedded_status(tracks):
    return subtitle_status(embedded_tracks(tracks))


SUB_EXTENSIONS = {".srt", ".ass", ".ssa", ".vtt", ".sup"}


def sidecar_tracks(filename, names=None):
    """Use nearby regular files with the exact stem. Never read subtitle content."""
    path = Path(filename)
    prefix = path.stem.casefold() + "."
    records = []
    try:
        if names is None:
            names = (p.name for p in path.parent.iterdir())
        for name in sorted(names):
            lower = name.casefold()
            if not lower.startswith(prefix) or Path(lower).suffix not in SUB_EXTENSIONS:
                continue
            tags = lower[len(prefix):].split(".")[:-1]
            if any(t.isdigit() for t in tags):
                continue
            sidecar = path.parent / name
            if sidecar.is_symlink() or not sidecar.is_file() or not sidecar.stat().st_size:
                continue
            labels = {"default", "sdh", "cc", "forced", "signs", "songs", "commentary", "full", "hi"}
            # 'hi' in first position is Hindi, after a language it means hearing impaired.
            raw = next((t for i, t in enumerate(tags) if t not in labels or (i == 0 and t == "hi")), None)
            records.append(subtitle("external", raw, " ".join(tags) or None,
                                    sidecar.suffix[1:].upper(), filename=name,
                                    default="default" in tags, sdh="hi" in tags[1:]))
    except OSError:
        return None
    return records


def external_changed(media, external):
    if external is None:
        return media.external_subtitles != "unknown"
    if media.subtitle_tracks is None:
        return (media.external_subtitles or "missing") != subtitle_status(external)
    return ([t for t in media.subtitle_tracks if t["source"] == "external"] != external
            or (media.external_subtitles or "missing") != subtitle_status(external))


def record_subtitles(media, audio, external):
    media.subtitle_tracks = audio.get("subtitle_tracks", []) + (external or [])
    embedded = audio.get("embedded_subtitles", subtitle_status(audio["subtitle_tracks"]) if "subtitle_tracks" in audio else "unknown")
    sidecars = subtitle_status(external) if external is not None else "unknown"
    media.external_subtitles = sidecars
    if embedded == "embedded" or sidecars == "external":
        media.english_subtitles = "embedded" if embedded == "embedded" else "external"
    else:
        media.english_subtitles = "unknown" if "unknown" in (embedded, sidecars) else "missing"
