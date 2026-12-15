"""Real MKV tools are installed by CI; local environments may skip this test."""

import json
import shutil
import subprocess

import pytest

from app.core.analyzer import AudioAnalyzer, require_successful_analysis
from app.core.audio_fixer import remove_unwanted_audio_tracks, set_default_track_by_language
from app.core.preference_engine import PreferenceEngine


@pytest.mark.skipif(any(shutil.which(tool) is None for tool in ("ffmpeg", "mkvmerge", "mkvpropedit")), reason="requires ffmpeg and MKVToolNix")
def test_real_mkv_edit_retains_video_subtitles_and_original_backup(tmp_path):
    source = tmp_path / "fixture.mkv"
    chapters = tmp_path / "chapters.txt"
    chapters.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=200\ntitle=Intro\n", encoding="utf-8")
    subtitles = tmp_path / "subtitles.srt"
    subtitles.write_text("1\n00:00:00,000 --> 00:00:00,200\nTest subtitle\n", encoding="utf-8")
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=16x16:rate=10:duration=0.2",
        "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
        "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-i", str(subtitles),
        "-f", "ffmetadata", "-i", str(chapters), "-map_chapters", "4",
        "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s", "-t", "0.2",
        "-c:v", "ffv1", "-c:a", "pcm_s16le", "-c:s", "srt", "-metadata:s:s:0", "language=eng",
        "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=jpn",
        "-disposition:a:0", "default", "-disposition:a:1", "0", str(source),
    ], check=True, capture_output=True, timeout=30)
    before = subprocess.run(["mkvmerge", "-J", str(source)], check=True, capture_output=True, timeout=30)
    assert json.loads(before.stdout)["chapters"][0]["num_entries"] == 1
    analyzer = AudioAnalyzer()
    analysis = analyzer.analyze(str(source))
    assert analysis["embedded_subtitles"] == "embedded"
    assert analysis["subtitle_tracks"][0]["language"] == "en"
    assert analysis["subtitle_tracks"][0]["format"]
    tracks = require_successful_analysis(analyzer.analyze(str(source)))["audio_tracks"]
    assert [track["language"] for track in tracks] == ["en", "ja"]
    prior = source.read_bytes()
    assert set_default_track_by_language(str(source), tracks, "ja")
    backup = source.with_suffix(".mkv.bak")
    assert backup.read_bytes() == prior
    backup.rename(tmp_path / "first-original.bak")
    updated = require_successful_analysis(analyzer.analyze(str(source)))["audio_tracks"]
    assert [track["language"] for track in updated if track["is_default"]] == ["ja"]
    original = source.read_bytes()
    result = remove_unwanted_audio_tracks(str(source), updated, [0])
    assert source.with_suffix(".mkv.bak").read_bytes() == original
    assert result.removed_track_indices == [1]
    probe = json.loads(subprocess.run(["mkvmerge", "-J", str(source)], check=True, capture_output=True, text=True, timeout=30).stdout)
    assert probe["chapters"][0]["num_entries"] == 1
    assert [track["type"] for track in probe["tracks"]] == ["video", "audio", "subtitles"]
    assert [track["language"] for track in analyzer.analyze(str(source))["audio_tracks"]] == ["en"]


@pytest.mark.skipif(any(shutil.which(tool) is None for tool in ("ffmpeg", "mkvmerge", "mkvpropedit")), reason="requires ffmpeg and MKVToolNix")
def test_real_default_edit_avoids_commentary_and_resolves_multiple_flags(tmp_path):
    source = tmp_path / "commentary.mkv"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
        "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-map", "0:a", "-map", "1:a",
        "-t", "0.2", "-c:a", "pcm_s16le", "-metadata:s:a:0", "language=eng",
        "-metadata:s:a:1", "language=eng", "-metadata:s:a:0", "title=Director Commentary",
        "-metadata:s:a:1", "title=Main audio", str(source),
    ], check=True, capture_output=True, timeout=30)
    subprocess.run(["mkvpropedit", str(source), "--edit", "track:a1", "--set", "flag-default=1",
                    "--edit", "track:a2", "--set", "flag-default=1"], check=True, capture_output=True, timeout=30)
    analyzer = AudioAnalyzer()
    tracks = require_successful_analysis(analyzer.analyze(str(source)))["audio_tracks"]
    assert "MULTIPLE_DEFAULTS" in {issue.code for issue in PreferenceEngine().evaluate_detailed(tracks)}
    assert set_default_track_by_language(str(source), tracks, "en")
    updated = require_successful_analysis(analyzer.analyze(str(source)))["audio_tracks"]
    assert [track["index"] for track in updated if track["is_default"]] == [1]
    assert not PreferenceEngine().evaluate(updated)


@pytest.mark.skipif(any(shutil.which(tool) is None for tool in ("ffmpeg", "mkvmerge", "mkvpropedit")), reason="native tools")
@pytest.mark.parametrize("flag", ["flag-commentary", "flag-visual-impaired"])
def test_untitled_supplementary_english_never_replaces_dialogue(tmp_path, flag):
    from app.core.audio_fixer import AudioTrackRemovalError, verify_inventory
    source = tmp_path / "special.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
                    "-map", "0:a", "-map", "0:a", "-t", "0.2", "-c:a", "pcm_s16le",
                    "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=fra",
                    str(source)], check=True, timeout=30)
    subprocess.run(["mkvpropedit", str(source), "--edit", "track:a1", "--set", flag + "=1"],
                   check=True, timeout=30)
    original = source.read_bytes()
    tracks = [{"index": 0, "language": "en"}, {"index": 1, "language": "fr"}]
    with pytest.raises(AudioTrackRemovalError, match="commentary"):
        verify_inventory(str(source), tracks, [0])
    assert not set_default_track_by_language(str(source), tracks, "en")
    with pytest.raises(AudioTrackRemovalError, match="commentary"):
        remove_unwanted_audio_tracks(str(source), tracks, [0])
    assert source.read_bytes() == original
    assert not source.with_suffix(".mkv.bak").exists()
