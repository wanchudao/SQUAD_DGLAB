import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from squad_v2.qt_preferences import UiPreferences


class UiPreferencesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ui_settings.json"

    def test_defaults_are_output_neutral_and_not_written_by_loading(self):
        prefs = UiPreferences(self.path)
        self.assertFalse(prefs.snapshot()["mini"])
        self.assertFalse(prefs.snapshot()["logsVisible"])
        self.assertFalse(self.path.exists())

    def test_rejects_runtime_unknown_nonfinite_and_wrong_types(self):
        prefs = UiPreferences(self.path)
        before = prefs.snapshot()
        for key, value in (("suppression_strength", 20), ("pair_code", "secret"),
                           ("miniOpacity", float("nan")), ("miniOpacity", .2),
                           ("miniMonitor", True), ("miniMonitor", 1.2),
                           ("mini", 1), ("motion", "automatic"), ("miniStyle", "huge")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                prefs.update(key, value)
        self.assertEqual(prefs.snapshot(), before)
        self.assertFalse(self.path.exists())

    def test_persist_reload_and_snapshot_isolation(self):
        prefs = UiPreferences(self.path)
        prefs.update("miniOpacity", .65)
        prefs.update("logX", -1920)
        prefs.update("mini", True)
        prefs.update("miniStyle", "compact")
        snapshot = prefs.update("motion", "off")
        snapshot["motion"] = "full"
        loaded = UiPreferences(self.path).snapshot()
        self.assertEqual(loaded["motion"], "off")
        self.assertEqual(loaded["logX"], -1920)
        self.assertEqual(loaded["miniOpacity"], .65)
        self.assertEqual(loaded["mini"], True)
        self.assertEqual(loaded["miniStyle"], "compact")
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_bad_fields_are_ignored_without_rewriting_source(self):
        source = '{"mini":true,"miniOpacity":0.1,"motion":"reduced","relay_port":9999}'
        self.path.write_text(source, encoding="utf-8")
        prefs = UiPreferences(self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), source)
        self.assertTrue(prefs.snapshot()["mini"])
        self.assertEqual(prefs.snapshot()["miniOpacity"], .9)
        self.assertEqual(prefs.snapshot()["motion"], "reduced")
        self.assertNotIn("relay_port", prefs.snapshot())
        prefs.update("preview", False)
        self.assertNotIn("relay_port", json.loads(self.path.read_text(encoding="utf-8")))

    def test_failed_atomic_replace_preserves_file_and_memory(self):
        prefs = UiPreferences(self.path)
        prefs.update("motion", "off")
        before_file, before = self.path.read_bytes(), prefs.snapshot()
        with patch("squad_v2.qt_preferences.os.replace", side_effect=OSError("denied")):
            with self.assertRaises(OSError):
                prefs.update("mini", True)
        self.assertEqual(self.path.read_bytes(), before_file)
        self.assertEqual(prefs.snapshot(), before)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
