from types import SimpleNamespace as NS
import pytest

from app.core.anime import embedded_tracks, sidecar_tracks, subtitle_status
from test_scanner_run_scan import library, write_media, run, files


def test_sdh_forced_and_language_evidence():
    tracks = embedded_tracks([
        NS(track_type="Text", format="PGS", language="eng", default="Yes", forced="Yes"),
        NS(track_type="Text", format="ASS", language="ja", title="Japanese SDH"),
        NS(track_type="Text", format="ASS", title="English Signs and Songs"),
        NS(track_type="Text", format="SRT", language="und", title="English Full", hearing_impaired="Yes"),
    ])
    assert tracks[0]["is_forced"] and tracks[0]["is_default"] and not tracks[0]["dialogue"]
    assert tracks[1]["is_sdh"] and tracks[1]["format"] == "ASS"
    assert not tracks[2]["dialogue"] and subtitle_status(tracks[:3]) == "unknown"
    assert tracks[3]["language_raw"] == "und" and tracks[3]["is_sdh"]
    assert subtitle_status(tracks) == "embedded"
    assert subtitle_status(tracks, "ja") == "embedded"


@pytest.mark.asyncio
async def test_external_inventory_survives_incremental_and_preserves_files(library):
    file = write_media(library.root)
    def add(suffix):
        path = file.with_suffix(suffix)
        path.write_text("test subtitle")
        return path
    forced = add(".en.forced.srt")
    add(".ja.sdh.ass")
    add(".2.en.srt")
    add(".eng.default.vtt")
    file.with_name("E011.en.srt").write_text("wrong episode")
    tracks = sidecar_tracks(file)
    assert len(tracks) == 3 and subtitle_status(tracks) == "external"
    assert any(t["is_default"] and t["format"] == "VTT" for t in tracks)
    await run(library)
    assert (await files(library))[0].subtitle_tracks == tracks
    add(".de.srt")
    await run(library, incremental=True)
    assert len((await files(library))[0].subtitle_tracks) == 4
    assert forced.read_text() == "test subtitle"


@pytest.mark.asyncio
async def test_sidecars_belong_only_to_the_matching_edition(library):
    plain = write_media(library.root, "Blue/Blue.mkv")
    extended = write_media(library.root, "Blue/Blue.Extended.mkv")
    english = write_media(library.root, "Blue/Blue.en.mkv")
    extended.with_suffix(".eng.srt").write_text("extended")
    english.with_suffix(".srt").write_text("specific edition")
    assert sidecar_tracks(plain) == []
    assert subtitle_status(sidecar_tracks(extended)) == "external"
    assert sidecar_tracks(english)[0]["language"] is None
    await run(library)
    records = {row.filename: row for row in await files(library)}
    assert records["Blue.mkv"].external_subtitles == "missing"
    assert records["Blue.Extended.mkv"].external_subtitles == "external"
    assert records["Blue.en.mkv"].external_subtitles == "unknown"
    extended.unlink()
    await run(library, incremental=True)
    assert sidecar_tracks(plain) == []
    assert next(row for row in await files(library) if row.filename == "Blue.mkv").external_subtitles == "missing"


def test_mixed_default_and_forced_flags_require_review_until_dialogue_is_known():
    from app.core.anime import external_changed, record_subtitles
    from app.core.issue_catalog import apply_evaluation
    from app.core.preference_engine import AudioPreferences, PreferenceEngine
    track = NS(track_type="Text", format="ASS", language="eng", title="English", default="Yes", forced="Yes")
    inventory = embedded_tracks([track])
    file = NS(subtitle_tracks=inventory, english_subtitles="missing", external_subtitles="missing", issue_records=[])
    assert external_changed(file, [])
    record_subtitles(file, dict(subtitle_tracks=inventory), [])
    assert file.english_subtitles == "unknown" and not external_changed(file, [])
    engine = PreferenceEngine(AudioPreferences(require_english_subtitles_anime=True))
    issues = apply_evaluation(file, engine, [dict(index=0, language="ja", is_default=True)], True)
    assert any(i.code == "UNKNOWN_SUBTITLES" and "default and forced" in i.message for i in issues)
    assert not any(i.code == "MISSING_ENGLISH_SUBTITLES" for i in issues)
    assert subtitle_status(inventory, "ja") == "missing"
    track.title = "English Signs & Songs"
    assert subtitle_status(embedded_tracks([track])) == "missing"
    track.title = "English"
    track.forced = "No"
    assert subtitle_status(inventory + embedded_tracks([track])) == "embedded"


@pytest.mark.parametrize("language", ["eng", "fra", "und"])
def test_old_ambiguous_inventory_gets_one_incremental_refresh(language):
    from app.core.anime import external_changed, record_subtitles
    tracks = embedded_tracks([NS(track_type="Text", language=language, forced="Yes", default="Yes")])
    file = NS(subtitle_tracks=tracks, english_subtitles="unknown", external_subtitles="missing")
    assert external_changed(file, [])
    record_subtitles(file, dict(subtitle_tracks=tracks), [])
    assert file.subtitle_tracks[0]["dialogue_uncertain"] and not external_changed(file, [])
