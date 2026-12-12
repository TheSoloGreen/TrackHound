"""Test CI and runtime pin the same packages and distribution hashes."""
from pathlib import Path
import re


def entries(name):
    data = (Path(__file__).parents[1] / name).read_text(encoding="utf-8")
    records = [line for line in data.replace("\\\n", "").splitlines() if line and not line.startswith("#")]
    assert records
    for line in records:
        assert re.match(r"^[\w.-]+==[^ ]+", line)
        assert re.search(r"--hash=sha256:[a-f0-9]{64}", line)
    return set(records)


def test_runtime_pins_and_hashes_match_test_environment():
    assert entries("requirements.txt") <= entries("requirements-dev.txt")
