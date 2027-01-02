"""Module 3: rainfall over the Java AOI.

    python -m src.ingest.rainfall_pipeline --season 2015 --season 2026
    python -m src.ingest.rainfall_pipeline --start 2026-10 --end 2026-12
    python -m src.ingest.rainfall_pipeline --season 2026 --source aws

CHIRPS v3 daily rainfall is read directly from the yearly files on the server, so
only the part around Java is transferred. One NetCDF file is written per month to
data/processed/rainfall/chirps/. Final data are used where published and
preliminary data elsewhere; the `preliminary` variable marks those days. Months
that are incomplete or still preliminary are refreshed on the next run. With
`--source aws` the same data come from a copy on AWS, which the scheduled update uses.

GSMaPAdapter reads JAXA's hourly GSMaP files for the extreme-rain cases.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pandas as pd
import rioxarray  # noqa: F401  (registers the .rio accessor)
import typer
import xarray as xr
from dotenv import load_dotenv

from src.utils.config import DEFAULT_CONFIG, PIPELINE_ROOT, ConfigError, load_config, resolve_path
from src.utils.logger import setup_logging
from src.utils.remote import RangeFile, RemoteFileNotFound
from src.utils.retry import DownloadError

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------- CHIRPS
SECONDS_PER_DAY = 86400


class Source(str, Enum):
    chc = "chc"
    aws = "aws"


def season_months(start_year: int) -> list[pd.Period]:
    """October to March of one wet season."""
    return list(pd.period_range(f"{start_year}-10", periods=6, freq="M"))


def consecutive_runs(months: list[pd.Period]) -> list[list[pd.Period]]:
    """Group sorted months into unbroken runs within one calendar year."""
    runs: list[list[pd.Period]] = []
    for month in sorted(set(months)):
        if runs and month == runs[-1][-1] + 1 and month.year == runs[-1][-1].year:
            runs[-1].append(month)
        else:
            runs.append([month])
    return runs


def snap(values: np.ndarray, resolution: float) -> np.ndarray:
    """Exact cell centres, free of the files' 32-bit rounding errors."""
    return np.round((np.floor(values.astype("float64") / resolution) + 0.5) * resolution, 6)


def crop_to_aoi(data: xr.DataArray, aoi: dict[str, float]) -> xr.DataArray:
    """Cells whose centres lie in the AOI, north to south like the Himawari grid."""
    inside_lat = (data["lat"] > aoi["lat_min"]) & (data["lat"] < aoi["lat_max"])
    inside_lon = (data["lon"] > aoi["lon_min"]) & (data["lon"] < aoi["lon_max"])
    rows, columns = np.flatnonzero(inside_lat), np.flatnonzero(inside_lon)
    if not len(rows) or not len(columns):
        raise ValueError("The source grid does not cover the AOI")
    return data.isel(lat=slice(rows[0], rows[-1] + 1), lon=slice(columns[0], columns[-1] + 1))


def read_remote(url: str, first: pd.Timestamp, last: pd.Timestamp, config: dict[str, Any]) -> xr.DataArray | None:
    """Daily rainfall over the AOI from one yearly file, or None if unpublished."""
    try:
        remote = RangeFile(url, config["retry"], config["rainfall"]["chirps"]["min_seconds_between_requests"])
    except RemoteFileNotFound:
        return None
    with remote, xr.open_dataset(remote, engine="h5netcdf") as source:
        rain = source["precip"].rename(latitude="lat", longitude="lon").sel(time=slice(first, last))
        if rain.sizes["time"] == 0:
            return None
        rain = crop_to_aoi(rain, config["aoi"]).load()
        log.info("%s: %d days, %.1f MB transferred", url.rsplit("/", 1)[-1], rain.sizes["time"], remote.bytes_read / 1e6)
    return tidy(rain, config)


