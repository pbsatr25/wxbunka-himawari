"""Offline tests for regency statistics and the receiving-kit comparison."""

import copy
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import xarray as xr
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds

from src.gis import aoi_setup, zonal_stats
from src.ingest import himawari_pipeline as hp
from src.utils.config import load_config
from src.validation import kit_crossval as kc
from tests.test_aoi_setup import raw_boundaries

NOON = datetime(2026, 12, 19, 12)


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = copy.deepcopy(load_config())
        for name in ("geo", "zonal", "validation", "himawari_nc"):
            self.config["paths"][name] = str(self.root / name)
        self.lat, self.lon = aoi_setup.grid_axes(0.02, self.config["aoi"])

    def write_scene(self, b13, when=NOON, swd=1.0):
        bands = {"B08": b13, "B13": b13, "B15": b13 - swd}
        data = hp.build_dataset({name: values.astype("float32") for name, values in bands.items()}, when, "Himawari-9", self.config)
        path = hp.output_paths(when, self.config)[0]
        hp.write_netcdf(data, path, self.config["output"]["netcdf"])
        return path


class ZonalTests(Base):
    """Regencies 3301 (109-110E) and 3302 (110-110.5E), both 8-7S, from test_aoi_setup."""

    def setUp(self):
        super().setUp()
        self.config["boundaries"]["expected_regencies"] = 2
        with mock.patch.object(aoi_setup, "fetch_regencies", return_value=raw_boundaries()):
            aoi_setup.run(self.config)

    def test_himawari(self):
        b13 = np.where(self.lon < 110, 210.0, 290.0) * np.ones((225, 1))
        b13[np.abs(self.lat + 7.51).argmin(), np.abs(self.lon - 110.21).argmin()] = 195.0  # one cold pixel in 3302
        swd = np.where(self.lat > -7.5, 1.0, 5.0)[:, None] * np.ones(550)
        table = zonal_stats.run([self.write_scene(b13, swd=swd)], "cloud", self.config).set_index("regency_code")
        self.assertEqual(table.index.tolist(), [3301, 3302])  # no reservoir, no Bali
        np.testing.assert_allclose(table["cold_fraction"], [1, 1 / 1250], atol=0.002)
        np.testing.assert_allclose(table["deep_convective_fraction"], [0.5, 0], atol=0.01)
        np.testing.assert_allclose(table["b13_min_k"], [210, 195])
        self.assertAlmostEqual(table.loc[3301, "b13_mean_k"], 210, places=3)
        self.assertEqual(table.loc[3302, "regency"], "R3302")

    def rain_file(self, name, days, scale):
        lat, lon = aoi_setup.grid_axes(0.05, self.config["aoi"])
        day = np.where(lon < 110, 2.0, 8.0) * np.ones((90, 1))
        day[:, np.abs(lon - 109.525).argmin()] = 50
        rain = np.stack([day * scale] * len(days)).astype("float32")
        path = self.root / f"{name}.nc"
        xr.Dataset({"precip": (("time", "lat", "lon"), rain)}, {"time": days, "lat": lat, "lon": lon}).to_netcdf(path)
        return path

    def test_rainfall_over_two_files(self):
        paths = [self.rain_file("nov", pd.date_range("2026-11-29", periods=2), 1), self.rain_file("dec", pd.date_range("2026-12-01", periods=1), 2)]
        table = zonal_stats.run(paths, "rain", self.config)
        self.assertEqual(len(table), 6)
        self.assertEqual(table.groupby("regency_code")["rain_max_mm"].max().tolist(), [100, 16])
        shapes = gpd.read_file(self.root / "zonal" / "rain.geojson").set_index("regency_code")
        self.assertAlmostEqual(shapes.loc[3302, "rain_total_mm"], 32, places=2)
        self.assertEqual((shapes.loc[3302, "time_steps"], pd.Timestamp(shapes.loc[3302, "period_end"])), (3, pd.Timestamp("2026-12-01")))
        self.assertEqual(len(pd.read_parquet(self.root / "zonal" / "rain.parquet")), len(pd.read_csv(self.root / "zonal" / "rain.csv")))
        with self.assertRaisesRegex(ValueError, "more than one input"):
            zonal_stats.run([paths[0], paths[0]], "rain", self.config)

    def test_unknown_file(self):
        self.assertRaises(ValueError, zonal_stats.zonal_stats, xr.Dataset({"x": 1}), self.config)


