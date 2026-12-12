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
    assert not tracks[2]["dialogue"] and subtitle_status(tracks[:3]) == "missing"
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
