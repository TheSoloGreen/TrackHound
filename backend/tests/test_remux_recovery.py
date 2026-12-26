"""Exercise remux failures using isolated files and injected filesystem errors."""

import errno
import os
import shutil
from pathlib import Path
from unittest.mock import patch
import subprocess
import sys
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


@pytest.mark.parametrize("kind", ["file", "hardlink", pytest.param("symlink", marks=pytest.mark.skipif(
    os.name == "nt", reason="symlink privilege"))])
def test_staging_never_truncates_existing_destinations(tmp_path, kind):
    from app.core.recovery import copy_working_file
    source = tmp_path / "movie.mkv"
    target = tmp_path / "other.mkv"
    work = tmp_path / "default.tmp"
    source.write_bytes(b"source")
    target.write_bytes(b"keep")
    if kind == "file":
        work.write_bytes(b"keep")
    elif kind == "hardlink":
        work.hardlink_to(target)
    else:
        work.symlink_to(target)
    with pytest.raises(FileExistsError):
        copy_working_file(source, work)
    assert work.read_bytes() == target.read_bytes() == b"keep"
    assert source.read_bytes() == b"source"


@pytest.mark.parametrize("operation", ["default", "removal"])
def test_staged_swap_during_probe_is_never_published(remux, operation):
    from dataclasses import replace
    source, backup, command = remux
    command.side_effect = lambda *args, **kwargs: None
    attempted_swap = False

    def probe(path):
        nonlocal attempted_swap
        if Path(path) == source:
            return inventory(2)
        swapped = source.with_suffix(".swap")
        swapped.write_bytes(b"different content")
        attempted_swap = True
        swapped.replace(path)
        return replace(inventory(2), defaults=(False, True)) if operation == "default" else inventory(1)

    # Windows can prevent the swap while the staged handle is pinned.
    failure = "Staged output changed"
    if os.name == "nt":
        failure += "|Synchronizing the staged MKV.*EACCES"
    with patch.object(audio_fixer, "_probe_mkv", side_effect=probe), patch.object(shutil, "which", return_value="tool"):
        if operation == "default":
            with pytest.raises(audio_fixer.AudioTrackRemovalError, match=failure):
                audio_fixer.set_default_track_by_index(str(source), TRACKS, 1, raise_on_error=True)
        else:
            command.side_effect = lambda cmd, **kw: Path(cmd[2]).write_bytes(b"staged")
            with pytest.raises(audio_fixer.AudioTrackRemovalError, match=failure):
                audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert attempted_swap
    assert source.read_bytes() == b"original" and not backup.exists()


def _tick(path):
    info = path.stat()
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))


@pytest.mark.parametrize("rewrite", [False, True])
def test_first_post_writer_open_refreshes_mtime(remux, monkeypatch, rewrite):
    source, backup, command = remux
    native_open = os.open
    refreshed = []

    def refresh(path, flags, *args, **kwargs):
        fd = native_open(path, flags, *args, **kwargs)
        if command.called and not refreshed and Path(path) == Path(command.call_args.args[0][2]):
            refreshed.append(path)
            if rewrite:
                Path(path).write_bytes(b"x" * Path(path).stat().st_size)
            _tick(Path(path))
        return fd

    monkeypatch.setattr(os, "open", refresh)
    with patch.object(audio_fixer, "_digest", wraps=audio_fixer._digest) as fingerprint:
        if rewrite:
            with pytest.raises(audio_fixer.AudioTrackRemovalError, match="content changed"):
                audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
            assert source.read_bytes() == b"original" and not backup.exists()
            assert audio_fixer._probe_mkv.call_count == 1
        else:
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
            assert source.read_bytes() == b"verified remux" and backup.read_bytes() == b"original"
        assert refreshed and fingerprint.call_count == 2


@pytest.mark.skipif(os.name == "nt", reason="Windows locks the pinned file against replacement")
def test_writer_path_swap_preserves_unrelated_file(remux):
    source, backup, command = remux

    def swap(cmd, **kwargs):
        Path(cmd[2]).write_bytes(b"verified remux")
        unrelated = source.with_suffix(".other")
        unrelated.write_bytes(b"unrelated data")
        unrelated.replace(cmd[2])

    command.side_effect = swap
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="writer close: .*(inode|link count)"):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == b"original" and not backup.exists()
    remaining, = source.parent.glob(".trackhound-*.mkv")
    assert remaining.read_bytes() == b"unrelated data"


