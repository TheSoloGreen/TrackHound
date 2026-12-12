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


def embedded_status(tracks):
    result = "missing"
    for track in tracks:
        if track.track_type != "Text":
            continue
        title = getattr(track, "title", None)
        if str(getattr(track, "forced", "")).lower() in ("yes", "true", "1") or not dialogue(title):
            continue
        language = normalize_language(getattr(track, "language", None)) or infer_language_from_title(title)
        if language == "en":
            return "embedded"
        if not language:
            result = "unknown"
    return result


SUB_EXTENSIONS = {".srt", ".ass", ".ssa", ".vtt"}


def sidecar_status(filename, names=None):
    path = Path(filename)
    prefix = path.stem.casefold() + "."
    result = "missing"
    try:
        if names is None:
            names = (p.name for p in path.parent.iterdir())
        for name in names:
            lower = name.casefold()
            if not lower.startswith(prefix) or Path(lower).suffix not in SUB_EXTENSIONS:
                continue
            tags = lower[len(prefix):].split(".")[:-1]
            if not dialogue(" ".join(tags)) or any(t.isdigit() for t in tags):
                continue
            sidecar = path.parent / name
            if sidecar.is_symlink() or not sidecar.is_file() or not sidecar.stat().st_size:
                continue
            language = normalize_language(tags[0]) if tags else None
            if language == "en":
                return "external"
            if not language:
                result = "unknown"
    except OSError:
        return "unknown"
    return result


def record_subtitles(media, audio, external):
    embedded = audio.get("embedded_subtitles", "unknown")
    media.external_subtitles = external
    if embedded == "embedded" or external == "external":
        media.english_subtitles = "embedded" if embedded == "embedded" else "external"
    else:
        media.english_subtitles = "unknown" if "unknown" in (embedded, external) else "missing"
