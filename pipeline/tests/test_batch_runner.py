"""Offline tests for the batch runner and the monthly stacker."""

import copy
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
import xarray as xr
import yaml
from typer.testing import CliRunner

import typer
from src.ingest import batch_runner as br
from src.ingest import himawari_pipeline as hp
from src.ingest import stacker
from src.utils.config import ConfigError, load_config

EVENT = {"event_id": "E-1", "enabled": True, "name": "Flood", "province": "Banten", "start_utc": "2026-12-01T06:00",
         "end_utc": "2026-12-01T07:00", "source_reference": "https://example.test", "notes": "none"}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = copy.deepcopy(load_config())
        for name in ("temp", "himawari_nc", "himawari_cog", "himawari_monthly"):
            self.config["paths"][name] = str(self.root / name)
        self.config["paths"]["catalog"] = str(self.root / "catalog.parquet")
        self.config["paths"]["events"] = str(self.root / "events.yaml")

    def write_scene(self, when, value=250.0, status="ok"):
        path = hp.output_paths(when, self.config)[0]
        bands = {band: np.full((225, 550), value, "float32") for band in ("B08", "B13", "B15")}
        hp.write_netcdf(hp.build_dataset(bands, when, "Himawari-9", self.config), path, self.config["output"]["netcdf"])
        result = hp.SceneResult(when, "Himawari-9", status, output_path=str(path), source_layout="segmented", download_mb=10.0)
        hp.update_catalog(self.root / "catalog.parquet", result)
        return path

    def events(self, *events):
        (self.root / "events.yaml").write_text(yaml.safe_dump({"events": list(events)}), encoding="utf-8")
        return br.load_events(self.root / "events.yaml")


class PlanTests(Base):
    def test_season_length(self):
        groups = br.season_groups([2026, 2015, 2026], self.config)
        self.assertEqual([(g.name, len(g.times)) for g in groups], [("2026/27", 728), ("2015/16", 732)])
        self.assertEqual((groups[0].times[0], groups[0].times[-1]), (datetime(2026, 10, 1), datetime(2027, 3, 31, 18)))

    def test_counts_and_measured_sizes(self):
        path = self.write_scene(datetime(2026, 10, 1))
        catalog = hp.load_catalog(self.root / "catalog.parquet")
        groups = br.season_groups([2026, 2015], self.config)
        plan, todo = br.make_plan(groups, catalog, self.config, False, datetime(2026, 10, 2, 6, 30))
        row = plan.iloc[0]
        # Available: four scenes of 1 October and 00 UTC on 2 October (06 UTC is still too recent).
        self.assertEqual((row["expected"], row["completed"], row["remaining"], row["not_yet_available"]), (728, 1, 4, 723))
        self.assertAlmostEqual(row["download_gb"], 0.04)
        self.assertAlmostEqual(row["disk_gb"], 4 * path.stat().st_size / 1e9)
        self.assertAlmostEqual(plan.iloc[1]["download_gb"], 732 * self.config["batch"]["typical_mb"]["full_disk"]["download"] / 1e3)
        self.assertEqual(len(todo), 736)

    def test_deleted_output_is_planned_again(self):
        self.write_scene(datetime(2026, 10, 1)).unlink()
        _, todo = br.make_plan(br.season_groups([2026], self.config), hp.load_catalog(self.root / "catalog.parquet"), self.config, False, datetime(2026, 10, 1, 2))
        self.assertEqual(todo, [datetime(2026, 10, 1)])

    def test_overlapping_events_are_counted_once(self):
        events = self.events(EVENT, {**EVENT, "event_id": "E-2", "start_utc": "2026-12-01T06:30"})
        plan, todo = br.make_plan(br.event_groups(events, [], self.config), hp.load_catalog(self.root / "none"), self.config, False, datetime(2027, 1, 1))
        self.assertEqual((plan["expected"].tolist(), len(todo)), ([7, 0], 7))

    def test_dry_run_downloads_nothing(self):
        app = typer.Typer()
        app.command()(br.main)
        with mock.patch.object(br, "load_config", return_value=self.config), mock.patch.object(br, "run_batch") as run:
            result = CliRunner().invoke(app, ["--mode", "macro", "--season", "2015", "--dry-run"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("nothing was downloaded", result.output)
        run.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])