@pytest.mark.parametrize("rewrite", [False, True])
def test_copy_permission_open_refresh_requires_identical_source(tmp_path, monkeypatch, rewrite):
    from app.core import recovery
    source = tmp_path / "episode.mkv"
    source.write_bytes(b"original")
    work = tmp_path / "default.tmp"
    native_open = Path.open
    refreshed = []

    def refresh(path, *args, **kwargs):
        if path == work and args == ("rb",) and not refreshed:
            refreshed.append(path)
            if rewrite:
                path.write_bytes(b"modified")
            _tick(path)
        return native_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", refresh)
    if rewrite:
        with pytest.raises(OSError, match="differs from original"):
            recovery.copy_working_file(source, work)
    else:
        assert recovery.copy_working_file(source, work) == recovery.identity(work)
        assert work.read_bytes() == b"original"
    assert refreshed and source.read_bytes() == b"original"


def test_same_size_rewrite_before_first_hash_read_aborts(remux, monkeypatch):
    source, backup, _ = remux
    digest = audio_fixer._digest

    def rewrite(stream, size):
        path, = source.parent.glob(".trackhound-*.mkv")
        path.write_bytes(b"x" * size)
        _tick(path)
        return digest(stream, size)

    monkeypatch.setattr(audio_fixer, "_digest", rewrite)
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="after hash: mtime_ns"):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert audio_fixer._probe_mkv.call_count == 1
    assert source.read_bytes() == b"original" and not backup.exists()


def test_rewrite_hidden_by_identical_timestamp_is_rejected_before_publication(remux, monkeypatch):
    source, backup, command = remux
    digest = audio_fixer._digest
    reads = []

    def rewrite(stream, size):
        result = digest(stream, size)
        if not reads:
            path, = source.parent.glob(".trackhound-*.mkv")
            info = path.stat()
            path.write_bytes(b"x" * size)
            os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
            assert path.stat().st_mtime_ns == info.st_mtime_ns
        reads.append(result)
        return result

    monkeypatch.setattr(audio_fixer, "_digest", rewrite)
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="content changed"):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert len(reads) == 2 and reads[0] != reads[1] and command.call_count == 1
    assert source.read_bytes() == b"original" and not backup.exists()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux anonymous verification file")
@pytest.mark.parametrize("operation", ["removal", "default"])
def test_initial_hash_mtime_requires_independent_edit_and_stable_read(remux, monkeypatch, caplog, operation):
    from dataclasses import replace
    source, backup, command = remux
    digest = audio_fixer._digest
    reads = []

    def refresh(stream, size):
        result = digest(stream, size)
        reads.append(result)
        if len(reads) == 1:
            _tick(Path(command.call_args.args[0][2 if operation == "removal" else 1]))
        return result

    monkeypatch.setattr(audio_fixer, "_digest", refresh)
    if operation == "removal":
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
        first, second = [call.args[0] for call in command.call_args_list]
        assert first[2] != second[2] and first[3:] == second[3:]
        assert "--deterministic" in first
    else:
        def write(cmd, **kwargs):
            assert Path(cmd[1]).read_bytes() == b"original"
            Path(cmd[1]).write_bytes(b"verified remux")
        command.side_effect = write
        with (patch.object(shutil, "which", return_value="tool"),
              patch.object(audio_fixer, "_probe_mkv", side_effect=[inventory(2), replace(inventory(2), defaults=(False, True))])):
            assert audio_fixer.set_default_track_by_index(str(source), TRACKS, 1, raise_on_error=True)
    assert command.call_count == 2 and len(reads) == 3 and len(set(reads)) == 1
    assert source.read_bytes() == b"verified remux" and backup.read_bytes() == b"original"
    assert "verified by independent edit" in caplog.text
    assert not list(source.parent.glob(".trackhound-*"))


@pytest.mark.skipif(sys.platform != "linux", reason="Linux anonymous verification file")
@pytest.mark.parametrize("fault", ["rewrite", "source", "unstable", "size", "link", "reproduction"])
def test_initial_hash_drift_does_not_bypass_edit_checks(remux, monkeypatch, fault):
    source, backup, command = remux
    digest = audio_fixer._digest
    writes = []
    run = command.side_effect

    def writer(cmd, **kwargs):
        writes.append(Path(cmd[2]))
        run(cmd, **kwargs)
        if len(writes) == 2 and fault == "reproduction":
            writes[-1].write_bytes(b"!" * writes[-1].stat().st_size)

    def refresh(stream, size):
        result = digest(stream, size)
        if len(writes) == 1:
            _tick(writes[0])
            if fault == "rewrite":
                writes[0].write_bytes(b"x" * size)
                _tick(writes[0])  # Keep this case on the independent-edit path even on coarse clocks.
            elif fault == "size":
                writes[0].write_bytes(b"tiny")
            elif fault == "source":
                _tick(source)
            elif fault == "link":
                source.with_suffix(".link").hardlink_to(writes[0])
        elif fault == "unstable":
            _tick(writes[0])
        return result

    command.side_effect = writer
    monkeypatch.setattr(audio_fixer, "_digest", refresh)
    with pytest.raises(audio_fixer.AudioTrackRemovalError):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert command.call_count == (1 if fault in ("link", "size", "source") else 2)
    assert audio_fixer._probe_mkv.call_count == 1
    assert source.read_bytes() == b"original" and not backup.exists()
    assert not list(source.parent.glob(".trackhound-*"))