def tidy(rain: xr.DataArray, config: dict[str, Any]) -> xr.DataArray:
    """North to south, exact cell centres, and only the days that hold data."""
    rain = rain.sortby("lat", ascending=False)
    resolution = config["rainfall"]["chirps"]["resolution_deg"]
    rain = rain.assign_coords(lat=snap(rain["lat"].values, resolution), lon=snap(rain["lon"].values, resolution))
    rain = rain.where(rain >= 0)
    return rain.isel(time=rain.notnull().any(["lat", "lon"]).values)


def read_mirror(prefix: str, first: pd.Timestamp, last: pd.Timestamp, config: dict[str, Any]) -> xr.DataArray | None:
    """Daily rainfall over the AOI from the copy on AWS, or None if unpublished."""
    import icechunk  # needed only here

    mirror = config["rainfall"]["chirps"]["mirror"]
    storage = icechunk.s3_storage(bucket=mirror["bucket"], prefix=prefix, region=mirror["region"], anonymous=True)
    try:
        store = icechunk.Repository.open(storage).readonly_session("main").store
        rate = xr.open_zarr(store, chunks=None, consolidated=False)["precipitation_surface"]
        rate = rate.rename(latitude="lat", longitude="lon").sel(time=slice(first, last))
        if rate.sizes["time"] == 0:
            return None
        rain = tidy(crop_to_aoi(rate, config["aoi"]).load() * SECONDS_PER_DAY, config)  # mm/s to mm per day
    except icechunk.IcechunkError as exc:
        raise DownloadError(f"Could not read s3://{mirror['bucket']}/{prefix}: {exc}") from exc
    log.info("%s: %d days", prefix.split("/")[0], rain.sizes["time"])
    return rain


def read_days(year: int, first: pd.Timestamp, last: pd.Timestamp, config: dict[str, Any], source: Source = Source.chc) -> xr.Dataset | None:
    """Final data where published, completed with preliminary data."""
    chirps = config["rainfall"]["chirps"]
    parts = []
    for flag, kind in ((0, "final"), (1, "prelim")):
        if source is Source.aws:
            rain = read_mirror(chirps["mirror"][f"{kind}_prefix"], first, last, config)
        else:
            rain = read_remote(chirps[f"{kind}_url"].format(year=year), first, last, config)
        if rain is not None and rain.sizes["time"]:
            parts.append(rain.to_dataset(name="precip").assign(preliminary=("time", np.full(rain.sizes["time"], flag, "int8"))))
            first = pd.Timestamp(rain["time"].values[-1]) + pd.Timedelta(days=1)
        if first > last:
            break
    return xr.concat(parts, dim="time") if parts else None


def month_path(month: pd.Period, config: dict[str, Any]) -> Path:
    return resolve_path(config, "rainfall") / "chirps" / f"chirps_java_{month:%Y%m}.nc"


def is_final(month: pd.Period, config: dict[str, Any]) -> bool:
    """True if the month is stored with every day and no preliminary data."""
    path = month_path(month, config)
    if not path.exists():
        return False
    with xr.open_dataset(path) as data:
        return data.sizes["time"] == month.days_in_month and not data["preliminary"].any()


