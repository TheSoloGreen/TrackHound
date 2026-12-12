"""Episode evidence from paths and uniquely identified Plex media parts."""

import os
import re
from pathlib import Path


_SEASON_DIR = re.compile(r"^(?:season|s)[ ._-]*(\d{1,4})$|^specials?$", re.I)
_NUMBERED = re.compile(
    r"(?<![a-z0-9])(?:s(?P<s>\d{1,4})[ ._-]*e|(?P<x>\d{1,3})x|ep?(?:isode)?[ ._-]*|special[ ._-]*|ova[ ._-]*)"
    r"(?P<n>\d{1,5})(?P<more>(?:[ ._]*-?[ ._]*e\d{1,5})+|[ ]*-[ ]*\d{1,5})?(?:v\d+)?(?![a-z0-9])", re.I)
_ABSOLUTE = re.compile(
    r"(?:^|\s+-\s+|\s+\[)(?P<n>\d{1,5})(?P<more>-\d{1,5})?(?:v\d+)?(?=$|[\s\[\]])", re.I)


def parse_show_info(file_path: str, base_path: str) -> dict:
    parts = re.split(r"[/\\]", os.path.relpath(file_path, base_path))
    stem = Path(parts[-1]).stem
    folders = parts[:-1]
    season_dir = _SEASON_DIR.fullmatch(folders[-1]) if folders else None
    folder_season = int(season_dir.group(1) or 0) if season_dir else None
    folder = (folders[:-1] if season_dir else folders)
    match = _NUMBERED.search(stem)
    if not match:
        match = _ABSOLUTE.search(stem)
    name = folder[-1] if folder else stem[:match.start()] if match else ""
    name = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", name).strip(" .-_").replace(".", " ")
    info = {"show": name or None, "season": folder_season if season_dir else 1, "episode": None,
            "episode_end": None, "source": "filename", "review": None}
    if not match:
        info.update(source="unknown", review="Episode number unclear. Check the filename or Plex match.")
        return info
    number = int(match["n"])
    groups = match.groupdict()
    if groups.get("s") or groups.get("x"):
        season = int(groups.get("s") or groups["x"])
        if season_dir and season != folder_season:
            info["review"] = "The folder and filename disagree on the season."
        info["season"] = season
    elif match[0].lower().startswith(("special", "ova")):
        info["season"] = 0
    elif match.re == _ABSOLUTE:
        if 1900 <= number <= 2099 or (number in (480, 720, 1080, 2160, 4320) and match[0].strip().startswith("[")):
            info.update(source="unknown", review="A year or resolution may be part of the filename.")
            return info
        if not season_dir:
            info["source"] = "absolute"
    info["episode"] = number
    more = [int(value) for value in re.findall(r"\d+", match["more"] or "")]
    if more:
        explicit_range = "-" in match["more"] and len(more) == 1
        sequence = [number, *more]
        if more[0] <= number or (not explicit_range and any(b != a + 1 for a, b in zip(sequence, more))):
            info["review"] = "Check the episode range in the filename."
        else:
            info["episode_end"] = more[-1]
    if _NUMBERED.search(stem, match.end()):
        info["review"] = "Multiple episode references need review."
    return info


def prefer_plex(info, metadata):
    """Do not turn ambiguous or disjoint episode records into a fabricated range."""
    if not metadata:
        return info
    episodes = metadata.get("episodes") or []
    if not episodes:
        return info
    entries = sorted(episodes, key=lambda item: item["number"])
    start, end = entries[0], entries[-1]
    if (any(item["season"] != start["season"] for item in entries)
            or any(item["number"] != start["number"] + i for i, item in enumerate(entries))):
        return {**info, "review": "Plex returned conflicting episode records for this file."}
    last = end["number"] if len(entries) > 1 else None
    if not last and info.get("episode_end") and info["episode"] == start["number"] and info["season"] == start["season"]:
        last = info["episode_end"]
    return {**info, "episode": start["number"], "season": start["season"], "episode_end": last,
            "episode_title": " / ".join(i["title"] for i in entries if i["title"])[:512] or None,
            "source": "plex", "review": None}
