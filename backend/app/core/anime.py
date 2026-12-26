"""Classify local tracks without assuming untagged tracks are absent."""

from pathlib import Path
import re

from app.core.analyzer import normalize_language, infer_language_from_title
from app.core.audio_roles import audio_role


def dub_status(tracks, language="en"):
    languages = {normalize_language(t.get("language") or t.get("language_raw"))
                 for t in tracks if audio_role(t) == "main"}
    if language in languages:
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


def ambiguous_forced(track, language="en"):
    # A default track flagged forced can be full dialogue or just an overlay.
    # Explicit signs, songs, commentary and forced-only labels remain supplemental.
    return (track.get("source") == "embedded" and track.get("is_forced")
            and track.get("is_default") and track.get("language") == language
            and dialogue(track.get("title")))


def subtitle_status(tracks, language="en"):
    result = "missing"
    for track in tracks:
        if ambiguous_forced(track, language) or (not track.get("language") and ambiguous_forced(track, None)):
            result = "unknown"
            continue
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


def index_sidecars(names, extensions):
    """Give a subtitle to the longest matching video stem in its directory."""
    stems = {Path(n).stem.casefold() for n in names if Path(n).suffix.casefold() in extensions}
    grouped = {}
    for name in names:
        path = Path(name)
        if path.suffix.casefold() not in SUB_EXTENSIONS:
            continue
        candidate = path.stem.casefold()
        while candidate:
            if candidate in stems:
                grouped.setdefault(candidate, []).append(name)
                break
            candidate = candidate.rpartition(".")[0]
    return grouped


def sidecar_tracks(filename, names=None):
    """Use nearby regular files with the exact stem. Never read subtitle content."""
    path = Path(filename)
    prefix = path.stem.casefold() + "."
    records = []
    try:
        if names is None:
            from app.core.scanner import DEFAULT_EXTENSIONS
            siblings = [p.name for p in path.parent.iterdir()]
            names = index_sidecars(siblings, DEFAULT_EXTENSIONS | {path.suffix.casefold()}).get(path.stem.casefold(), [])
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
            values = [t for i, t in enumerate(tags) if t not in labels or (i == 0 and t == "hi")]
            if len(values) > 1:
                continue
            raw = values[0] if values else None
            if raw and not normalize_language(raw) and not re.fullmatch(r"[a-z]{2,3}", raw):
                continue
            records.append(subtitle("external", raw, " ".join(tags) or None,
                                    sidecar.suffix[1:].upper(), filename=name,
                                    default="default" in tags, sdh="hi" in tags[1:]))
    except OSError:
        return None
    return records


def external_changed(media, external):
    # Re-probe affected v1.2.0 rows once on the next incremental scan.
    if any("dialogue_uncertain" not in t and ambiguous_forced(t, t.get("language"))
           for t in media.subtitle_tracks or []):
        return True
    if external is None:
        return media.external_subtitles != "unknown"
    if media.subtitle_tracks is None:
        return (media.external_subtitles or "missing") != subtitle_status(external)
    return ([t for t in media.subtitle_tracks if t["source"] == "external"] != external
            or (media.external_subtitles or "missing") != subtitle_status(external))


def record_subtitles(media, audio, external):
    media.subtitle_tracks = [
        dict(t, dialogue_uncertain=True) if ambiguous_forced(t, t.get("language")) else t
        for t in audio.get("subtitle_tracks", [])
    ] + (external or [])
    embedded = audio.get("embedded_subtitles", subtitle_status(audio["subtitle_tracks"]) if "subtitle_tracks" in audio else "unknown")
    sidecars = subtitle_status(external) if external is not None else "unknown"
    media.external_subtitles = sidecars
    if embedded == "embedded" or sidecars == "external":
        media.english_subtitles = "embedded" if embedded == "embedded" else "external"
    else:
        media.english_subtitles = "unknown" if "unknown" in (embedded, sidecars) else "missing"