@pytest.mark.skipif(sys.platform != "linux", reason="Linux pinned output descriptor")
@pytest.mark.parametrize("fault", ["anonymous", "linked", "unstable", "unavailable"])
def test_independent_verification_requires_anonymous_stable_file(remux, monkeypatch, fault):
    source, backup, command = remux
    digest = audio_fixer._digest
    run = command.side_effect
    named = source.with_suffix(".other")
    named.write_bytes(b"unrelated")
    if fault == "linked":
        monkeypatch.setattr(audio_fixer.tempfile, "TemporaryFile", lambda **kw: named.open("r+b"))
    if fault == "unavailable":
        def denied(**kwargs):
            raise PermissionError(errno.EACCES, "cannot create a temporary file")
        monkeypatch.setattr(audio_fixer.tempfile, "TemporaryFile", denied)

    def writer(cmd, **kwargs):
        if command.call_count == 2:
            fd, = kwargs["pass_fds"]
            assert cmd[2] == f"/proc/self/fd/{fd}" and os.fstat(fd).st_nlink == 0
            assert not list(source.parent.glob(".trackhound-check-*"))
        run(cmd, **kwargs)

    def refresh(stream, size):
        value = digest(stream, size)
        if command.call_count == 1:
            _tick(Path(command.call_args.args[0][2]))
        elif fault == "unstable" and os.fstat(stream.fileno()).st_nlink == 0:
            _tick(Path(command.call_args.args[0][2]))
        return value

    command.side_effect = writer
    monkeypatch.setattr(audio_fixer, "_digest", refresh)
    if fault == "anonymous":
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
        assert command.call_count == 2 and backup.read_bytes() == b"original"
    else:
        with pytest.raises(audio_fixer.AudioTrackRemovalError, match={
            "linked": "link count", "unstable": "reference hash: mtime_ns", "unavailable": "EACCES",
        }[fault]):
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
        assert source.read_bytes() == b"original" and not backup.exists()
    assert named.read_bytes() == b"unrelated"


def test_timestamp_settles_before_single_probe_with_matching_content(remux, monkeypatch, caplog):
    source, backup, _ = remux
    events = []
    def settle(_):
        path, = source.parent.glob(".trackhound-*.mkv")
        if not events:
            _tick(path)
        events.append("wait")
    monkeypatch.setattr(audio_fixer.time, "sleep", settle)
    with patch.object(audio_fixer, "_digest", wraps=audio_fixer._digest) as fingerprint:
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
        assert fingerprint.call_count == 2
    assert events == ["wait", "wait"]
    assert audio_fixer._probe_mkv.call_count == 2  # original and staged, once each
    assert "mtime settling" in caplog.text
    assert source.read_bytes() == b"verified remux" and backup.read_bytes() == b"original"


@pytest.mark.parametrize("fault", ["unstable", "size", "same-size", "linked"])
def test_unsafe_settling_never_reaches_probe(remux, monkeypatch, fault):
    source, backup, _ = remux
    calls = []
    def settle(_):
        path, = source.parent.glob(".trackhound-*.mkv")
        if fault == "unstable":
            _tick(path)
        elif not calls:
            if fault == "linked":
                source.with_suffix(".extra").hardlink_to(path)
            else:
                path.write_bytes(b"x" * (path.stat().st_size if fault == "same-size" else 1))
                _tick(path)
        calls.append(1)
    monkeypatch.setattr(audio_fixer.time, "sleep", settle)
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match={
        "unstable": "did not stabilize", "size": "size", "same-size": "content changed", "linked": "link count",
    }[fault]):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert len(calls) <= 5 and audio_fixer._probe_mkv.call_count == 1
    assert source.read_bytes() == b"original" and not backup.exists()


