import pytest

from app.core.episodes import parse_show_info, prefer_plex
from app.core import scanner
from app.api import media
from test_scanner_run_scan import library, write_media, run, files
from test_tv_metadata import connector, show, episode


@pytest.mark.parametrize("relative, title, season, first, last, source", [
    ("Blue/Specials/OVA 02.mkv", "Blue", 0, 2, None, "filename"),
    ("Blue/Season 00/Blue - S00E01.mkv", "Blue", 0, 1, None, "filename"),
    ("Blue/Season 02/Blue.S02E01-E03.1080p.mkv", "Blue", 2, 1, 3, "filename"),
    ("Blue - S02E01E02E03 - Title.mkv", "Blue", 2, 1, 3, "filename"),
    ("Blue/S03/E01 - Title.mkv", "Blue", 3, 1, None, "filename"),
    ("Blue/1x02-03.mkv", "Blue", 1, 2, 3, "filename"),
    ("Blue/[Group] Blue - 123v2 [1080p].mkv", "Blue", 1, 123, None, "absolute"),
    ("[Group] Blue - 012-013 [ABC].mkv", "Blue", 1, 12, 13, "absolute"),
    ("Blue/003.mkv", "Blue", 1, 3, None, "absolute"),
])
def test_path_formats(tmp_path, relative, title, season, first, last, source):
    info = parse_show_info(tmp_path / relative, tmp_path)
    assert (info["show"], info["season"], info["episode"], info["episode_end"], info["source"]) == (
        title, season, first, last, source)
    assert info["review"] is None


@pytest.mark.parametrize("name", ["Blue/Blue.S01E02E05.mkv", "Blue/Blue.S01E02E05E06.mkv",
                                  "Blue/Specials/trailer.mkv", "Blue/Blue - 2020.mkv", "Blue/S01E12-E02.mkv",
                                  "Blue/Season 3/S04E02.mkv", "Blue/Blue [1080p].mkv"])
def test_unreliable_numbering_is_reviewable(tmp_path, name):
    assert parse_show_info(tmp_path / name, tmp_path)["review"]


@pytest.mark.asyncio
async def test_plex_numbers_from_exact_media_parts_roundtrip(library, monkeypatch):
    path = str(write_media(library.root, "Blue/Season 01/S01E03.mkv"))
    title = show(1, "Blue", 2026, path)
    title.episodes.return_value = [episode(56, path, season=2, number=6), episode(55, path, season=2, number=5)]
    client = connector(title)
    monkeypatch.setattr(scanner, "PlexConnector", lambda *args, **kwargs: client)
    await run(library, token="test")
    item = (await files(library))[0]
    assert item.episode_source == "plex" and item.episode_number == 5 and item.episode_end == 6
    assert item.episode_title == "Episode 5 / Episode 6"
    assert title.episodes.call_count == 1
    async with library.sessions() as db:
        assert (await media.list_media_files(library.user, db)).items[0].episode_end == 6
    title.episodes.return_value.append(episode(58, path, season=2, number=8))
    client.get_tv_shows()
    info = prefer_plex(parse_show_info(path, library.root), client.sync_show_metadata(path))
    assert info["review"] and info["episode"] == 3 and info["episode_end"] is None


@pytest.mark.asyncio
async def test_season_and_title_totals_count_ranges_once_and_keep_file_totals(library):
    for suffix in ("S01E01", "S01E02-E05", "S01E04-E06", "S01E01.Extended", "extra"):
        write_media(library.root, f"Blue/Season 01/Blue.{suffix}.mkv")
    write_media(library.root, "Blue/Specials/Blue.S00E01.mkv")
    await run(library)
    async with library.sessions() as db:
        result = await media.list_shows(library.user, db, 1, 10)
        row, = result.items
        assert row.episode_count == 7 and row.file_count == 6
        detail = await media.get_show(row.id, library.user, db)
        assert detail.episode_count == 7 and detail.file_count == 6
        assert [s.episode_count for s in detail.seasons] == [1, 6]
        season = await media.get_season(row.id, 1, library.user, db)
        assert season.episode_count == 6 and len(season.media_files) == 5
