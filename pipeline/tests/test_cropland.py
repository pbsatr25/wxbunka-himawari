"""Offline tests for the cropland weights, on a small made-up map."""

import copy
import tempfile
import unittest
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import from_origin
from shapely import box

from src.gis import cropland
from src.utils.config import load_config

PIXEL = 1 / 1200  # ten times coarser than WorldCover


class CroplandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = copy.deepcopy(load_config())
        self.config["paths"]["geo"] = str(self.root)
        self.config["cropland"]["url"] = (self.root / "remote_{tile}.tif").as_posix()
        # Two regencies side by side: 3401 west of 108.5 E, 3402 east of it; 3499 is a reservoir.
        shapes = [box(108.3, -7.0, 108.5, -6.8), box(108.5, -7.0, 108.7, -6.8), box(108.7, -7.0, 108.8, -6.8)]
        self.regencies = gpd.GeoDataFrame({"regency_code": [3401, 3402, 3499]}, geometry=shapes, crs="EPSG:4326")
        self.regencies.to_file(self.root / "java_admin.gpkg", layer="regencies", driver="GPKG")
        size = round(3 / PIXEL)
        classes = np.full((size, size), 10, "uint8")
        row = lambda lat: round((-6 - lat) / PIXEL)
        column = lambda lon: round((lon - 108) / PIXEL)
        classes[row(-6.8):row(-6.9), column(108.3):column(108.475)] = 40  # most of the northern half of 3401
        classes[row(-6.8):row(-7.0), column(108.7):column(108.8)] = 40  # only in the reservoir
        with rasterio.open(self.root / "remote_S09E108.tif", "w", driver="GTiff", width=size, height=size, count=1, dtype="uint8", crs="EPSG:4326",
                           transform=from_origin(108, -6, PIXEL, PIXEL), tiled=True, blockxsize=256, blockysize=256, compress="deflate") as sink:
            sink.write(classes, 1)

    def test_tile_names(self):
        self.assertEqual(cropland.tile_names(self.regencies.geometry, 3), ["S09E108"])
        self.assertEqual(cropland.tile_names(gpd.GeoSeries([box(105.5, -6.5, 108.5, -5.5)]), 3), ["S09E105", "S06E105", "S09E108", "S06E108"])

    def test_weights(self):
        weights = cropland.run(self.config)
        self.assertEqual(set(weights["regency_code"]), {3401})
        at = weights.set_index(["lat", "lon"])["fraction"]
        self.assertEqual(len(at), 8)
        self.assertAlmostEqual(at[(-6.825, 108.325)], 1.0)
        self.assertAlmostEqual(at[(-6.875, 108.475)], 0.5)
        area = cropland.cropland_area_km2(weights, 0.05)[3401]
        self.assertAlmostEqual(area, 0.1 * 0.175 * 111.32**2 * np.cos(np.deg2rad(6.85)), delta=0.1)
        self.assertEqual(list(pd.read_parquet(self.root / "java_weights_chirps_cropland.parquet").columns), ["lat", "lon", "regency_code", "fraction"])
        (self.root / "remote_S09E108.tif").unlink()  # the copy on disk is enough from now on
        self.assertEqual(len(cropland.run(self.config)), 8)
        self.config["aoi"]["lon_max"] = 108.4  # land beyond the rainfall grid is left out
        self.assertEqual(len(cropland.run(self.config)), 4)


if __name__ == "__main__":
    unittest.main()