def test_timestamp_change_during_probe_still_aborts_with_diagnostics(remux, caplog):
    source, backup, _ = remux
    def probe(path):
        if Path(path) == source:
            return inventory(2)
        _tick(Path(path))
        return inventory(1)
    with patch.object(audio_fixer, "_probe_mkv", side_effect=probe), pytest.raises(
            audio_fixer.AudioTrackRemovalError, match="after probe: mtime_ns"):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert "expected=" in caplog.text and "actual=" in caplog.text
    assert source.read_bytes() == b"original" and not backup.exists()


def test_default_directory_creation_denied_reports_stage(remux):
    source, backup, _ = remux
    with (patch.object(shutil, "which", return_value="tool"),
          patch.object(audio_fixer.tempfile, "TemporaryDirectory", side_effect=PermissionError(errno.EACCES, "blocked")),
          pytest.raises(audio_fixer.AudioTrackRemovalError, match="Creating the working directory.*EACCES")):
        audio_fixer.set_default_track_by_index(str(source), TRACKS, 1, raise_on_error=True)
    assert source.read_bytes() == b"original" and not backup.exists()


def test_cleanup_error_after_default_edit_preserves_success(remux, caplog):
    from dataclasses import replace
    source, backup, command = remux
    command.side_effect = lambda cmd, **kw: Path(cmd[1]).write_bytes(b"edited")
    with (patch.object(shutil, "which", return_value="tool"),
          patch.object(audio_fixer, "_probe_mkv", side_effect=[inventory(2), replace(inventory(2), defaults=(False, True))]),
          patch.object(audio_fixer.tempfile.TemporaryDirectory, "cleanup", side_effect=OSError(errno.EIO, "cleanup"))):
        assert audio_fixer.set_default_track_by_index(str(source), TRACKS, 1, raise_on_error=True)
    assert "Could not clean up working directory" in caplog.text
    assert source.read_bytes() == b"edited" and backup.read_bytes() == b"original"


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


def test_backup_avoids_unreliable_link_identity_and_survives_refresh(remux, monkeypatch):
    source, backup, _ = remux
    native = os.open
    refreshed = []

    def reopen(path, flags, *args, **kwargs):
        fd = native(path, flags, *args, **kwargs)
        if Path(path) == backup and not (flags & os.O_CREAT):
            _tick(backup)
            refreshed.append(True)
        return fd

    monkeypatch.setattr(os, "link", lambda *_: pytest.fail("backup must be independent"))
    monkeypatch.setattr(os, "open", reopen)
    audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert refreshed and source.read_bytes() == b"verified remux"
    assert backup.read_bytes() == b"original" and backup.stat().st_nlink == 1


@pytest.mark.parametrize("fault", ["corrupt", "truncated", "error"])
def test_unverified_backup_blocks_install_with_diagnostics(remux, monkeypatch, caplog, fault):
    source, backup, _ = remux

    def broken_copy(stream, dest, **kwargs):
        dest.write(b"modified" if fault == "corrupt" else b"part")
        if fault == "error":
            raise OSError("private native error")

    monkeypatch.setattr(shutil, "copyfileobj", broken_copy)
    token = audio_fixer.current_job.set(SimpleNamespace(job_id=22))
    try:
        with patch.object(audio_fixer, "checkpoint"), pytest.raises(audio_fixer.AudioTrackRemovalError) as error:
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    finally:
        audio_fixer.current_job.reset(token)
    stage, detail = {"corrupt": ("byte comparison", "content differs"),
                     "truncated": ("sync", "size"), "error": ("copy", "unnumbered OS error")}[fault]
    assert detail in str(error.value) and "stage: " + stage in str(error.value)
    assert "private native error" not in str(error.value)
    assert "job=22 backup stage=" + stage in caplog.text and "Traceback" in caplog.text
    assert source.read_bytes() == b"original" and backup.exists()


def test_default_edit_reports_refreshed_identity_to_scanner(remux, monkeypatch, caplog):
    from dataclasses import replace
    source, backup, command = remux
    command.side_effect = lambda cmd, **kw: Path(cmd[1]).write_bytes(b"edited")
    preserve = audio_fixer.preserve_exclusive

    def refresh(*args):
        saved = preserve(*args)
        staged, = source.parent.glob(".trackhound-*/default.tmp")
        _tick(staged)
        return saved

    monkeypatch.setattr(audio_fixer, "preserve_exclusive", refresh)
    reported = []
    with (patch.object(shutil, "which", return_value="tool"),
          patch.object(audio_fixer, "_probe_mkv", side_effect=[inventory(2), replace(inventory(2), defaults=(False, True))])):
        assert audio_fixer.set_default_track_by_index(
            str(source), TRACKS, 1, verified_output=reported, raise_on_error=True)
    assert reported == audio_fixer.identity(source)
    assert source.read_bytes() == b"edited" and backup.read_bytes() == b"original"
    assert "verified by SHA-256" in caplog.text


