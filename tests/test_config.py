from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from yixuan.config import ConfigStore, DEFAULT_CONFIG


class ConfigStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "nested" / "config.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_defaults_when_file_is_missing(self) -> None:
        store = ConfigStore(self.path)
        loaded = store.load()
        self.assertEqual(loaded, DEFAULT_CONFIG)
        self.assertFalse(self.path.exists())

    def test_update_is_persisted_atomically(self) -> None:
        store = ConfigStore(self.path)
        store.load()
        updated = store.update(trigger="xbutton1", provider="bing")
        self.assertEqual(updated["trigger"], "xbutton1")
        self.assertEqual(updated["provider"], "bing")
        self.assertTrue(self.path.exists())
        on_disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["trigger"], "xbutton1")
        self.assertEqual(on_disk["provider"], "bing")
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

        reloaded = ConfigStore(self.path)
        self.assertEqual(reloaded.load()["provider"], "bing")

    def test_invalid_values_are_normalised(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text(
            json.dumps(
                {
                    "enabled": "false",
                    "autostart": 0,
                    "welcome_shown": "yes",
                    "trigger": "middle",
                    "provider": "unknown",
                    "unexpected": "dropped",
                }
            ),
            encoding="utf-8",
        )
        loaded = ConfigStore(self.path).load()
        self.assertFalse(loaded["enabled"])
        self.assertFalse(loaded["autostart"])
        self.assertTrue(loaded["welcome_shown"])
        self.assertEqual(loaded["trigger"], "xbutton2")
        self.assertEqual(loaded["provider"], "auto")
        self.assertNotIn("unexpected", loaded)

    def test_update_rejects_invalid_choices(self) -> None:
        store = ConfigStore(self.path)
        store.load()
        result = store.update(trigger="bad", provider="bad")
        self.assertEqual(result["trigger"], "xbutton2")
        self.assertEqual(result["provider"], "auto")

    def test_corrupted_json_is_backed_up(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{ definitely not json", encoding="utf-8")
        store = ConfigStore(self.path)
        loaded = store.load()
        self.assertEqual(loaded, DEFAULT_CONFIG)
        self.assertFalse(self.path.exists())
        backup = self.path.with_suffix(".broken.json")
        self.assertTrue(backup.exists())
        self.assertIn("definitely not json", backup.read_text(encoding="utf-8"))

    def test_non_object_json_falls_back_to_defaults(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text("[1, 2, 3]", encoding="utf-8")
        self.assertEqual(ConfigStore(self.path).load(), DEFAULT_CONFIG)


if __name__ == "__main__":
    unittest.main()