class KitTests(Base):
    def setUp(self):
        super().setUp()
        x, y = np.meshgrid(self.lon, self.lat)
        storm = np.exp(-(((x - 110) / 1.2) ** 2 + ((y + 7) / 0.7) ** 2)) + 0.8 * np.exp(-(((x - 113) / 0.6) ** 2 + ((y + 8) / 0.4) ** 2))
        self.b13 = 295 - 100 * storm
        self.write_scene(self.b13)
        self.info = {"capture_id": "kit_1", "capture_time_utc": "2026-12-19T12:06:00", "satellite": "Test", "channel": "IR", "quantity": "brightness_temperature",
                     "elevation_deg": 40, "snr_db": 9.5, "latency_s": 60}

    def capture(self, values, crs="EPSG:4326", transform=None, **changes):
        """Write a capture; by default on the Java grid."""
        tif, meta = self.root / "capture.tif", self.root / "capture.json"
        transform = transform or from_origin(104.5, -5.0, 0.02, 0.02)
        with rasterio.open(tif, "w", driver="GTiff", height=values.shape[0], width=values.shape[1], count=1, dtype="float32",
                           crs=crs, transform=transform, nodata=-1) as target:
            target.write(np.where(np.isnan(values), -1, values).astype("float32"), 1)
        meta.write_text(json.dumps({**self.info, **changes}), encoding="utf-8")
        return tif, meta

    def validate(self, *args, **changes):
        return kc.cross_validate(*self.capture(*args, **changes), self.config)

    def test_identical_image_scores_one(self):
        result = self.validate(self.b13)
        for name in ("iou", "f1", "pearson_r", "ssim"):
            self.assertAlmostEqual(result[name], 1, places=4, msg=name)
        self.assertAlmostEqual(result["rmse_k"], 0, places=3)
        self.assertAlmostEqual(result["time_difference_min"], 1)
        files = {path.name for path in (self.root / "validation").iterdir()}
        self.assertEqual(files, {"kit_1_metrics.json", "kit_1_comparison.png", "kit_1_kit.tif", "kit_1_himawari.tif", "kit_crossval.csv"})
        with rasterio.open(self.root / "validation/kit_1_kit.tif") as a, rasterio.open(self.root / "validation/kit_1_himawari.tif") as b:
            self.assertEqual((a.shape, a.transform, a.crs), (b.shape, b.transform, b.crs))
            np.testing.assert_allclose(a.read(1), self.b13, atol=0.01)

    def test_known_overlap_and_bias(self):
        cloud = np.where((self.lon > 108) & (self.lon < 110), 200.0, 290.0) * np.ones((225, 1))
        shifted = np.where((self.lon > 109) & (self.lon < 111), 205.0, 295.0) * np.ones((225, 1))
        self.write_scene(cloud)
        result = self.validate(shifted)
        self.assertAlmostEqual(result["iou"], 1 / 3, places=2)
        self.assertAlmostEqual(result["f1"], 1 / 2, places=2)
        self.assertAlmostEqual(result["bias_k"], 5, places=3)

    def test_uncalibrated_images_of_either_polarity(self):
        bright = (300 - self.b13) * 2
        for values, flag in ((bright, True), (255 - bright, False)):
            with self.subTest(clouds_are_bright=flag):
                result = self.validate(values, quantity="image", clouds_are_bright=flag)
                self.assertGreater(result["iou"], 0.99)
                self.assertGreater(result["pearson_r"], 0.999)
                self.assertTrue(np.isnan(result["bias_k"]))

    def test_other_projection_partial_coverage_and_finer_pixels(self):
        left, bottom, right, top = transform_bounds("EPSG:4326", "EPSG:3395", 107, -9, 112, -5.5)
        step = 1000
        transform = from_origin(left, top, step, step)
        from pyproj import Transformer
        x, y = np.meshgrid(np.arange(left + step / 2, right, step), np.arange(top - step / 2, bottom, -step))
        lon, lat = Transformer.from_crs(3395, 4326, always_xy=True).transform(x, y)
        field = xr.DataArray(self.b13, {"lat": self.lat, "lon": self.lon}, ("lat", "lon")).interp(lat=(("y", "x"), lat), lon=(("y", "x"), lon)).values
        result = self.validate(field, crs="EPSG:3395", transform=transform)
        self.assertAlmostEqual(result["overlap_fraction"], 5 * 3.5 / (11 * 4.5), places=2)
        self.assertGreater(result["iou"], 0.97)
        self.assertLess(result["rmse_k"], 0.5)

    def test_scene_matching(self):
        for minute in (0, 10, 20):
            self.write_scene(self.b13, NOON.replace(minute=minute))
        found = lambda *when: kc.find_scene(datetime(2026, 12, 19, *when), self.config).stem[-4:]
        # Java is seen about 5 minutes after the nominal time.
        self.assertEqual((found(12, 9), found(12, 14), found(12, 30)), ("1200", "1210", "1220"))
        with self.assertRaisesRegex(FileNotFoundError, "--start 2026-12-19T13:50 --end 2026-12-19T14:00"):
            found(14, 0)

    def test_metadata_errors(self):
        for change, message in (
            ({"satellite": ""}, "Missing metadata: satellite"), ({"quantity": "radiance"}, "quantity"), ({"elevation_deg": 120}, "elevation"),
            ({"capture_time_utc": "noon"}, "Bad metadata"), ({"capture_id": "../x"}, "capture_id"), ({"snr": 3}, "Unknown metadata: snr"),
        ):
            with self.subTest(change), self.assertRaisesRegex(kc.CaptureError, message):
                self.validate(self.b13, **change)

    def test_raster_errors(self):
        with self.assertRaisesRegex(kc.CaptureError, "not kelvin"):
            self.validate(self.b13 - 273.15)
        with self.assertRaisesRegex(kc.CaptureError, "not georeferenced"):
            self.validate(self.b13, crs=None)
        with self.assertRaisesRegex(kc.CaptureError, "covers only"):
            self.validate(self.b13, transform=from_origin(115.3, -5.0, 0.02, 0.02))

    def test_repeat_replaces_the_row_and_utc_offsets_are_converted(self):
        self.validate(self.b13)
        self.validate(self.b13, capture_time_utc="2026-12-19T19:06:00+07:00")
        self.validate(self.b13, capture_id="kit_2")
        table = pd.read_csv(self.root / "validation/kit_crossval.csv")
        self.assertEqual(table["capture_id"].tolist(), ["kit_1", "kit_2"])
        self.assertEqual(table["capture_time_utc"].tolist(), ["2026-12-19T12:06:00"] * 2)


if __name__ == "__main__":
    unittest.main()