@pytest.mark.parametrize("fault,reason", [
    ("rewrite", "SHA-256 mismatch"), ("resize", "size"), ("linked", "link count"),
    ("during_read", "after final hash"), ("second_refresh", "before replacement: mtime_ns"),
    ("source", "File changed"), ("backup", "File changed"), ("journal", "Rechecking files"),
])
def test_late_refresh_never_bypasses_safety_checks(remux, monkeypatch, fault, reason):
    source, backup, _ = remux
    writes = []
    digest = audio_fixer._digest

    def staged():
        path, = source.parent.glob(".trackhound-*.mkv")
        return path

    def checkpoint(stage, *args, **kwargs):
        if stage != "replacing":
            return
        path = staged()
        writes.append(kwargs["output"])
        if len(writes) == 1:
            if fault == "rewrite":
                path.write_bytes(b"x" * path.stat().st_size)
            elif fault == "resize":
                path.write_bytes(b"x")
            elif fault == "linked":
                source.with_suffix(".extra").hardlink_to(path)
            _tick(path)
        elif fault == "second_refresh":
            _tick(path)
        elif fault == "journal":
            raise OSError("journal unavailable")
        elif fault in ("source", "backup"):
            _tick(source if fault == "source" else backup)

    def read(stream, size):
        result = digest(stream, size)
        if writes and fault == "during_read":
            _tick(staged())
        return result

    monkeypatch.setattr(audio_fixer, "checkpoint", checkpoint)
    monkeypatch.setattr(audio_fixer, "_digest", read)
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match=reason):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == backup.read_bytes() == b"original"
    assert 1 <= len(writes) <= 2


def test_replaced_backup_aborts_before_publication(remux, monkeypatch):
    source, backup, _ = remux

    def checkpoint(stage, *args, **kwargs):
        if stage == "replacing":
            other = source.with_suffix(".other")
            other.write_bytes(b"external")
            other.replace(backup)

    monkeypatch.setattr(audio_fixer, "checkpoint", checkpoint)
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="changed before replacement"):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == b"original" and backup.read_bytes() == b"external"


def test_preflight_includes_independent_backup(remux, monkeypatch):
    source, backup, command = remux
    free = 64 * 1024 * 1024 + source.stat().st_size
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=free))
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="free space"):
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    command.assert_not_called()
    assert not backup.exists()


def test_missing_restore_cannot_overwrite_racing_target(tmp_path):
    from app.core import recovery
    staged = tmp_path / "restore.tmp"
    staged.write_bytes(b"verified")
    target = tmp_path / "movie.mkv"
    target.write_bytes(b"external")
    with pytest.raises(FileExistsError):
        recovery._install_missing(staged, target, recovery.identity(staged))
    assert target.read_bytes() == b"external" and staged.read_bytes() == b"verified"


@pytest.mark.skipif(os.name != "posix", reason="POSIX no-replace fallback")
def test_missing_restore_without_atomic_support_leaves_no_partial_target(tmp_path, monkeypatch):
    import ctypes
    from app.core import recovery
    target = tmp_path / "movie.mkv"
    backup = tmp_path / "movie.mkv.bak"
    staged = tmp_path / "restore.tmp"
    backup.write_bytes(b"original")
    staged.write_bytes(backup.read_bytes())

    def partial(src, dest, **kwargs):
        dest.write(b"part")
        raise OSError(errno.ENOSPC, "disk full")

    with monkeypatch.context() as m:
        m.setattr(ctypes, "CDLL", lambda *a, **kw: SimpleNamespace())
        m.setattr(os, "link", lambda *_: (_ for _ in ()).throw(OSError(errno.ENOTSUP, "unsupported")))
        m.setattr(shutil, "copyfileobj", partial)
        with pytest.raises(OSError) as error:
            recovery._install_missing(staged, target, recovery.identity(staged))
    assert error.value.errno == errno.ENOTSUP
    assert not target.exists() and backup.read_bytes() == staged.read_bytes() == b"original"


def test_exclusive_copy_never_clobbers_a_new_restore_target(tmp_path, monkeypatch):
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


@pytest.mark.parametrize("retained", [True, False])
def test_remux_cannot_change_retained_default(remux, retained):
    from dataclasses import replace
    source, backup, _ = remux
    probes = [replace(inventory(2), defaults=(retained, not retained)), replace(inventory(1), defaults=(not retained,))]
    with patch.object(audio_fixer, "_probe_mkv", side_effect=probes):
        with pytest.raises(audio_fixer.AudioTrackRemovalError, match="verification"):
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == b"original" and not backup.exists()


