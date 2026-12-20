"""Kill and reap actual disposable processes, not just mocked timeouts."""

import asyncio
import subprocess
import sys

import pytest

from app.core import analyzer
from app.core.job_context import JobExecution, current_job


@pytest.fixture
def sleeping_probe(monkeypatch):
    real_popen = subprocess.Popen
    children = []

    def start(*_, **kwargs):
        process = real_popen([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs)
        children.append(process)
        return process
    monkeypatch.setattr(analyzer.subprocess, "Popen", start)
    return children


def test_probe_deadline_kills_and_reaps_child(sleeping_probe, monkeypatch):
    monkeypatch.setattr(analyzer, "PROBE_TIMEOUT_SECONDS", 0.1)
    with pytest.raises(analyzer.AudioAnalysisError, match="deadline"):
        analyzer.AudioAnalyzer().analyze("/disposable.mkv")
    assert len(sleeping_probe) == 2 and all(child.poll() is not None for child in sleeping_probe)


@pytest.mark.asyncio
async def test_cancellation_interrupts_probe_without_blocking_loop(sleeping_probe):
    execution = JobExecution(1, 1)
    token = current_job.set(execution)
    try:
        task = asyncio.create_task(asyncio.to_thread(analyzer.AudioAnalyzer().analyze, "/disposable.mkv"))
        for _ in range(100):
            if sleeping_probe:
                break
            await asyncio.sleep(0.01)
        execution.cancelled.set()
        with pytest.raises(analyzer.AudioAnalysisError, match="cancelled"):
            await asyncio.wait_for(task, timeout=3)
        assert sleeping_probe[0].poll() is not None
    finally:
        current_job.reset(token)


def test_probe_can_start_outside_backend_directory(tmp_path, monkeypatch):
    import wave
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    if not analyzer.AudioAnalyzer()._check_mediainfo():
        pytest.skip("libmediainfo unavailable")
    with wave.open("test.wav", "wb") as output:
        output.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        output.writeframes(bytes(16000))
    result = analyzer.AudioAnalyzer().analyze("test.wav")
    assert len(result["audio_tracks"]) == 1 and not result.get("error")


def test_retry_uses_longer_deadline_and_only_retries_timeout(monkeypatch):
    from unittest.mock import Mock
    reader = analyzer.AudioAnalyzer()
    probe = Mock(side_effect=[analyzer.ProbeTimeout(), {"audio_tracks": []}])
    monkeypatch.setattr(reader, "_probe", probe)
    assert reader.analyze("test.mkv") == {"audio_tracks": []}
    assert [call.args[1] for call in probe.call_args_list] == [60, 120]
    probe.reset_mock()
    probe.side_effect = analyzer.AudioAnalysisError("cancelled")
    with pytest.raises(analyzer.AudioAnalysisError, match="cancelled"):
        reader.analyze("test.mkv")
    probe.assert_called_once()
