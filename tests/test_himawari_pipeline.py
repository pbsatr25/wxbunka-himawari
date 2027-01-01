"""Offline tests for the Himawari pipeline. Run with `pytest`."""

import bz2
import copy
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
import rasterio
import xarray as xr

from src.ingest import himawari_pipeline as hp
from src.utils.config import load_config

CONFIG = load_config()
HIMAWARI = CONFIG["himawari"]
NO_WAIT = {"max_attempts": 3, "initial_wait_s": 0, "max_wait_s": 0}
SHAPE = (CONFIG["grid"]["height"], CONFIG["grid"]["width"])
WHEN = datetime(2026, 12, 31, 6)


def bands(value=280.0):
    return {"B08": np.full(SHAPE, 240, "float32"), "B13": np.full(SHAPE, value, "float32"), "B15": np.full(SHAPE, value - 2, "float32")}


def all_keys(when, segments):
    return {hp.build_key(when, band, segment, HIMAWARI): 10 for band in HIMAWARI["bands"] for segment in segments}


class TimeTests(unittest.TestCase):
    def times(self, mode, start, end):
        return hp.scene_times(mode, hp.parse_bound(start, False), hp.parse_bound(end, True), HIMAWARI["sampling"])

    def test_macro_covers_whole_last_day(self):
        times = self.times("macro", "2026-12-01", "2026-12-31")
        self.assertEqual((len(times), times[0], times[-1]), (124, datetime(2026, 12, 1), datetime(2026, 12, 31, 18)))

    def test_macro_respects_partial_days(self):
        self.assertEqual(self.times("macro", "2026-12-01T05:00", "2026-12-01T12:00"), [datetime(2026, 12, 1, 6), datetime(2026, 12, 1, 12)])

    def test_event_is_ten_minutes_and_aligned(self):
        times = self.times("event", "2026-12-01T05:55", "2026-12-01T06:20")
        self.assertEqual([f"{t:%H%M}" for t in times], ["0600", "0610", "0620"])

    def test_offsets_are_converted_to_utc(self):
        self.assertEqual(hp.parse_bound("2026-12-01T07:00+07:00", False), datetime(2026, 12, 1))

    def test_reversed_range_is_rejected(self):
        self.assertRaises(ValueError, self.times, "macro", "2026-12-02", "2026-12-01")


class RoutingTests(unittest.TestCase):
    def test_satellite_by_time(self):
        cases = {
            datetime(2016, 1, 15): "H08", datetime(2022, 12, 13, 4, 50): "H08", datetime(2022, 12, 13, 5): "H09",
            datetime(2025, 10, 11, 23, 10): "H09", datetime(2025, 10, 11, 23, 20): "H08",
            datetime(2025, 11, 26, 4, 40): "H08", datetime(2025, 11, 26, 4, 50): "H09", WHEN: "H09",
        }
        for when, platform in cases.items():
            with self.subTest(when=when):
                self.assertEqual(hp.route(when, HIMAWARI["routing"])["platform"], platform)

    def test_time_before_archive(self):
        self.assertRaises(hp.SceneUnavailable, hp.route, datetime(2015, 1, 1), HIMAWARI["routing"])

    def test_exact_key(self):
        self.assertEqual(
            hp.build_key(WHEN, "B13", "S0610", HIMAWARI),
            "noaa-himawari9/AHI-L1b-FLDK/2026/12/31/0600/HS_H09_20261231_0600_B13_FLDK_R20_S0610.DAT.bz2",
        )

    def test_segments_are_preferred_over_full_disk(self):
        sizes = all_keys(WHEN, HIMAWARI["segments"]) | all_keys(WHEN, ["S0101"])
        layout, keys = hp.select_files(WHEN, sizes, HIMAWARI)
        self.assertEqual((layout, len(keys)), ("segments", len(HIMAWARI["bands"]) * len(HIMAWARI["segments"])))

    def test_full_disk_fallback(self):
        layout, keys = hp.select_files(WHEN, all_keys(WHEN, ["S0101"]), HIMAWARI)
        self.assertEqual((layout, len(keys)), ("full_disk", 3))

    def test_missing_or_empty_file_is_named(self):
        sizes = all_keys(WHEN, HIMAWARI["segments"])
        sizes[hp.build_key(WHEN, "B15", "S0610", HIMAWARI)] = 0
        with self.assertRaisesRegex(hp.SceneUnavailable, "B15_FLDK_R20_S0610"):
            hp.select_files(WHEN, sizes, HIMAWARI)


class DownloadTests(unittest.TestCase):
    def test_truncated_file_is_fetched_again(self):
        key, attempts = "bucket/a.DAT.bz2", []

        def get(remote, local):
            attempts.append(remote)
            Path(local[0]).write_bytes(b"x" * (2 if len(attempts) == 1 else 5))

        with tempfile.TemporaryDirectory() as folder:
            paths = hp.download(mock.Mock(get=get), [key], {key: 5}, Path(folder), NO_WAIT)
            self.assertEqual((len(attempts), paths[0].stat().st_size), (2, 5))

    def test_transient_rule(self):
        self.assertTrue(hp.is_transient_s3(hp.IncompleteDownload("short")))
        self.assertTrue(hp.is_transient_s3(ConnectionResetError()))
        self.assertFalse(hp.is_transient_s3(FileNotFoundError()))
        self.assertFalse(hp.is_transient_s3(OSError(28, "No space left on device")))

    def test_decompress_replaces_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "a.DAT.bz2"
            archive.write_bytes(bz2.compress(b"payload"))
            self.assertEqual(hp.decompress(archive).read_bytes(), b"payload")
            self.assertEqual([p.name for p in Path(folder).iterdir()], ["a.DAT"])