def test_equal_modes_do_not_require_chmod_even_on_backup_copy(remux, monkeypatch):
    source, backup, _ = remux
    source.chmod(0o600)  # mkstemp and the exclusive backup both use 0600
    with monkeypatch.context() as m:
        m.setattr(os, "link", lambda *_: (_ for _ in ()).throw(OSError(errno.ENOTSUP, "no links")))
        m.setattr(os, "chmod", lambda *_: pytest.fail("unnecessary chmod"))
        if hasattr(os, "fchmod"):
            m.setattr(os, "fchmod", lambda *_: pytest.fail("unnecessary fchmod"))
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert source.read_bytes() == b"verified remux"
    assert backup.read_bytes() == b"original"
    assert not source.samefile(backup)


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_required_mode_change_denied_fails_before_backup(remux, caplog):
    source, backup, _ = remux
    source.chmod(0o640)
    with patch.object(os, "fchmod", side_effect=PermissionError(errno.EPERM, "denied")):
        with pytest.raises(audio_fixer.AudioTrackRemovalError, match="Matching remux output permissions.*EPERM") as error:
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert "backup" not in str(error.value)
    assert "errno=1 (EPERM)" in caplog.text and "PermissionError" in caplog.text
    assert source.read_bytes() == b"original" and not backup.exists()
    assert not list(source.parent.glob(".trackhound-*"))


@pytest.mark.parametrize("failure", ["backup", "replace"])
def test_distinguish_backup_and_replace_failures(remux, failure):
    source, backup, _ = remux
    target = "app.core.audio_fixer.preserve_exclusive" if failure == "backup" else "pathlib.Path.replace"
    stage = "exclusive backup" if failure == "backup" else "Atomic replacement"
    with patch(target, side_effect=OSError(errno.EIO, "internal diagnostics only")):
        with pytest.raises(audio_fixer.AudioTrackRemovalError, match=stage + ".*EIO") as error:
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert "internal diagnostics" not in str(error.value)
    assert source.read_bytes() == b"original"
    assert backup.exists() == (failure == "replace")
    if backup.exists():
        assert backup.read_bytes() == b"original"


@pytest.mark.parametrize("step", ["copyfileobj", pytest.param("copystat", marks=pytest.mark.skipif(
    os.name != "posix", reason="POSIX metadata"))])
def test_work_copy_io_errors_remain_fatal(tmp_path, step):
    source = tmp_path / "movie.mkv"
    source.write_bytes(b"original")
    with (patch.object(audio_fixer, "verify_inventory", return_value=inventory(2)),
          patch.object(shutil, "which", return_value="tool"),
          patch.object(shutil, step, side_effect=OSError(errno.EIO, "failure")),
          patch.object(subprocess, "run") as native,
          pytest.raises(audio_fixer.AudioTrackRemovalError, match="default-audio working copy.*EIO")):
        audio_fixer.set_default_track_by_index(str(source), TRACKS, 1, raise_on_error=True)
    native.assert_not_called()
    assert source.read_bytes() == b"original" and list(tmp_path.iterdir()) == [source]


@pytest.mark.skipif(any(not shutil.which(tool) for tool in ("ffmpeg", "mkvmerge", "mkvpropedit")),
                    reason="native media tools")
def test_portuguese_default_and_english_second_on_fixed_mode_share(tmp_path, monkeypatch):
    source = tmp_path / "Episode with spaces.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=1",
                    "-f", "lavfi", "-i", "sine=440:d=1", "-f", "lavfi", "-i", "sine=880:d=1",
                    "-map", "0", "-map", "1", "-map", "2", "-metadata:s:a:0", "language=por",
                    "-metadata:s:a:1", "language=eng", "-c:a", "eac3", "-ac", "6",
                    "-disposition:a:0", "default", "-disposition:a:1", "0", str(source)],
                   check=True, timeout=30)
    flags = tmp_path / "flags.mkv"
    original = source.read_bytes()
    flags.write_bytes(original)
    source.chmod(0o600)
    tracks = [dict(index=0, language_raw="pt-BR", channels=6, is_default=True),
              dict(index=1, language_raw="en-US", channels=6, is_default=False)]
    with monkeypatch.context() as m:
        def denied(*args, **kwargs):
            raise PermissionError(errno.EPERM, "not the owner")
        m.setattr(os, "utime", denied)
        assert audio_fixer.set_default_track_by_index(str(flags), tracks, 1, raise_on_error=True)
        m.setattr(os, "chmod", denied)
        result = audio_fixer.remove_unwanted_audio_tracks(str(source), tracks, [1])
    assert result.kept_track_indices == [1] and result.removed_track_indices == [0]
    assert [a[2] for a in audio_fixer._probe_mkv(str(source)).audio] == ["eng"]
    assert audio_fixer._probe_mkv(str(flags)).defaults == (False, True)
    assert Path(result.backup_path).read_bytes() == flags.with_suffix(".mkv.bak").read_bytes() == original
    assert not list(tmp_path.glob(".trackhound-*"))


