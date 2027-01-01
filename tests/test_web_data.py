"""Offline tests for the data file of the web page."""

import json
import unittest

import pandas as pd

from src.viz.web_data import build, cloud_block, rain_block


def rain_table(days=30):
    times = pd.date_range("2026-11-01", periods=days)
    return pd.DataFrame([{"time": time, "regency_code": code, "rain_mean_mm": scale * time.day} for time in times for code, scale in ((3301, 1.0), (3302, 2.0))])


def cloud_table():
    times = pd.date_range("2026-12-01", "2026-12-31 18:00", freq="6h")
    frame = pd.DataFrame([{"time": time, "regency_code": code, "b13_min_k": 280.0, "deep_convective_fraction": 0.5 if time.hour == 12 else 0.0} for time in times for code in (3301, 3302)])
    frame.loc[(frame["time"] == "2026-12-15 18:00") & (frame["regency_code"] == 3301), "b13_min_k"] = 193.15
    return frame


def shapes():
    square = {"type": "Polygon", "coordinates": [[[109, -8], [110, -8], [110, -7], [109, -8]]]}
    rows = [("province", None, None, False), ("regency", 3301, "Cilacap", True), ("regency", 3302, "Banyumas", True), ("regency", 3388, "Waduk", False)]
    return {"features": [{"geometry": square, "properties": {"level": level, "province": "Jawa Tengah", "regency_code": code, "regency": name, "is_regency": real}} for level, code, name, real in rows]}


class WebDataTests(unittest.TestCase):
    def test_rain(self):
        block = rain_block(rain_table(29))  # the last day is missing
        self.assertEqual((block["month"], block["days"]), ("2026-11", 29))
        self.assertEqual(block["values"]["3302"]["total"], 870)
        self.assertEqual((len(block["values"]["3301"]["daily"]), block["values"]["3301"]["daily"][-2:]), (30, [29, None]))

    def test_cloud_uses_local_time(self):
        block = cloud_block(cloud_table())
        value = block["values"]["3301"]
        self.assertEqual((block["hours"], value["hourly"]), ([1, 7, 13, 19], [0, 0, 0, 50]))
        self.assertEqual((value["average"], block["scenes"], len(value["daily"])), (12.5, 124, 31))
        self.assertAlmostEqual(value["daily"][0], 16.7)  # 1 December has no 01:00 WIB scene
        self.assertEqual((value["coldest_c"], value["coldest_time"]), (-80, "2026-12-16T01:00"))

    def test_build_keeps_regencies_only_and_is_valid_json(self):
        data = build(rain_table(), cloud_table(), shapes())
        self.assertEqual([feature["id"] for feature in data["regencies"]["features"]], [3301, 3302])
        self.assertEqual(len(data["provinces"]["features"]), 1)
        json.dumps(data, allow_nan=False)

    def test_mismatches_are_refused(self):
        with self.assertRaisesRegex(ValueError, "same regencies"):
            build(rain_table().query("regency_code == 3301"), cloud_table(), shapes())
        with self.assertRaisesRegex(ValueError, "one month"):
            rain_block(rain_table(31))


if __name__ == "__main__":
    unittest.main()