class DatasetTests(unittest.TestCase):
    def test_grid_matches_pyresample_area(self):
        data = hp.build_dataset(bands(), WHEN, "Himawari-9", CONFIG)
        lons, lats = hp.target_area(CONFIG).get_lonlats()
        np.testing.assert_allclose(data["lon"], lons[0], atol=1e-6)
        np.testing.assert_allclose(data["lat"], lats[:, 0], atol=1e-6)

    def test_qa_verdicts(self):
        gap = bands()
        gap["B13"][:20] = np.nan  # 8.9 % of rows
        cases = {"ok": bands(), "missing pixels": gap, "implausible": bands(150.0), "100.0% missing": bands(np.nan)}
        for expected, values in cases.items():
            with self.subTest(expected=expected):
                metrics = hp.qa_metrics(hp.build_dataset(values, WHEN, "Himawari-9", CONFIG), CONFIG["qa"])
                self.assertEqual(metrics["status"], "ok" if expected == "ok" else "qa_failed")
                self.assertIn("" if expected == "ok" else expected, metrics["message"])


class PipelineTests(unittest.TestCase):
    """Whole-scene behaviour with the network and satpy replaced."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = copy.deepcopy(CONFIG)
        self.config["retry"] = NO_WAIT
        self.config["paths"] = {name: str(self.root / Path(path).name) for name, path in CONFIG["paths"].items()}
        self.fs = mock.Mock()
        self.fs.ls.side_effect = lambda folder, **_: [{"name": k, "size": len(bz2.compress(b"raw"))} for k in all_keys(WHEN, HIMAWARI["segments"])]
        self.fs.get.side_effect = lambda remote, local: [Path(p).write_bytes(bz2.compress(b"raw")) for p in local]
        for target, value in (("s3fs.S3FileSystem", self.fs), ("load_and_resample", bands())):
            patcher = mock.patch(f"src.ingest.himawari_pipeline.{target}", return_value=value)
            setattr(self, target.split(".")[-1], patcher.start())
            self.addCleanup(patcher.stop)

    def temp_files(self):
        return list((self.root / "temp").rglob("*"))

    def test_outputs_and_catalog(self):
        self.assertEqual(hp.run([WHEN], self.config, make_cog=True), {"skipped": 0, "ok": 1})
        nc_path, cog_path = hp.output_paths(WHEN, self.config)
        with xr.open_dataset(nc_path) as data:
            self.assertEqual(dict(data.sizes), {"time": 1, "lat": 225, "lon": 550})
            self.assertEqual(data["time"].values[0], np.datetime64(WHEN))
            self.assertAlmostEqual(float(data["SWD"].mean()), 2.0, places=4)
            self.assertEqual(data["B13"].encoding["complevel"], 4)
            self.assertEqual(data["B13"].attrs["units"], "K")
        with rasterio.open(cog_path) as raster:
            self.assertEqual(raster.crs.to_epsg(), 4326)
            np.testing.assert_allclose(raster.bounds, (104.5, -9.5, 115.5, -5.0), atol=1e-6)
            self.assertEqual(raster.tags(ns="IMAGE_STRUCTURE")["LAYOUT"], "COG")
        row = pd.read_parquet(self.root / "himawari_catalog.parquet").iloc[0]
        self.assertEqual((row["satellite"], row["status"], row["source_layout"]), ("Himawari-9", "ok", "segments"))
        self.assertEqual(self.temp_files(), [])

    def test_second_run_skips_and_deleted_output_is_rebuilt(self):
        hp.run([WHEN], self.config)
        self.assertEqual(hp.run([WHEN], self.config), {"skipped": 1})
        hp.output_paths(WHEN, self.config)[0].unlink()
        self.assertEqual(hp.run([WHEN], self.config), {"skipped": 0, "ok": 1})
        self.assertEqual(len(pd.read_parquet(self.root / "himawari_catalog.parquet")), 1)

    def test_failure_is_logged_cleaned_up_and_does_not_stop_the_run(self):
        self.load_and_resample.side_effect = [RuntimeError("corrupt segment"), bands()]
        later = WHEN.replace(hour=12)
        self.fs.ls.side_effect = lambda folder, **_: [
            {"name": k, "size": len(bz2.compress(b"raw"))} for t in (WHEN, later) for k in all_keys(t, HIMAWARI["segments"])
        ]
        with self.assertLogs(hp.log, "ERROR"):
            counts = hp.run([WHEN, later], self.config)
        self.assertEqual(counts, {"skipped": 0, "failed": 1, "ok": 1})
        self.assertEqual(self.temp_files(), [])
        catalog = pd.read_parquet(self.root / "himawari_catalog.parquet")
        self.assertEqual(catalog["message"].iloc[0], "RuntimeError: corrupt segment")

    def test_absent_scene_is_missing_and_tried_again_later(self):
        self.fs.ls.side_effect = FileNotFoundError()
        self.assertEqual(hp.run([WHEN], self.config), {"skipped": 0, "missing": 1})
        self.assertEqual(hp.run([WHEN], self.config), {"skipped": 0, "missing": 1})


if __name__ == "__main__":
    unittest.main()
