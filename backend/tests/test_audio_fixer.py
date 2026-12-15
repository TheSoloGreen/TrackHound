"""Tests for low-level audio default fixer utilities."""

import unittest
import tempfile
import subprocess
from pathlib import Path
import json
from types import SimpleNamespace
from unittest.mock import patch

from app.core.audio_fixer import (
    find_track_index_for_language,
    set_default_track_by_index,
)


class AudioFixerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "fixture.mkv"
        self.source.write_bytes(b"original")

    def test_find_track_index_for_language(self):
        tracks = [
            {"index": 0, "language": "ja"},
            {"index": 1, "language": "en"},
        ]

        self.assertEqual(find_track_index_for_language(tracks, "en"), 1)
        self.assertIsNone(find_track_index_for_language(tracks, "fr"))

    def test_set_default_track_by_index_builds_command(self):
        tracks = [
            {"index": 0, "language": "ja"},
            {"index": 1, "language": "en"},
        ]

        with (
            patch("app.core.audio_fixer.shutil.which", return_value="/usr/bin/mkvpropedit"),
            patch("app.core.audio_fixer.subprocess.run", side_effect=[
                SimpleNamespace(stdout=json.dumps({'tracks': [{'id': 0, 'type': 'audio'}, {'id': 1, 'type': 'audio'}]})),
                SimpleNamespace(stdout=''),
                SimpleNamespace(stdout=json.dumps({'tracks': [{'id': 0, 'type': 'audio', 'properties': {'default_track': False}},
                                                            {'id': 1, 'type': 'audio', 'properties': {'default_track': True}}]})),
            ]) as run_mock,
        ):
            ok = set_default_track_by_index(str(self.source), tracks, 1)

        self.assertTrue(ok)
        command = run_mock.call_args_list[1].args[0]
        self.assertNotEqual(command[1], str(self.source))
        self.assertEqual(self.source.with_suffix(".mkv.bak").read_bytes(), b"original")
        self.assertIn("track:a1", command)
        self.assertIn("track:a2", command)

    def test_native_success_with_wrong_flags_is_not_reported_as_success(self):
        probe = SimpleNamespace(stdout=json.dumps({'tracks': [
            {'id': 0, 'type': 'audio', 'properties': {'default_track': True}},
            {'id': 1, 'type': 'audio', 'properties': {'default_track': True}},
        ]}))
        with patch('app.core.audio_fixer.shutil.which', return_value='/tool'), \
             patch('app.core.audio_fixer.subprocess.run', side_effect=[probe, SimpleNamespace(stdout=''), probe]):
            self.assertFalse(set_default_track_by_index(str(self.source), [{'index': 0}, {'index': 1}], 1))

    def test_timeout_after_partial_edit_leaves_original_untouched(self):
        def timeout(command, **kwargs):
            if command[0] == "mkvmerge":
                return SimpleNamespace(stdout=json.dumps({"tracks": [{"id": 1, "type": "audio"}]}))
            Path(command[1]).write_bytes(b"partial edit")
            raise subprocess.TimeoutExpired(command, 60)

        with (patch("app.core.audio_fixer.shutil.which", return_value="/tool"),
              patch("app.core.audio_fixer.subprocess.run", side_effect=timeout) as native):
            self.assertFalse(set_default_track_by_index(str(self.source), [{"index": 0}], 0))
            self.assertEqual(native.call_count, 2)
        self.assertEqual(self.source.read_bytes(), b"original")
        self.assertEqual(list(self.source.parent.iterdir()), [self.source])

    def test_replaced_source_blocked_inside_native_lock(self):
        from app.core.recovery import identity
        expected = identity(self.source)
        replacement = self.source.with_suffix(".replacement")
        replacement.write_bytes(b"original")
        replacement.replace(self.source)
        with (patch("app.core.audio_fixer.shutil.which", return_value="/tool"),
              patch("app.core.audio_fixer.subprocess.run") as native):
            self.assertFalse(set_default_track_by_index(
                str(self.source), [{"index": 0}], 0, expected_identity=expected))
            native.assert_not_called()

    def test_native_track_count_mismatch_never_starts_edit(self):
        probe = SimpleNamespace(stdout=json.dumps({'tracks': [{'id': 0, 'type': 'audio'}]}))
        with patch('app.core.audio_fixer.shutil.which', return_value='/tool'), \
             patch('app.core.audio_fixer.subprocess.run', return_value=probe) as native:
            self.assertFalse(set_default_track_by_index(str(self.source), [{'index': 0}, {'index': 1}], 1))
            self.assertEqual(native.call_count, 1)


if __name__ == "__main__":
    unittest.main()