@pytest.mark.parametrize("delta,backup_drift", [(432_294_900, False), (458_898_100, True), (0, True)])
def test_rename_mtime_is_bound_to_both_checksums_and_journal(remux, monkeypatch, delta, backup_drift):
    from app.core import recovery
    source, backup, _ = remux
    rename = Path.replace
    saved = {}
    reads = []
    verify = recovery._verify_digest

    def install(path, dest):
        result = rename(path, dest)
        assert dest == source
        info = dest.stat()
        os.utime(dest, ns=(info.st_atime_ns, info.st_mtime_ns + delta))
        if backup_drift:
            _tick(backup)
        return result

    def check(stream, digest, label):
        reads.append(label)
        return verify(stream, digest, label)

    monkeypatch.setattr(Path, "replace", install)
    monkeypatch.setattr(recovery, "_verify_digest", check)
    monkeypatch.setattr(audio_fixer, "checkpoint", lambda stage, *a, **kw: saved.update({stage: kw}))
    audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert reads == ["installed output", "installed backup"]
    assert saved["completed"]["output"] == recovery.identity(source)
    assert saved["completed"]["backup_identity"] == recovery.identity(backup)
    assert saved["completed"]["output"][3] - saved["replacing"]["output"][3] == delta
    assert source.read_bytes() == b"verified remux" and backup.read_bytes() == b"original"


@pytest.mark.parametrize("fault", ["output", "backup", "size", "linked", "swapped", "second_timestamp", "second_open", "io",
                                   "unchanged_time_output", "unchanged_time_backup"])
def test_rename_verification_never_accepts_unstable_files(remux, monkeypatch, caplog, fault):
    from app.core import recovery
    source, backup, _ = remux
    rename, verify = Path.replace, recovery._verify_digest
    stages = []
    native_open = os.open

    def open_file(path, flags, *args, **kwargs):
        fd = native_open(path, flags, *args, **kwargs)
        if fault == "second_open" and Path(path) == source and stages[-1:] == ["replacing"]:
            _tick(source)
        return fd

    def install(path, dest):
        result = rename(path, dest)
        if not fault.startswith("unchanged_time"):
            _tick(source)
        if fault.endswith(("output", "backup")):
            victim = source if fault.endswith("output") else backup
            info = victim.stat()
            victim.write_bytes(b"X" * info.st_size)
            os.utime(victim, ns=(info.st_atime_ns, info.st_mtime_ns))
        elif fault == "size":
            source.write_bytes(b"short")
        elif fault == "linked":
            source.with_suffix(".link").hardlink_to(backup)
        elif fault == "swapped":
            other = source.with_suffix(".swap")
            other.write_bytes(source.read_bytes())
            rename(other, source)
        return result

    def check(stream, digest, label):
        if fault == "io":
            raise OSError(errno.EIO, "private share error")
        verify(stream, digest, label)
        if fault == "second_timestamp" and label == "installed backup":
            _tick(source)

    monkeypatch.setattr(Path, "replace", install)
    monkeypatch.setattr(os, "open", open_file)
    monkeypatch.setattr(recovery, "_verify_digest", check)
    monkeypatch.setattr(audio_fixer, "checkpoint", lambda stage, *a, **kw: stages.append(stage))
    with pytest.raises(audio_fixer.AudioTrackRemovalError, match="file was replaced") as error:
        audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0])
    assert "private share error" not in str(error.value)
    assert "post-replacement verification failed" in caplog.text and "expected_output=" in caplog.text
    assert stages == ["writing", "replacing"]
    assert source.exists() and backup.exists()
    if not fault.endswith("backup"):
        assert backup.read_bytes() == b"original"