def write_month(data: xr.Dataset, month: pd.Period, config: dict[str, Any], source: Source = Source.chc) -> Path:
    chirps, options = config["rainfall"]["chirps"], config["output"]["netcdf"]
    data = data[["precip", "preliminary"]].rio.write_crs(config["grid"]["crs"], grid_mapping_name="crs")
    data["precip"].attrs = {"long_name": "daily rainfall", "standard_name": "lwe_thickness_of_precipitation_amount", "units": "mm", "cell_methods": "time: sum"}
    data["preliminary"].attrs = {"long_name": "data status", "flag_values": np.array([0, 1], "int8"), "flag_meanings": "final preliminary"}
    data["lat"].attrs = {"standard_name": "latitude", "units": "degrees_north", "axis": "Y"}
    data["lon"].attrs = {"standard_name": "longitude", "units": "degrees_east", "axis": "X"}
    data["time"].attrs = {"standard_name": "time", "long_name": "UTC day", "axis": "T"}
    data.attrs = {
        "Conventions": "CF-1.8",
        "title": "CHIRPS daily rainfall over Java",
        "source": f"CHIRPS v{chirps['version']} ({chirps['variant']}), Climate Hazards Center, UC Santa Barbara",
        "comment": "Daily values are 5-day totals split by IMERG"
                   + (" (by ERA5 where final); read from the copy by dynamical.org on AWS" if source is Source.aws else "") + ". Open-sea cells are missing.",
        "history": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} created by rainfall_pipeline.py",
    }
    for name in ("precip", "preliminary", "time", "lat", "lon"):
        data[name].encoding = {}
    encoding = {
        "precip": {"zlib": options["zlib"], "complevel": options["complevel"], "dtype": "float32", "_FillValue": np.float32(-9999)},
        "lat": {"_FillValue": None}, "lon": {"_FillValue": None},
        "time": {"units": "days since 1980-01-01", "calendar": "standard", "dtype": "int32"},
    }
    path = month_path(month, config)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".nc.part")
    try:
        data.to_netcdf(partial, engine="netcdf4", format="NETCDF4", encoding=encoding)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)
    return path


def run_chirps(months: list[pd.Period], config: dict[str, Any], overwrite: bool = False, source: Source = Source.chc) -> pd.DataFrame:
    """Fetch the months not yet stored as final. Returns one summary row per month."""
    current = pd.Timestamp.now(tz="UTC").tz_localize(None).to_period("M")
    wanted = [month for month in sorted(set(months)) if month <= current]
    todo = [month for month in wanted if overwrite or not is_final(month, config)]
    log.info("%d months requested, %d already final, %d in the future, %d to fetch",
             len(set(months)), len(wanted) - len(todo), len(set(months)) - len(wanted), len(todo))

    limit = config["rainfall"]["chirps"]["max_valid_mm_per_day"]
    for run in consecutive_runs(todo):
        data = read_days(run[0].year, run[0].start_time, run[-1].end_time.normalize(), config, source)
        for month in run:
            days = None if data is None else data.sel(time=data["time"].dt.month == month.month)
            if days is None or days.sizes["time"] == 0:
                log.warning("%s: not published yet", month)
                continue
            if float(days["precip"].max()) > limit:
                log.warning("%s: daily rainfall above %s mm; inspect this month", month, limit)
            write_month(days, month, config, source)
    return summarise(wanted, config)


def summarise(months: list[pd.Period], config: dict[str, Any]) -> pd.DataFrame:
    """Coverage and land-mean rainfall of each stored month."""
    rows = []
    for month in months:
        path = month_path(month, config)
        if not path.exists():
            rows.append({"month": str(month), "days": f"0/{month.days_in_month}", "preliminary": 0, "mean_mm_per_day": np.nan, "max_mm_per_day": np.nan})
            continue
        with xr.open_dataset(path) as data:
            rows.append({
                "month": str(month),
                "days": f"{data.sizes['time']}/{month.days_in_month}",
                "preliminary": int(data["preliminary"].sum()),
                "mean_mm_per_day": float(data["precip"].mean()),
                "max_mm_per_day": float(data["precip"].max()),
            })
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------- GSMaP
class GSMaPNotReady(RuntimeError):
    """GSMaP cannot be downloaded yet; the message says what is missing."""


