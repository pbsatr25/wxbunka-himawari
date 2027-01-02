"""Offline tests for src/utils. Run with `pytest` or `python -m unittest`."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from src.utils.config import PIPELINE_ROOT, ConfigError, load_config, resolve_path
from src.utils.retry import DownloadError, fetch_text

NO_WAIT = {"max_attempts": 3, "initial_wait_s": 0, "max_wait_s": 0}


def response(status, body=b""):
    result = requests.Response()
    result.status_code = status
    result._content = body
    return result


class ConfigTests(unittest.TestCase):
    def test_grid_matches_aoi(self):
        config = load_config()
        aoi, grid = config["aoi"], config["grid"]
        self.assertAlmostEqual((aoi["lon_max"] - aoi["lon_min"]) / grid["resolution_deg"], grid["width"])
        self.assertAlmostEqual((aoi["lat_max"] - aoi["lat_min"]) / grid["resolution_deg"], grid["height"])

    def test_paths_are_absolute_and_unknown_names_fail(self):
        config = load_config()
        self.assertEqual(resolve_path(config, "climate"), PIPELINE_ROOT / "data/processed/climate")
        self.assertRaises(ConfigError, resolve_path, config, "nope")

    def test_bad_config_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            self.assertRaises(ConfigError, load_config, path)
            for text in ("", "aoi: [1, 2", "aoi: {}"):
                with self.subTest(text=text):
                    path.write_text(text, encoding="utf-8")
                    self.assertRaises(ConfigError, load_config, path)


class FetchTests(unittest.TestCase):
    def fetch(self, *outcomes):
        with mock.patch("src.utils.retry.requests.get", side_effect=outcomes) as get:
            try:
                return fetch_text("https://example.test/x.txt", NO_WAIT), get.call_count
            except DownloadError:
                return None, get.call_count

    def test_retries_transient_errors_then_succeeds(self):
        self.assertEqual(self.fetch(response(429), requests.ConnectionError(), response(200, b"ok")), ("ok", 3))

    def test_gives_up_after_max_attempts(self):
        self.assertEqual(self.fetch(*[response(503)] * 5), (None, 3))

    def test_does_not_retry_permanent_errors(self):
        self.assertEqual(self.fetch(response(404)), (None, 1))


if __name__ == "__main__":
    unittest.main()
