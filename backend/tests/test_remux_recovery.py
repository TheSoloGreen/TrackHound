"""Exercise remux failures using isolated files and injected filesystem errors."""

from pathlib import Path
from unittest.mock import patch
import subprocess
import re
from types import SimpleNamespace

import pytest

from app.core import audio_fixer

TRACKS = [{"index": 0, "language": "en"}, {"index": 1, "language": "ja"}]


def inventory(count):
    return audio_fixer._Inventory(
        list(range(count)), [("audio", i, None, None) for i in range(count)],
        [("video", "AVC"), ("subtitles", "eng")], [3],
    )


@pytest.fixture
def remux(tmp_path):
    source = tmp_path / "movie.mkv"
    source.write_bytes(b"original")
    backup = source.with_suffix(".mkv.bak")

    def probe(path):
        return inventory(2 if Path(path) == source else 1)

    def run(command, **kwargs):
        Path(command[2]).write_bytes(b"verified remux")

    with (
        patch.object(audio_fixer, "_probe_mkv", side_effect=probe),
        patch.object(audio_fixer.subprocess, "run", side_effect=run) as command,
    ):
        yield source, backup, command


def test_existing_backup_is_never_overwritten(remux):
    source, backup, command = remux
    backup.write_bytes(b"earlier original")
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="already exists"):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == b"original"
    assert backup.read_bytes() == b"earlier original"
    command.assert_not_called()


def test_failed_final_rename_never_moves_original(remux, monkeypatch):
    source, backup, _ = remux
    replace = Path.replace

    def fail_install(path, target):
        if path.name.startswith(".trackhound-"):
            raise OSError("injected final rename failure")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_install)
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="backup"):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == b"original"
    assert backup.read_bytes() == b"original"
    assert not list(source.parent.glob(".trackhound-*.mkv"))


def test_failed_install_on_share_preserves_independent_backup(remux, monkeypatch):
    source, backup, _ = remux
    replace = Path.replace

    monkeypatch.setattr(audio_fixer.os, "link", lambda *_: (_ for _ in ()).throw(OSError()))

    def fail_install_and_restore(path, target):
        if path.name.startswith(".trackhound-") or path == backup:
            raise OSError("injected failure")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_install_and_restore)
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match=re.escape(str(backup))):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert backup.read_bytes() == b"original"
    assert source.read_bytes() == backup.read_bytes()
    assert not source.samefile(backup)


def test_remux_timeout_leaves_original_and_cleans_temporary_output(remux):
    source, backup, command = remux
    command.side_effect = subprocess.TimeoutExpired("mkvmerge", 3600)
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="timed out"):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == b"original"
    assert not backup.exists()
    assert not list(source.parent.glob(".trackhound-*.mkv"))


def test_invalid_remux_output_never_replaces_source(remux):
    source, backup, _ = remux
    with patch.object(audio_fixer, "_probe_mkv", return_value=inventory(2)):
        with pytest.raises(audio_fixer.AudioTrackRemovalError, match="failed verification"):
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == b"original"
    assert not backup.exists()


def test_concurrently_changed_source_is_not_replaced(remux):
    source, backup, command = remux

    def run(command, **kwargs):
        Path(command[2]).write_bytes(b"remux result")
        source.write_bytes(b"another process replaced the media")

    command.side_effect = run
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="changed during"):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == b"another process replaced the media"
    assert not backup.exists()


def test_concurrent_edit_is_rejected(remux):
    source, _, command = remux
    with audio_fixer._edit_lock:
        with pytest.raises(audio_fixer.AudioTrackRemovalError, match="in progress"):
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
        assert not audio_fixer.set_default_track_by_index(str(source), TRACKS, 0)
    command.assert_not_called()


def test_audio_count_change_requires_rescan(remux):
    source, _, command = remux
    with patch.object(audio_fixer, "_probe_mkv", return_value=inventory(3)):
        with pytest.raises(audio_fixer.AudioTrackRemovalError, match="do not match"):
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    command.assert_not_called()


