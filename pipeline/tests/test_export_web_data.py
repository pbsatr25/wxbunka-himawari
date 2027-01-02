"""Offline tests for the data files of the site."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from src.viz.export_web_data import (
    cloud_image, export_replays, dekad_days, dekad_label, dekad_totals, mercator_rows, onset_index, outline_image, planting, regency_records, season_dekads, season_name,
)

SETTINGS = {"season": 2026, "normal_season": 2024, "window_dekads": 6, "wet_dekad_mm": 50, "onset_dekads": 3}


def season_frame(year, rows):
    """Rain per regency; a short row leaves the rest of the season without data."""
    return pd.DataFrame([row + [np.nan] * (18 - len(row)) for row in rows], index=[3404, 3578], columns=season_dekads(year))


class DekadTests(unittest.TestCase):
    def test_labels_and_days(self):
        self.assertEqual([dekad_label(pd.Timestamp(day)) for day in ("2026-12-10", "2026-12-11", "2026-12-31")], ["2026-12-D1", "2026-12-D2", "2026-12-D3"])
        self.assertEqual([f"{day:%m-%d}" for day in dekad_days("2024-02-D3")], ["02-21", "02-29"])
        self.assertEqual((len(season_dekads(2026)), season_dekads(2026)[-1], season_name(2026)), (18, "2027-03-D3", "2026_27"))

    def test_incomplete_dekad_has_no_total(self):
        days = pd.date_range("2026-10-01", "2026-10-25")
        totals = dekad_totals(pd.DataFrame({3404: 2.0}, index=days), 2026).loc[3404]
        self.assertEqual(list(totals[:2]), [20, 20])
        self.assertTrue(totals[2:].isna().all())


class ReplayTests(unittest.TestCase):
    def test_published_replay_stays_without_its_scenes(self):
        config = {"web": {"replays": [{"id": "old"}, {"id": "never-exported"}]}}
        with tempfile.TemporaryDirectory() as folder, mock.patch("src.viz.export_web_data.export_replay", return_value=None):
            self.assertEqual(export_replays(config, Path(folder)), [])
            (Path(folder) / "index.json").write_text(json.dumps([{"id": "old", "frames": [1]}]), encoding="utf-8")
            self.assertEqual(export_replays(config, Path(folder)), [{"id": "old", "frames": [1]}])


class PlantingTests(unittest.TestCase):
    def test_status(self):
        cases = {
            (10, 20, 49.9): ("delay_planting", 3, 0),
            (10, 60, 20): ("false_start", 3, 0),
            (60, 20, 55): ("false_start", 2, 1),
            (10, 50, 55): ("transition_caution", 1, 2),
            (10, 50, 55, 70): ("ready_to_plant", 1, 3),
            (50, 55, 70, 10): ("ready_to_plant", 0, 0),
        }
        for rain, expected in cases.items():
            self.assertEqual(planting(np.array(rain), 50, 3), expected, rain)
        self.assertIsNone(onset_index(np.array([60, 60, np.nan]), 50, 3))

    def records(self, rows):
        normal = season_frame(2024, [[10, 60, 60, 60, 60, 60, 60, 60], [10] * 18])
        frames = {2026: season_frame(2026, rows), 2024: normal, 2015: normal, 2023: normal}
        names = pd.DataFrame({"regency": ["Sleman", "Kota Surabaya"]}, index=[3404, 3578])
        clouds = pd.DataFrame({"events": [4, 0], "coldest": [204.24, 231.0]}, index=[3404, 3578])
        return regency_records(frames, names, clouds, SETTINGS)

    def test_records(self):
        (sleman, surabaya), active = self.records([[10, 10, 10, 10, 10, 60, 60]] * 2)
        self.assertEqual((active, len(sleman["dekad_history"]), sleman["dekad_history"][0]["dekad"]), ("2026-12-D1", 6, "2026-10-D2"))
        # Two wet dekads began at dekad 6; the neutral season began at dekad 2.
        self.assertEqual((sleman["planting_status"], sleman["onset_delay_dekads"]), ("transition_caution", 4))
        self.assertEqual((sleman["rain_since_oct1_mm"], sleman["normal_since_oct1_mm"], sleman["rainfall_anomaly_pct"]), (170, 370, -54.1))
        self.assertEqual((sleman["province"], sleman["extreme_cloud_events_30d"], sleman["min_bt_b13_k"]), ("DI Yogyakarta", 4, 204.2))
        self.assertIsNone(surabaya["onset_delay_dekads"])  # no onset in the neutral season either

    def test_no_status_without_cropland(self):
        rows = [[10, 60, 70, 80, 20, 30], [10, 20, 10, 20, 10, 20]]
        rain = {year: season_frame(year, rows) for year in (2026, 2024, 2015, 2023)}
        names = pd.DataFrame({"regency": ["Sleman", "Kota Surabaya"]}, index=[3404, 3578])
        clouds = pd.DataFrame({"events": [1, 2], "coldest": [200.0, 201.0]}, index=names.index)
        records, _ = regency_records(rain, names, clouds, {**SETTINGS, "min_cropland_km2": 1}, pd.Series({3404: 215.4, 3578: 0.4}))
        self.assertEqual([(item["cropland_area_km2"], item["planting_status"]) for item in records], [(215, "ready_to_plant"), (0.4, None)])
        self.assertIsNone(records[1]["onset_delay_dekads"])

    def test_gap_is_refused(self):
        with self.assertRaises(ValueError):
            self.records([[10, np.nan, 10, 10, 10, 60, 60]] * 2)


class ImageTests(unittest.TestCase):
    def test_colours(self):
        image = cloud_image(np.array([[300.0, 239.0, 220.0, 190.0, np.nan]]), grey_clouds=True)[0]
        self.assertEqual([tuple(pixel[:3]) for pixel in image[1:4]], [(0x22, 0xD3, 0xEE), (0xFA, 0xCC, 0x15), (0xA8, 0x55, 0xF7)])
        self.assertEqual((image[0, 3], image[4, 3]), (0, 0))

    def test_mercator_rows(self):
        lat = np.arange(-5.01, -9.5, -0.02)
        rows = mercator_rows(lat, len(lat))
        self.assertEqual((rows[0], rows[-1]), (0, len(lat) - 1))
        self.assertTrue((np.diff(rows) >= 0).all())
        # Mercator stretches the south, so the middle row lies north of the mean latitude.
        self.assertLessEqual(rows[len(lat) // 2], len(lat) // 2)

    def test_outline_is_hollow(self):
        mask = np.zeros((5, 5), bool)
        mask[1:4, 1:4] = True
        alpha = outline_image(mask)[..., 3]
        self.assertEqual((alpha.shape, alpha[2, 2], alpha[5, 5], alpha[0, 0]), ((10, 10), 255, 0, 0))


if __name__ == "__main__":
    unittest.main()
