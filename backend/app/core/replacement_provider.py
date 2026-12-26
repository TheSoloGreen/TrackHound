"""Strict Sonarr/Radarr selection. Never send an unconstrained search command."""
from pathlib import Path

from app.core.analyzer import normalize_language
from app.core.managers import mapped_path, positive


class Skip(Exception):
    """A fixed, user-facing explanation without provider URLs, credentials or release names."""


def unique(rows, reason):
    if len(rows) != 1:
        raise Skip(reason)
    return rows[0]


def target_title(titles, connection, folder, path, saved):
    matches = []
    for title in titles:
        directory = mapped_path(title.get("path"), connection.root, folder)
        if directory and directory != Path(folder) and path.is_relative_to(directory):
            matches.append(title)
    title = unique(matches, "No unique managed title matches this path.")
    external = positive(title["tvdbId" if connection.service == "sonarr" else "tmdbId"])
    remote = positive(title["id"])
    if saved and (saved.connection_id != connection.id or saved.remote_id != remote
                  or saved.external_id and saved.external_id != external):
        raise Skip("Saved manager identity changed. Refresh the title.")
    return dict(remote=remote, external=external, directory=title["path"])


async def inspect_target(client, target, connection, folder, path=None):
    """Before submission match the exact local path. After import follow the same stable IDs."""
    tv = client.service == "sonarr"
    remote = positive(target["remote"])
    param = "seriesId" if tv else "movieId"
    title = await client.get(("series/" if tv else "movie/") + str(remote))
    if (positive(title["id"]) != remote or title["tvdbId" if tv else "tmdbId"] != target["external"]
            or title["path"] != target["directory"]):
        raise Skip("Managed identity or directory changed. Refresh the title.")
    if path and title.get("monitored") is not True:
        raise Skip("Title is not monitored.")
    directory = mapped_path(title["path"], connection.root, folder)
    if not directory or directory == Path(folder):
        raise Skip("Manager folder is no longer mapped.")
    files = await client.get("episodefile" if tv else "moviefile", **{param: remote})
    matches = []
    for row in files:
        if row.get(param) != remote:
            continue
        mapped = mapped_path(row.get("path") or title["path"].rstrip("/\\") + "/" + row["relativePath"],
                             connection.root, folder)
        if mapped and mapped.is_relative_to(directory) and (not path or path == mapped):
            matches.append((positive(row["id"]), mapped))
    evidence = dict(target)
    if tv:
        episodes = await client.get("episode", seriesId=remote)
        if path:
            file_id, _ = unique(matches, "No exact managed file match. Refresh the title.")
            episode = unique([ep for ep in episodes if ep.get("episodeFileId") == file_id],
                             "Only a single, unambiguous episode can be replaced.")
            if episode.get("monitored") is not True:
                raise Skip("Episode is not monitored.")
            evidence.update(episode=positive(episode["id"]), season=int(episode["seasonNumber"]),
                            number=int(episode["episodeNumber"]))
        else:
            episode = unique([ep for ep in episodes if ep["id"] == target["episode"]],
                             "Waiting for the original episode identity.")
            file_id = positive(episode["episodeFileId"])
        if (episode.get("seriesId") != remote or episode.get("seasonNumber") != evidence["season"]
                or episode.get("episodeNumber") != evidence["number"] or not episode.get("hasFile")
                or sum(ep.get("episodeFileId") == file_id for ep in episodes) != 1):
            raise Skip("The episode mapping is ambiguous or incomplete.")
    else:
        file_id = positive(title["movieFileId"])
    _, found = unique([row for row in matches if row[0] == file_id], "No exact managed file match.")
    return dict(evidence, manager_file=file_id, path=str(found))


async def queued(client, target):
    tv = client.service == "sonarr"
    page = await client.get("queue", page=1, pageSize=100,
                            **{"seriesIds" if tv else "movieIds": target["remote"]})
    rows = page["records"]
    if not isinstance(rows, list) or page["totalRecords"] != len(rows):
        raise Skip("Cannot verify the complete download queue.")
    for row in rows:
        if tv:
            if row.get("seriesId") in (None, target["remote"]) and row.get("episodeId") in (None, target["episode"]):
                return True
        elif row.get("movieId") in (None, target["remote"]):
            return True
    return False


# Manager display names are not necessarily ISO tags. Keep these aliases
# separate from the heuristic used to infer languages from track titles.
MANAGER_LANGUAGES = {
    "danish": "da", "dutch": "nl", "icelandic": "is", "polish": "pl", "vietnamese": "vi",
    "swedish": "sv", "norwegian": "no", "finnish": "fi", "turkish": "tr", "flemish": "nl",
    "greek": "el", "hungarian": "hu", "hebrew": "he", "lithuanian": "lt", "czech": "cs",
    "bulgarian": "bg", "malayalam": "ml", "ukrainian": "uk", "slovak": "sk", "thai": "th",
    "portuguese (brazil)": "pt", "spanish (latino)": "es", "romanian": "ro", "latvian": "lv",
    "persian": "fa", "catalan": "ca", "croatian": "hr", "serbian": "sr", "bosnian": "bs",
    "estonian": "et", "tamil": "ta", "indonesian": "id", "macedonian": "mk", "slovenian": "sl",
    "azerbaijani": "az", "uzbek": "uz", "malay": "ms", "urdu": "ur", "romansh": "rm",
    "georgian": "ka", "irish": "ga", "bengali": "bn", "telugu": "te", "kannada": "kn",
    "albanian": "sq", "afrikaans": "af", "marathi": "mr", "tagalog": "tl", "mongolian": "mn",
}


def manager_language(name):
    return MANAGER_LANGUAGES.get(name.strip().casefold()) or normalize_language(name)


def acceptable(row, target, required, *, any_audio=False):
    if (row.get("approved") is not True or row.get("downloadAllowed") is not True
            or row.get("rejected") or row.get("temporarilyRejected") or row.get("rejections")
            or not row.get("guid") or not isinstance(row["guid"], str)
            or not (row.get("quality") or {}).get("quality", {}).get("id")):
        return False
    if "episode" in target:
        if (row.get("fullSeason") or row.get("mappedSeriesId") != target["remote"]
                or row.get("mappedSeasonNumber") != target["season"]
                or row.get("mappedEpisodeNumbers") != [target["number"]]):
            return False
    elif row.get("mappedMovieId") != target["remote"]:
        return False
    languages = {manager_language(item["name"]) for item in row.get("languages") or []}
    return bool(required.intersection(languages)) if any_audio else required.issubset(languages)


async def find_release(client, target, required, *, any_audio=False):
    params = {"episodeId": target["episode"]} if "episode" in target else {"movieId": target["remote"]}
    results = await client.get("release", **params)
    # Managers return prioritized results. A repeated cache key cannot safely identify one result.
    for row in results:
        if acceptable(row, target, required, any_audio=any_audio):
            indexer = positive(row["indexerId"])
            if sum(item.get("indexerId") == indexer and item.get("guid") == row["guid"] for item in results) == 1:
                return indexer, row["guid"]
    raise Skip("No approved upgrade matches the target and required audio languages.")
