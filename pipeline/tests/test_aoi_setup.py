"""Offline tests for boundaries, masks and regional means. Run with `pytest`."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import geopandas as gpd
import numpy as np
import pandas as pd
import xarray as xr
from shapely import GeometryCollection, LineString, box

from src.gis import aoi_setup as gis
from src.utils.config import load_config

# Two regencies sharing the 110.0E border, a reservoir, and land outside Java.
SHAPES = {
    (3301, 33): box(109.0, -8.0, 110.0, -7.0),
    (3302, 33): box(110.0, -8.0, 110.5, -7.0),
    (3388, 33): box(110.5, -8.0, 110.6, -7.0),
    (5101, 51): box(114.5, -8.5, 115.0, -8.0),
}


def raw_boundaries():
    return gpd.GeoDataFrame(
        {
            "adm2_srcid": [f"ID{code}" for code, _ in SHAPES], "adm2_name": [f"R{code}" for code, _ in SHAPES],
            "adm1_srcid": [f"ID{code}" for _, code in SHAPES], "adm1_name": [f"P{code}" for _, code in SHAPES],
        },
        geometry=list(SHAPES.values()), crs="OGC:CRS84",
    )


class AoiSetupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = copy.deepcopy(load_config())
        self.config["paths"]["geo"] = str(self.root)
        self.config["boundaries"]["expected_regencies"] = 2
        self.regions = gis.tidy_regencies(raw_boundaries(), self.config)

    def weights(self, resolution):
        return gis.cell_weights(gis.rasterize_fine(self.regions, resolution, self.config), resolution, self.config)

    def test_codes_and_flags(self):
        self.assertEqual(self.regions["regency_code"].tolist(), [3301, 3302, 3388, 5101])
        self.assertEqual(self.regions["in_java"].tolist(), [True, True, True, False])
        self.assertEqual(self.regions["is_regency"].tolist(), [True, True, False, True])
        self.assertEqual(self.regions.crs.to_epsg(), 4326)

    def test_repair_leftovers_are_dropped(self):
        shape = gis.polygons_only(GeometryCollection([box(0, 0, 1, 1), LineString([(0, 0), (0, 0.1)])]))
        self.assertEqual((shape.geom_type, shape.area), ("MultiPolygon", 1.0))

    def test_missing_columns(self):
        with self.assertRaisesRegex(ValueError, "adm2_srcid"):
            gis.tidy_regencies(raw_boundaries().drop(columns="adm2_srcid"), self.config)

    def test_grids_match_the_data_files(self):
        for resolution, shape in ((0.02, (225, 550)), (0.05, (90, 220))):
            lat, lon = gis.grid_axes(resolution, self.config["aoi"])
            self.assertEqual((len(lat), len(lon)), shape)
            self.assertAlmostEqual(lat[0], -5 - resolution / 2)
            self.assertAlmostEqual(lon[-1], 115.5 - resolution / 2)

    def test_weights_match_the_true_area(self):
        for resolution in (0.02, 0.05):
            area = self.weights(resolution).groupby("regency_code")["fraction"].sum() * resolution**2
            with self.subTest(resolution=resolution):
                np.testing.assert_allclose(area[[3301, 3302, 3388]], [1.0, 0.5, 0.1], rtol=0.01)
                self.assertAlmostEqual(area[gis.OTHER_LAND], 0.25, places=2)

    def test_mask(self):
        mask = gis.build_mask(self.weights(0.05), 0.05, self.config)
        cell = mask.sel(lat=-7.525, lon=109.525)
        self.assertEqual((int(cell["regency_code"]), int(cell["province_code"]), float(cell["java_fraction"])), (3301, 33, 1.0))
        bali = mask.sel(lat=-8.225, lon=114.725)
        self.assertEqual((float(bali["land_fraction"]), float(bali["java_fraction"]), int(bali["regency_code"])), (1.0, 0.0, 0))
        self.assertEqual(float(mask["land_fraction"].sel(lat=-5.025, lon=109.525)), 0.0)

    def grid_data(self):
        lat, lon = gis.grid_axes(0.05, self.config["aoi"])
        values = np.where(lon < 110.0, 2.0, 8.0) * np.ones((len(lat), 1))
        return xr.DataArray(np.stack([values, values * 10]), dims=("time", "lat", "lon"), name="precip",
                            coords={"time": pd.date_range("2026-12-01", periods=2), "lat": lat, "lon": lon})

    def test_region_means(self):
        data, weights = self.grid_data(), self.weights(0.05)
        regency = gis.region_mean(data, weights)
        self.assertEqual(regency["regency"].values.tolist(), [3301, 3302])  # no reservoir
        np.testing.assert_allclose(regency.values, [[2, 8], [20, 80]])
        # Java: 1.0 of 2 mm and 0.6 of 8 mm, the reservoir included.
        java = gis.region_mean(data, weights, "java")
        self.assertEqual(java.dims, ("time",))
        np.testing.assert_allclose(java.values, [4.25, 42.5], rtol=0.01)
        np.testing.assert_allclose(gis.region_mean(data, weights, "province").values[:, 0], java.values)

    def test_axis_order_and_missing_cells(self):
        data, weights = self.grid_data(), self.weights(0.05)
        flipped = data.isel(lat=slice(None, None, -1)).transpose("lon", "time", "lat")
        np.testing.assert_allclose(gis.region_mean(flipped, weights).values, [[2, 8], [20, 80]])
        mostly_missing = data.where(data["lon"] > 109.8)
        self.assertEqual(np.isnan(gis.region_mean(mostly_missing, weights).values).tolist(), [[True, False]] * 2)

    def test_wrong_grid_and_level(self):
        data = self.grid_data()
        self.assertRaises(ValueError, gis.region_mean, data, self.weights(0.02))
        self.assertRaises(ValueError, gis.region_mean, data, self.weights(0.05), "village")

    def test_full_run_writes_everything(self):
        with mock.patch.object(gis, "fetch_regencies", return_value=raw_boundaries()):
            gis.run(self.config)
        self.assertEqual(
            sorted(path.name for path in self.root.iterdir()),
            ["java_admin.gpkg", "java_admin_web.geojson", "java_land_sea_mask.nc", "java_mask_chirps.nc",
             "java_mask_himawari.nc", "java_weights_chirps.parquet", "java_weights_himawari.parquet"],
        )
        package = self.root / "java_admin.gpkg"
        self.assertEqual(len(gpd.read_file(package, layer="regencies")), 3)
        self.assertEqual(len(gpd.read_file(package, layer="provinces")), 1)
        web = gpd.read_file(self.root / "java_admin_web.geojson")
        self.assertEqual(web["level"].value_counts().to_dict(), {"regency": 3, "province": 1})
        for _, layer in web.groupby("level"):
            self.assertAlmostEqual(layer.union_all().area, 1.6, places=3)
        with xr.open_dataset(self.root / "java_land_sea_mask.nc") as mask:
            self.assertEqual(mask["java_land"].shape, (225, 550))
            self.assertEqual(np.unique(mask["java_land"]).tolist(), [0, 1])
            self.assertAlmostEqual(float(mask["java_land"].sum()) * 0.02**2, 1.6, places=2)  # Bali excluded
        self.assertEqual(len(gis.load_weights("chirps", self.config).columns), 4)

    def test_weights_not_built_yet(self):
        with self.assertRaisesRegex(FileNotFoundError, "src.gis.aoi_setup"):
            gis.load_weights("chirps", self.config)


if __name__ == "__main__":
    unittest.main()
