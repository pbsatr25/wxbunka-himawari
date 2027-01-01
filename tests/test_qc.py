"""Offline tests for the convection masks, IR colours, figure and SWD metrics."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import geopandas as gpd
import numpy as np
import pandas as pd
import xarray as xr
from PIL import Image
from shapely import LineString

from scripts.validate_swd_filter import scene_metrics
from src.utils.config import load_config
from src.utils.convection import cold_cloud, deep_convection
from src.viz import qc_plots


def scene(b13, swd):
    b13, swd = np.asarray(b13, "float32"), np.asarray(swd, "float32")
    lat, lon = np.linspace(-5.5, -9, b13.shape[0]), np.linspace(105, 115, b13.shape[1])
    bands = {"B13": b13, "SWD": swd, "B15": b13 - swd, "B08": np.minimum(b13, 240)}
    return xr.Dataset({name: (("lat", "lon"), values) for name, values in bands.items()}, {"lat": lat, "lon": lon})


class ConvectionTests(unittest.TestCase):
    def setUp(self):
        self.config = load_config()
        # thick core, cold cirrus, exactly 220 K, exactly 2 K, very cold but rejected, clear
        self.data = scene([[200, 215, 220], [210, 205, 300]], [[1, 4, 1], [2, 3, 1]])

    def test_limits_are_strict(self):
        self.assertEqual(cold_cloud(self.data, self.config).values.tolist(), [[True, True, False], [True, True, False]])
        self.assertEqual(deep_convection(self.data, self.config).values.tolist(), [[True, False, False], [False, False, False]])
        self.assertEqual(int(deep_convection(self.data, self.config, 3.5).sum()), 3)

    def test_metrics(self):
        land = np.array([[False, True, True], [True, False, True]])
        result = scene_metrics(self.data, land, self.config)
        self.assertEqual((result["raw_px"], result["filtered_px"], result["rejected_pct"]), (4, 1, 75.0))
        self.assertEqual(result["rejected_very_cold_pct"], 50.0)  # 200 K kept, 205 K lost
        self.assertEqual((result["java_raw_px"], result["java_filtered_px"], result["java_min_b13_k"]), (2, 0, 210.0))

    def test_cloud_free_scene_and_missing_band(self):
        clear = scene(np.full((2, 2), 295), np.ones((2, 2)))
        self.assertTrue(np.isnan(scene_metrics(clear, np.ones((2, 2), bool), self.config)["rejected_pct"]))
        with self.assertRaisesRegex(ValueError, "B08"):
            scene_metrics(clear.drop_vars("B08"), np.ones((2, 2), bool), self.config)


class ColourTests(unittest.TestCase):
    def colour(self, kelvin):
        cmap, norm = qc_plots.ir_enhancement()
        return np.array(cmap(norm(kelvin))[:3])

    def test_anchor_colours(self):
        for kelvin, name in ((205, "#ff00c8"), (210, "#e00000"), (220, "#ff8c00"), (230, "#ffe600"), (240, "#00d5e5")):
            with self.subTest(kelvin=kelvin):
                expected = [int(name[i : i + 2], 16) / 255 for i in (1, 3, 5)]
                np.testing.assert_allclose(self.colour(kelvin), expected, atol=0.03)

    def test_warm_surfaces_are_dark_grey_and_darken_with_heat(self):
        shades = np.array([self.colour(kelvin) for kelvin in (246, 260, 280, 300, 315)])
        self.assertLess(np.ptp(shades, axis=1).max(), 0.01)
        self.assertTrue((np.diff(shades[1:, 0]) < 0).all())
        self.assertLessEqual(shades.max(), 0.51)


class FigureTests(unittest.TestCase):
    def test_figure_is_300_dpi_with_and_without_cloud(self):
        config = copy.deepcopy(load_config())
        border = gpd.GeoSeries([LineString([(106, -6), (114, -8)])], crs="EPSG:4326")
        ramp = np.linspace(190, 300, 600).reshape(20, 30)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(qc_plots, "_borders", return_value=(border, None)):
            for name, b13 in (("storm", ramp), ("clear", np.full((20, 30), 295.0))):
                with self.subTest(name):
                    data = scene(b13, np.where(b13 < 210, 1, 4)).expand_dims(time=[pd.Timestamp("2026-12-19T12:00")])
                    data.attrs["platform"] = "Himawari-9"
                    nc, png = Path(folder) / f"{name}.nc", Path(folder) / f"{name}.png"
                    data.to_netcdf(nc)
                    qc_plots.diagnostic_figure(nc, png, config)
                    with Image.open(png) as image:
                        self.assertAlmostEqual(image.info["dpi"][0], 300, delta=1)


if __name__ == "__main__":
    unittest.main()
