"""Offline tests for the rainfall pipeline and RangeFile. Run with `pytest`."""

import copy
import io
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import h5py
import numpy as np
import pandas as pd
import requests
import xarray as xr

from src.ingest import rainfall_pipeline as rp
from src.utils.config import load_config
from src.utils.remote import RangeFile, RemoteFileNotFound
from src.utils.retry import DownloadError

NO_WAIT = {"max_attempts": 3, "initial_wait_s": 0, "max_wait_s": 0}


class FakeSession:
    """Serves byte ranges of a payload, after an optional list of error codes."""

    def __init__(self, payload, errors=(), ignore_range=False):
        self.payload, self.errors, self.ignore_range, self.ranges = payload, list(errors), ignore_range, []

    def get(self, url, headers, **_):
        response = requests.Response()
        response.raw = io.BytesIO()
        if self.errors:
            response.status_code = self.errors.pop(0)
            return response
        start, stop = (int(part) for part in headers["Range"].removeprefix("bytes=").split("-"))
        self.ranges.append((start, stop))
        response.status_code = 200 if self.ignore_range else 206
        response._content = self.payload[start : stop + 1]
        response.headers["Content-Range"] = f"bytes {start}-{stop}/{len(self.payload)}"
        return response

    def close(self):
        pass


class RangeFileTests(unittest.TestCase):
    payload = bytes(np.random.default_rng(0).integers(0, 256, 5_000, dtype="uint8"))

    def open(self, **options):
        session = FakeSession(self.payload, **options)
        for target, value in (("requests.Session", mock.Mock(return_value=session)), ("BLOCK", 1_000)):
            patcher = mock.patch(f"src.utils.remote.{target}", value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return RangeFile("https://example.test/file.nc", NO_WAIT), session

    def test_reads_match_the_file(self):
        file, _ = self.open()
        for start, length in ((0, 10), (995, 20), (1_234, 3_000), (4_990, 50), (6_000, 5)):
            with self.subTest(start=start, length=length):
                file.seek(start)
                self.assertEqual(file.read(length), self.payload[start : start + length])

    def test_small_reads_are_cached_and_large_reads_are_one_request(self):
        file, session = self.open()
        file.read(10), file.read(10)
        self.assertEqual(len(session.ranges), 1)
        file.seek(1_500)
        file.read(3_000)
        self.assertEqual(session.ranges[1:], [(1_500, 4_499)])

    def test_rate_limit_is_retried(self):
        file, _ = self.open(errors=[429, 503])
        self.assertEqual(file.read(5), self.payload[:5])

    def test_missing_file_and_ignored_range(self):
        with self.assertRaises(RemoteFileNotFound):
            self.open(errors=[404])
        with self.assertRaisesRegex(DownloadError, "ignored the byte range"):
            self.open(ignore_range=True)

    def test_file_replaced_during_reading(self):
        file, session = self.open()
        session.payload += b"new day"
        file.seek(2_000)
        with self.assertRaisesRegex(DownloadError, "changed"):
            file.read(10)


class ChirpsTests(unittest.TestCase):
    """Runs the pipeline against small local files that mimic the server's."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = copy.deepcopy(load_config())
        self.config["paths"]["rainfall"] = str(self.root)
        self.opened = []

        def open_local(url, *_):
            self.opened.append(url.rsplit("/", 1)[-1])
            path = self.root / self.opened[-1]
            if not path.exists():
                raise RemoteFileNotFound(url)
            return CountingFile(path)

        patcher = mock.patch.object(rp, "RangeFile", side_effect=open_local)
        patcher.start()
        self.addCleanup(patcher.stop)

    def publish(self, key, year, first, last, value, blank_after=None):
        """Write a yearly file covering more than Java, south to north like CHIRPS."""
        lat = np.arange(-11.975, -2, 0.05).astype("float32")
        lon = np.arange(102.025, 118, 0.05).astype("float32")
        time = pd.date_range(first, last, freq="D")
        rain = np.full((len(time), len(lat), len(lon)), value, "float32")
        rain[:, lat > -6, :] = -9999  # "sea"
        if blank_after:
            rain[time > blank_after] = -9999
        data = xr.Dataset({"precip": (("time", "latitude", "longitude"), rain)}, {"time": time, "latitude": lat, "longitude": lon})
        name = self.config["rainfall"]["chirps"][key].format(year=year).rsplit("/", 1)[-1]
        data.to_netcdf(self.root / name, engine="h5netcdf", encoding={"precip": {"_FillValue": -9999.0}, "time": {"units": "days since 1980-1-1 0:0:0"}})

    def load(self, month):
        with xr.open_dataset(rp.month_path(pd.Period(month), self.config)) as data:
            return data.load()

    def run_months(self, *months, **options):
        return rp.run_chirps([pd.Period(month) for month in months], self.config, **options)

    def test_final_data_are_completed_with_preliminary(self):
        self.publish("final_url", 2020, "2020-01-01", "2020-02-10", 4.0)
        self.publish("prelim_url", 2020, "2020-01-01", "2020-02-20", 9.0)
        summary = self.run_months("2020-01", "2020-02")
        self.assertEqual(list(summary["days"]), ["31/31", "20/29"])
        self.assertEqual(list(summary["preliminary"]), [0, 10])
        february = self.load("2020-02")
        self.assertEqual(float(february["precip"].sel(time="2020-02-10").max()), 4.0)
        self.assertEqual(float(february["precip"].sel(time="2020-02-11").max()), 9.0)

    def test_grid_is_the_aoi_north_to_south_with_sea_missing(self):
        self.publish("final_url", 2020, "2020-01-01", "2020-01-31", 4.0)
        self.run_months("2020-01")
        data = self.load("2020-01")
        self.assertEqual(dict(data["precip"].sizes), {"time": 31, "lat": 90, "lon": 220})
        self.assertEqual((float(data["lat"][0]), float(data["lat"][-1])), (-5.025, -9.475))
        self.assertEqual((float(data["lon"][0]), float(data["lon"][-1])), (104.525, 115.475))
        self.assertTrue(data["precip"].sel(lat=-5.525).isnull().all())
        self.assertTrue((data["precip"].sel(lat=-7.025) == 4.0).all())

    def test_final_months_are_skipped_and_preliminary_ones_refreshed(self):
        self.publish("final_url", 2020, "2020-01-01", "2020-01-31", 4.0)
        self.publish("prelim_url", 2020, "2020-01-01", "2020-02-29", 9.0)
        self.run_months("2020-01", "2020-02")
        self.opened.clear()
        self.publish("final_url", 2020, "2020-01-01", "2020-02-29", 4.0)
        summary = self.run_months("2020-01", "2020-02")
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(list(summary["preliminary"]), [0, 0])
        self.opened.clear()
        self.run_months("2020-01", "2020-02")
        self.assertEqual(self.opened, [])

    def test_blank_days_do_not_count_as_published(self):
        self.publish("final_url", 2020, "2020-01-01", "2020-01-31", 4.0, blank_after="2020-01-20")
        self.assertEqual(self.run_months("2020-01")["days"].tolist(), ["20/31"])

    def test_aws_copy_is_converted_to_mm_per_day(self):
        lat, lon = np.arange(-3.025, -12, -0.05), np.arange(102.025, 118, 0.05)

        def store(first, last, mm):
            time = pd.date_range(first, last)
            rate = np.full((len(time), len(lat), len(lon)), mm / 86400, "float32")
            return xr.Dataset({"precipitation_surface": (("time", "latitude", "longitude"), rate)}, {"time": time, "latitude": lat, "longitude": lon})

        stores = [store("2020-01-01", "2020-01-20", 4.0), store("2020-01-01", "2020-01-25", 9.0)]
        with mock.patch("icechunk.s3_storage"), mock.patch("icechunk.Repository.open"), mock.patch.object(xr, "open_zarr", side_effect=stores):
            summary = self.run_months("2020-01", source=rp.Source.aws)
        self.assertEqual((summary["days"].tolist(), summary["preliminary"].tolist(), self.opened), (["25/31"], [5], []))
        rain = self.load("2020-01")["precip"]
        self.assertEqual(dict(rain.sizes), {"time": 25, "lat": 90, "lon": 220})
        self.assertAlmostEqual(float(rain.sel(time="2020-01-20").max()), 4.0, places=4)
        self.assertAlmostEqual(float(rain.sel(time="2020-01-21").min()), 9.0, places=4)

    def test_unpublished_and_future_months(self):
        summary = self.run_months("2020-01", "2999-01")
        self.assertEqual(summary["days"].tolist(), ["0/31"])
        self.assertFalse(rp.month_path(pd.Period("2020-01"), self.config).exists())

    def test_season_spans_two_years_in_two_runs(self):
        months = rp.season_months(2026)
        self.assertEqual((str(months[0]), str(months[-1])), ("2026-10", "2027-03"))
        self.assertEqual([len(run) for run in rp.consecutive_runs(months)], [3, 3])
        gap = [pd.Period(m) for m in ("2020-01", "2020-02", "2020-05")]
        self.assertEqual([len(run) for run in rp.consecutive_runs(gap)], [2, 1])


class CountingFile:
    """A local file with the `bytes_read` attribute of RangeFile."""

    bytes_read = 0

    def __init__(self, path):
        self._file = open(path, "rb")

    def __getattr__(self, name):
        return getattr(self._file, name)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._file.close()


class GSMaPTests(unittest.TestCase):
    when = datetime(2026, 12, 31, 6)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = copy.deepcopy(load_config())

    def write(self, lon_first):
        lat, lon = (np.arange(start, -start, 0.1).astype("float32") for start in (-89.95, -179.95))
        grid_lat, grid_lon = np.meshgrid(lat, lon, indexing="ij")
        rain = np.where(grid_lat > -7, -9999.9, grid_lon - 100).astype("float32")
        path = self.root / f"{lon_first}.h5"
        with h5py.File(path, "w") as file:
            for name, values in (("hourlyPrecipRateGC", rain), ("Latitude", grid_lat), ("Longitude", grid_lon)):
                file[f"Grid/{name}"] = values.T if lon_first else values
        return path

    def test_reads_either_axis_order(self):
        for lon_first in (True, False):
            with self.subTest(lon_first=lon_first):
                data = rp.GSMaPAdapter(self.config).read_hour(self.write(lon_first), self.when)
                self.assertEqual(data.shape, (1, 45, 110))
                self.assertGreater(float(data["lat"][0]), float(data["lat"][-1]))
                self.assertAlmostEqual(float(data.sel(lat=-8.05, lon=110.45, method="nearest").item()), 10.45, places=3)
                self.assertTrue(data.sel(lat=-6.05, method="nearest").isnull().all())

    def test_wrong_file_is_rejected(self):
        path = self.root / "other.h5"
        h5py.File(path, "w").close()
        self.assertRaises(ValueError, rp.GSMaPAdapter(self.config).read_hour, path, self.when)

    def test_fetch_says_what_is_missing_and_hides_the_password(self):
        adapter = rp.GSMaPAdapter(self.config, username="someone", password="secret-value")
        with self.assertRaisesRegex(rp.GSMaPNotReady, "GPMMRG_MAP_2612310600_H.*remote_dir") as caught:
            adapter.fetch(self.when)
        self.assertNotIn("secret-value", str(caught.exception) + repr(adapter))

    def test_credentials_come_from_env_file(self):
        env = self.root / ".env"
        env.write_text("GSMAP_USER=someone\nGSMAP_PASS=pw\nGSMAP_HOST=sftp.example.test\n", encoding="utf-8")
        with mock.patch.dict("os.environ", clear=False) as environ:
            for name in ("GSMAP_USER", "GSMAP_PASS", "GSMAP_HOST"):
                environ.pop(name, None)
            adapter = rp.GSMaPAdapter.from_env(self.config, env)
        self.assertEqual((adapter.username, adapter.password, adapter.host), ("someone", "pw", "sftp.example.test"))
        adapter.password = ""
        with self.assertRaisesRegex(rp.GSMaPNotReady, "sftp.example.test:2051: missing GSMAP_PASS in .env"):
            adapter.fetch(self.when)


if __name__ == "__main__":
    unittest.main()