@dataclass
class GSMaPAdapter:
    """Hourly, gauge-adjusted GSMaP from JAXA G-Portal (HDF5).

    Reading works now: download files by hand from the G-Portal website and pass
    them to `read_hour`. Automatic transfer is a stub until an account exists and
    `rainfall.gsmap.remote_dir` is known.
    """

    config: dict[str, Any]
    username: str = ""
    password: str = field(default="", repr=False)
    host: str = ""

    @classmethod
    def from_env(cls, config: dict[str, Any], env_file: Path = PIPELINE_ROOT / ".env") -> GSMaPAdapter:
        load_dotenv(env_file)
        return cls(config, os.getenv("GSMAP_USER", ""), os.getenv("GSMAP_PASS", ""), os.getenv("GSMAP_HOST", ""))

    def filename_pattern(self, when: datetime) -> str:
        """Glob pattern of the file for the hour starting at `when` (UTC)."""
        return self.config["rainfall"]["gsmap"]["filename_pattern"].format(time=when)

    def fetch(self, when: datetime) -> Path:
        """Download one hour. Not available yet; always raises GSMaPNotReady."""
        settings = self.config["rainfall"]["gsmap"]
        missing = [name for name, value in (
            ("GSMAP_USER in .env", self.username),
            ("GSMAP_PASS in .env", self.password),
            ("rainfall.gsmap.remote_dir in config/pipeline.yaml", settings["remote_dir"]),
        ) if not value]
        reason = f"missing {', '.join(missing)}" if missing else "the SFTP transfer is not implemented yet"
        raise GSMaPNotReady(
            f"Cannot download {self.filename_pattern(when)} from {self.host or settings['host']}:{settings['port']}: {reason}. "
            "Download the file from the G-Portal website and use read_hour()."
        )

    def read_hour(self, path: Path, when: datetime) -> xr.DataArray:
        """Rain rate (mm/h) over the AOI from one GSMaP HDF5 file."""
        settings = self.config["rainfall"]["gsmap"]
        name = settings["dataset"]
        group = name.rsplit("/", 1)[0]
        with h5py.File(path, "r") as source:
            try:
                rain, lat, lon = (source[key][()] for key in (name, f"{group}/Latitude", f"{group}/Longitude"))
            except KeyError as exc:
                raise ValueError(f"{Path(path).name} is not a GSMaP hourly file: {exc}") from exc
        if lat.ndim == 2:  # coordinates are stored per cell; find which axis is latitude
            if np.ptp(lat[:, 0]) < np.ptp(lat[0]):
                rain, lat, lon = rain.T, lat.T, lon.T
            lat, lon = lat[:, 0], lon[0]
        data = xr.DataArray(
            np.where(rain < 0, np.nan, rain).astype("float32"), dims=("lat", "lon"),
            coords={"lat": snap(lat, settings["resolution_deg"]), "lon": snap(lon, settings["resolution_deg"])},
            name="precip_rate", attrs={"long_name": "gauge-adjusted hourly rain rate", "units": "mm h-1"},
        )
        data = crop_to_aoi(data.sortby("lat", ascending=False).sortby("lon"), self.config["aoi"])
        return data.expand_dims(time=[np.datetime64(when, "ns")])


# ------------------------------------------------------------------------- CLI
def main(
    season: list[int] = typer.Option([], help="Wet season by first year: 2026 means Oct 2026 to Mar 2027. Repeatable."),
    start: str = typer.Option("", help="First month, YYYY-MM. Use with --end."),
    end: str = typer.Option("", help="Last month, YYYY-MM, inclusive."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Fetch months again even if already final."),
    source: Source = typer.Option(Source.chc, help="chc: the CHIRPS server. aws: the copy on AWS, for GitHub Actions."),
    config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file."),
) -> None:
    """Fetch CHIRPS daily rainfall over Java."""
    setup_logging()
    try:
        config = load_config(config_path)
        months = [month for year in season for month in season_months(year)]
        if bool(start) != bool(end):
            raise ValueError("--start and --end must be used together")
        if start:
            months += list(pd.period_range(start, end, freq="M"))
        if not months:
            raise ValueError("Nothing to fetch: give --season, or --start and --end in order")
    except (ConfigError, ValueError) as exc:
        log.error("%s", exc)
        raise typer.Exit(code=2) from exc
    try:
        summary = run_chirps(months, config, overwrite, source)
    except (DownloadError, OSError) as exc:
        log.error("%s", exc)
        raise typer.Exit(code=1) from exc
    print()
    print(summary.to_string(index=False, na_rep="-", float_format=lambda value: f"{value:.1f}"))


if __name__ == "__main__":
    typer.run(main)
