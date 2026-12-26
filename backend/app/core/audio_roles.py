"""Conservative title-based audio roles and deterministic main-track selection."""

import re

from app.core.analyzer import normalize_language


def audio_role(track: dict) -> str:
    title = str(track.get("title") or "").casefold()
    if re.search(r"\bcommentary\b", title):
        return "commentary"
    if re.search(r"\b(?:audio[ _-]+description|descriptive[ _-]+audio|visually[ _-]+impaired)\b", title):
        return "audio_description"
    if re.search(r"\b(?:music[ _-]+only|isolated[ _-]+(?:music|score)|score[ _-]+only)\b", title):
        return "music"
    # ISO 639-2 zxx explicitly denotes non-linguistic content. An untagged
    # track (und) remains uncertain dialogue and must still get reviewed.
    # Only an explicit, still-current listening decision can correct that tag.
    # A measured language (e.g. inferred from the title) is not confirmation.
    if (str(track.get("language_raw") or track.get("language") or "").strip().casefold() == "zxx"
            and not normalize_language(track.get("verified_language"))):
        return "music"
    return "main"


def select_main_track(audio_tracks: list[dict], language: str, preferred_codecs: list[str] | None = None) -> int | None:
    language = normalize_language(language)
    if language is None:
        return None
    preferred = {codec.casefold() for codec in preferred_codecs or []}
    candidates = [track for track in audio_tracks
                  if normalize_language(track.get("language")) == language and audio_role(track) == "main"
                  and isinstance(track.get("index"), int) and not isinstance(track.get("index"), bool)]
    if not candidates:
        return None
    def rank(track):
        return (bool(track.get("is_default")), str(track.get("codec") or "").casefold() in preferred,
                track.get("channels") or 0, -(track["index"]))
    return max(candidates, key=rank)["index"]