@pytest.mark.parametrize("free", [0, None])
def test_capacity_failure_precedes_output_creation(remux, free):
    source, backup, command = remux
    with (
        patch.object(audio_fixer.shutil, "disk_usage", return_value=SimpleNamespace(free=free),
                     side_effect=OSError() if free is None else None) as usage,
        patch.object(audio_fixer.tempfile, "mkstemp") as create,
        pytest.raises(audio_fixer.AudioTrackRemovalError, match="free space"),
    ):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0], keep_backup=False)
    usage.assert_called_once_with(source.parent)
    create.assert_not_called()
    command.assert_not_called()
    assert source.read_bytes() == b"original"
    assert not backup.exists()


def test_no_op_skips_capacity_check(remux):
    source, _, command = remux
    with patch.object(audio_fixer.shutil, "disk_usage") as usage:
        result = audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0, 1])
    assert not result.removed_track_indices
    usage.assert_not_called()
    command.assert_not_called()


@pytest.mark.parametrize("loss", ["video", "subtitles", "chapters", "wrong_audio"])
@pytest.mark.parametrize("keep_backup", [True, False])
def test_incomplete_output_is_discarded(remux, loss, keep_backup):
    source, backup, _ = remux
    output = inventory(1)
    if loss == "chapters":
        output.chapters[0] -= 1
    elif loss == "wrong_audio":
        output.audio[0] = ("audio", 1)
    else:
        output.other_tracks.pop(0 if loss == "video" else 1)
    with (
        patch.object(audio_fixer, "_probe_mkv", side_effect=[inventory(2), output]),
        pytest.raises(audio_fixer.AudioTrackRemovalError, match="failed verification"),
    ):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0], keep_backup=keep_backup)
    assert source.read_bytes() == b"original"
    assert not backup.exists()
    assert not list(source.parent.glob(".trackhound-*"))


def test_copy_fallback_never_clobbers_a_new_restore_target(tmp_path, monkeypatch):
    from app.core import recovery
    source = tmp_path / "verified.tmp"
    source.write_bytes(b"restored content")
    destination = tmp_path / "movie.mkv"
    def unsupported(*args):
        raise OSError("no hard links on this share")
    monkeypatch.setattr(recovery.os, "link", unsupported)
    copy = recovery.shutil.copyfileobj
    def check_mode(stream, dest, **kwargs):
        if recovery.os.name == "posix":
            assert destination.stat().st_mode & 0o077 == 0
        copy(stream, dest, **kwargs)
    monkeypatch.setattr(recovery.shutil, "copyfileobj", check_mode)
    recovery.preserve_exclusive(source, destination)
    assert destination.read_bytes() == source.read_bytes()
    assert not destination.samefile(source)
    destination.write_bytes(b"new external file")
    with pytest.raises(FileExistsError):
        recovery.preserve_exclusive(source, destination)
    assert destination.read_bytes() == b"new external file"


@pytest.mark.parametrize("cached", [dict(language_raw=None), dict(is_default=False)])
def test_native_metadata_disagreement_blocks_selection(monkeypatch, cached):
    probe = audio_fixer._Inventory([0], [("audio", "AAC", "eng", None)], [], [], (True,))
    monkeypatch.setattr(audio_fixer, "_probe_mkv", lambda *_: probe)
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="differs"):
        audio_fixer.verify_inventory("fixture.mkv", [dict(index=0, **cached)], [0])


def test_remux_cannot_drop_retained_default(remux):
    from dataclasses import replace
    source, backup, _ = remux
    probes = [replace(inventory(2), defaults=(True, False)), replace(inventory(1), defaults=(False,))]
    with patch.object(audio_fixer, "_probe_mkv", side_effect=probes):
        with pytest.raises(audio_fixer.AudioTrackRemovalError, match="verification"):
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == b"original" and not backup.exists()