class EventTests(Base):
    def test_shipped_registry_is_valid_and_disabled(self):
        config = load_config()
        events = br.load_events(br.resolve_path(config, "events"))
        self.assertEqual(len(events), 2)
        self.assertEqual(br.event_groups(events, [], config), [])

    def test_selection(self):
        events = self.events(EVENT, {**EVENT, "event_id": "E-2", "enabled": False})
        names = lambda wanted: [group.name for group in br.event_groups(events, wanted, self.config)]
        self.assertEqual((names([]), names(["E-2"])), (["E-1"], ["E-2"]))
        self.assertRaises(ConfigError, names, ["E-9"])

    def test_bad_entries_are_named(self):
        for change, message in (
            ({"notes": ""}, "missing notes"), ({"province": "Bali"}, "unknown province Bali"), ({"event_id": "a b"}, "letters"),
            ({"end_utc": "2026-12-09"}, "72 hours"), ({"end_utc": "2026-11-01"}, "72 hours"), ({"start_utc": "soon"}, "E-1"),
            ({"source_reference": "TODO"}, "source_reference"),
        ):
            with self.subTest(change), self.assertRaisesRegex(ConfigError, message):
                self.events({**EVENT, **change})
        with self.assertRaisesRegex(ConfigError, "unique"):
            self.events(EVENT, EVENT)


class RunTests(Base):
    times = [datetime(2026, 10, 1) + timedelta(hours=6 * i) for i in range(40)]

    def run_batch(self, process):
        pool = lambda max_workers, **_: ThreadPoolExecutor(max_workers)
        return br.run_batch(self.times, self.config, False, 3, process, pool)

    def test_every_scene_reaches_the_catalog(self):
        counts = self.run_batch(lambda when: hp.SceneResult(when, "Himawari-9", "missing" if when.hour == 6 else "ok"))
        self.assertEqual(counts, {"ok": 30, "missing": 10})
        catalog = hp.load_catalog(self.root / "catalog.parquet")
        self.assertEqual(catalog["timestamp"].tolist(), [pd.Timestamp(when) for when in self.times])

    def test_stops_when_everything_fails(self):
        counts = self.run_batch(lambda when: hp.SceneResult(when, message="no network"))
        self.assertGreaterEqual(counts["failed"], 10)
        self.assertLess(counts["failed"], 20)


class StackerTests(Base):
    def test_month_is_complete_ordered_and_chunked(self):
        for day, hour, value in ((2, 0, 260), (1, 6, 240), (1, 0, 230)):
            self.write_scene(datetime(2026, 10, day, hour), value)
        self.write_scene(datetime(2026, 10, 1, 6, 10), 200)  # event scene, left out
        path = stacker.stack_month(pd.Period("2026-10"), self.config)
        with xr.open_dataset(path) as data:
            self.assertEqual(data["B13"].isel(lat=0, lon=0).values.tolist(), [230, 240, 260])
            self.assertEqual(data["B13"].encoding["chunksizes"], (3, 45, 55))
            self.assertEqual((data.attrs["missing_scenes"], data.attrs["platform"]), (121, "Himawari-9"))
            self.assertEqual(set(data.data_vars), {"B08", "B13", "B15", "SWD"})

    def test_mostly_missing_scene_is_left_out(self):
        self.write_scene(datetime(2026, 10, 1, 0), 230)
        self.write_scene(datetime(2026, 10, 1, 6), np.nan)
        with xr.open_dataset(stacker.stack_month(pd.Period("2026-10"), self.config)) as data:
            self.assertEqual((data.sizes["time"], data.attrs["missing_scenes"]), (1, 123))

    def test_empty_month(self):
        self.assertRaises(FileNotFoundError, stacker.stack_month, pd.Period("2026-11"), self.config)


if __name__ == "__main__":
    unittest.main()