@pytest.mark.parametrize("tamper", ["output", "backup", "inode", "linked"])
def test_post_install_timestamp_requires_identical_files(tmp_path, tamper):
    import hashlib
    from fastapi import HTTPException
    from app.core import recovery
    source = tmp_path / "movie.mkv"
    backup = tmp_path / "movie.mkv.bak"
    source.write_bytes(b"edited")
    backup.write_bytes(b"original")
    evidence = dict(output=recovery.identity(source), backup_identity=recovery.identity(backup),
                    output_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                    backup_sha256=hashlib.sha256(backup.read_bytes()).hexdigest())
    entry = SimpleNamespace(path=str(source), evidence=evidence, job_id=31)
    path = backup if tamper == "backup" else source
    if tamper == "inode":
        other = tmp_path / "other"
        other.write_bytes(path.read_bytes())
        other.replace(path)
    elif tamper == "linked":
        (tmp_path / "link").hardlink_to(path)
    else:
        path.write_bytes(b"x" * path.stat().st_size)
    _tick(path)
    with pytest.raises(HTTPException) as error:
        recovery.verify_install(entry, evidence["output"], recovery.identity(source))
    assert error.value.status_code == 409
    assert source.exists() and backup.exists()


def test_combined_edit_requires_kept_default_and_verified_tags(remux):
    source, backup, command = remux
    for changes in (dict(default_index=1), dict(languages={0: "en"})):
        with pytest.raises(audio_fixer.AudioTrackRemovalError):
            audio_fixer.remove_unwanted_audio_tracks(str(source), TRACKS, [0], **changes)
    command.assert_not_called()
    assert not backup.exists() and source.read_bytes() == b"original"


@pytest.mark.parametrize("fault", ["directory", "edited", "permissions"])
def test_cleanup_races_retain_backup(tmp_path, monkeypatch, fault):
    import hashlib
    import sys
    from fastapi import HTTPException
    from app.core import recovery
    if sys.platform != "linux":
        pytest.skip("Linux directory descriptors required")
    source = tmp_path / "movie.mkv"
    backup = tmp_path / "movie.mkv.bak"
    source.write_bytes(b"edited")
    backup.write_bytes(b"original")
    actual = recovery.identity(source)
    evidence = dict(output=actual, backup_identity=recovery.identity(backup), scanned=True,
                    original=actual, backup=str(backup), output_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                    backup_sha256=hashlib.sha256(backup.read_bytes()).hexdigest())
    entry = SimpleNamespace(path=str(source), evidence=evidence, id=1, stage="completed", kind="remove_audio")
    media = SimpleNamespace(source_identity=actual, analysis_version="current")
    monkeypatch.setattr(recovery.media_access, "MEDIA_ROOT", tmp_path)
    monkeypatch.setattr(recovery.get_settings(), "media_writes_enabled", True)
    check = recovery.check_content

    def race(path, *args, **kwargs):
        result = check(path, *args, **kwargs)
        if path.name == "original.bak":
            if fault == "directory":
                path.parent.rename(tmp_path / "saved")
                path.parent.mkdir()
                path.write_bytes(b"unrelated")
            elif fault == "permissions":
                path.parent.chmod(0o777)
            else:
                info = source.stat()
                source.write_bytes(b"change")
                os.utime(source, ns=(info.st_atime_ns, info.st_mtime_ns))
        return result

    monkeypatch.setattr(recovery, "check_content", race)
    with pytest.raises(HTTPException):
        recovery.delete_verified_backup(entry, media, actual)
    retained = [p.read_bytes() for p in tmp_path.rglob("original.bak")]
    assert b"original" in retained
    if fault == "directory":
        assert b"unrelated" in retained


@pytest.mark.asyncio
async def test_auto_edit_reconciles_timestamp_before_cleanup(tmp_path, monkeypatch):
    import hashlib
    from unittest.mock import AsyncMock
    from app.core import recovery, scanner
    source = tmp_path / "movie.mkv"
    backup = tmp_path / "movie.mkv.bak"
    source.write_bytes(b"edited")
    backup.write_bytes(b"original")
    output = recovery.identity(source)
    evidence = dict(output=output, backup_identity=recovery.identity(backup), target=0,
                    output_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                    backup_sha256=hashlib.sha256(backup.read_bytes()).hexdigest())
    entry = SimpleNamespace(path=str(source), evidence=evidence, job_id=31)
    _tick(source)
    _tick(backup)
    prepared = dict(stat=source.stat(), installed=output)
    worker = scanner.MediaScanner()
    monkeypatch.setattr(scanner, "current_job", SimpleNamespace(get=lambda: entry))
    monkeypatch.setattr(worker.analyzer, "analyze", lambda _: {"audio_tracks": [{"index": 0, "is_default": True}]})
    await worker._verify_automatic_edit(str(source), prepared, 1, SimpleNamespace(scalar=AsyncMock(return_value=entry)))
    assert entry.evidence["scanned"]
    assert entry.evidence["output"] == recovery.identity(source)
    assert entry.evidence["backup_identity"] == recovery.identity(backup)
