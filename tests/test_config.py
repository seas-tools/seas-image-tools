"""Tests for settings persistence and app paths."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from seas_image.core.config import (
    DEFAULT_BGREMOVE_MODEL,
    AppPaths,
    Settings,
)


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "settings.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_round_trip(self) -> None:
        settings = Settings(compress_target_kb=500, default_model="u2net",
                            bgremove_trim=True)
        settings.save(self.path)
        loaded = Settings.load(self.path)
        self.assertEqual(loaded.compress_target_kb, 500)
        self.assertEqual(loaded.default_model, "u2net")
        self.assertTrue(loaded.bgremove_trim)

    def test_missing_file_gives_defaults(self) -> None:
        loaded = Settings.load(self.path / "nope.json")
        self.assertEqual(loaded, Settings())

    def test_unknown_keys_are_dropped(self) -> None:
        self.path.write_text(json.dumps({"compress_target_kb": 250,
                                         "bogus_key": 1}), encoding="utf-8")
        loaded = Settings.load(self.path)
        self.assertEqual(loaded.compress_target_kb, 250)

    def test_corrupt_file_gives_defaults(self) -> None:
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(Settings.load(self.path), Settings())


class AppPathsTests(unittest.TestCase):
    def test_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("SEAS_IMAGE_HOME")
            os.environ["SEAS_IMAGE_HOME"] = tmp
            try:
                paths = AppPaths.default().ensure()
                self.assertEqual(paths.data_dir, Path(tmp))
                self.assertTrue(paths.cache_dir.is_dir())
                self.assertTrue(paths.report_dir.is_dir())
            finally:
                if old is None:
                    os.environ.pop("SEAS_IMAGE_HOME", None)
                else:
                    os.environ["SEAS_IMAGE_HOME"] = old

    def test_defaults_contain_app_name(self) -> None:
        paths = AppPaths.default(base=Path("Z:/base"))
        self.assertIn("seas-image-tools", str(AppPaths.default().data_dir))
        self.assertEqual(paths.report_dir, Path("Z:/base/reports"))


class DefaultsTests(unittest.TestCase):
    def test_default_model_is_in_choices(self) -> None:
        from seas_image.core.config import BGREMOVE_MODELS
        self.assertIn(DEFAULT_BGREMOVE_MODEL, BGREMOVE_MODELS)


if __name__ == "__main__":
    unittest.main()
