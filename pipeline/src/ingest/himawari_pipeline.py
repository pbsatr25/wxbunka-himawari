"""Module 2: Himawari-8/9 ingestion for the Java AOI.

    python -m src.ingest.himawari_pipeline --mode macro --start 2026-12-01 --end 2026-12-31
    python -m src.ingest.himawari_pipeline --mode event --start 2026-12-15T06:00 --end 2026-12-15T12:00 --cog

Each scene is downloaded to a temporary folder, calibrated to brightness
temperature, resampled to the Java grid, saved as NetCDF4 (optionally B13 as a
COG), logged in the Parquet catalog, and its raw files are deleted.

All times are UTC. Run one instance at a time: the catalog is a single file.
"""

from __future__ import annotations

import bz2
import errno
import gc
import logging
import os
import shutil
import tempfile
import time
import warnings
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any

import aiohttp
import botocore.exceptions
import numpy as np
import pandas as pd
import rioxarray  # noqa: F401  (registers the .rio accessor)
import s3fs
import typer
import xarray as xr
from pyresample.geometry import AreaDefinition

from src.utils.config import DEFAULT_CONFIG, PIPELINE_ROOT, ConfigError, load_config, resolve_path
from src.utils.logger import setup_logging
from src.utils.retry import make_retrying

log = logging.getLogger(__name__)

TEMP_PREFIX = "himawari_"
DONE = ("ok", "qa_failed")  # statuses that are not processed again
CATALOG_COLUMNS = [
    "timestamp", "satellite", "status", "min_bt_b13_k", "max_bt_b13_k", "nan_fraction",
    "output_path", "cog_path", "source_layout", "download_mb", "message", "processed_at",
]
LONG_NAMES = {
    "B08": "AHI band 08 (6.2 um, upper-level water vapour) brightness temperature",
    "B13": "AHI band 13 (10.4 um, clean infrared window) brightness temperature",
    "B15": "AHI band 15 (12.4 um, dirty infrared window) brightness temperature",
}


class SceneUnavailable(LookupError):
    """The archive does not hold every file the scene needs."""


class IncompleteDownload(OSError):
    """A downloaded file has the wrong size."""


class Mode(str, Enum):
    macro = "macro"
    event = "event"


@dataclass
class SceneResult:
    """One row of the catalog."""

    timestamp: datetime
    satellite: str = ""
    status: str = "failed"
    min_bt_b13_k: float = np.nan
    max_bt_b13_k: float = np.nan
    nan_fraction: float = np.nan
    output_path: str = ""
    cog_path: str = ""
    source_layout: str = ""
    download_mb: float = np.nan
    message: str = ""
    processed_at: datetime | None = None


# ------------------------------------------------------------ Times and S3 keys
def parse_bound(text: str, is_end: bool) -> datetime:
    """Parse a UTC bound. A bare end date means the whole of that day."""
    value = datetime.fromisoformat(text)
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    if is_end and len(text.strip()) == 10:
        value += timedelta(hours=23, minutes=50)
    return value


def scene_times(mode: str, start: datetime, end: datetime, sampling: dict[str, Any]) -> list[datetime]:
    """Nominal scene times between start and end, both inclusive."""
    if end < start:
        raise ValueError(f"End {end} is before start {start}")
    if mode == "macro":
        hours = sampling["macro"]["hours"]
        days = pd.date_range(start.date(), end.date(), freq="D")
        times = [day.to_pydatetime() + timedelta(hours=hour) for day in days for hour in sorted(hours)]
        return [t for t in times if start <= t <= end]
    step = f"{sampling['event']['step_minutes']}min"
    return [t.to_pydatetime() for t in pd.date_range(pd.Timestamp(start).ceil(step), end, freq=step)]


def route(when: datetime, routing: list[dict[str, Any]]) -> dict[str, Any]:
    """The bucket and platform in service at a given time."""
    for rule in routing:
        starts = datetime.fromisoformat(rule["start"]) <= when
        if starts and (rule["end"] is None or when < datetime.fromisoformat(rule["end"])):
            return rule
    raise SceneUnavailable(f"No Himawari archive covers {when:%Y-%m-%d %H:%M} UTC")


def build_key(when: datetime, band: str, segment: str, himawari: dict[str, Any]) -> str:
    """Full S3 path (bucket included) of one HSD file."""
    rule = route(when, himawari["routing"])
    return himawari["key_template"].format(
        bucket=rule["bucket"], platform=rule["platform"], product=himawari["product"],
        resolution_code=himawari["resolution_code"], time=when, band=band, segment=segment,
    )


def select_files(when: datetime, sizes: dict[str, int], himawari: dict[str, Any]) -> tuple[str, list[str]]:
    """Choose segment files if the scene has them all, else the full-disk files."""
    layouts = {"segments": himawari["segments"], "full_disk": [himawari["full_disk_segment"]]}
    missing: dict[str, list[str]] = {}
    for layout, segments in layouts.items():
        keys = [build_key(when, band, segment, himawari) for band in himawari["bands"] for segment in segments]
        missing[layout] = [key for key in keys if not sizes.get(key)]
        if not missing[layout]:
            return layout, keys
    absent = ", ".join(key.rsplit("/", 1)[-1] for key in missing["segments"])
    raise SceneUnavailable(f"Not in the archive: {absent}")


# -------------------------------------------------------------------- Download
def is_transient_s3(exc: BaseException) -> bool:
    """True for network and server errors, False for missing files or a full disk."""
    if isinstance(exc, (FileNotFoundError, PermissionError)):
        return False
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return False
    return isinstance(exc, (OSError, TimeoutError, aiohttp.ClientError, botocore.exceptions.BotoCoreError))


def list_scene(fs: s3fs.S3FileSystem, when: datetime, himawari: dict[str, Any], retry: dict[str, Any]) -> dict[str, int]:
    """Names and sizes of every file in the scene's S3 folder."""
    folder = build_key(when, "B13", "S0000", himawari).rsplit("/", 1)[0]
    try:
        entries = make_retrying(retry, is_transient_s3)(fs.ls, folder, detail=True, refresh=True)
    except FileNotFoundError as exc:
        raise SceneUnavailable(f"No files at s3://{folder}/") from exc
    return {entry["name"]: entry["size"] for entry in entries}


def download(fs: s3fs.S3FileSystem, keys: list[str], sizes: dict[str, int], folder: Path, retry: dict[str, Any]) -> list[Path]:
    """Download the files concurrently and check their sizes."""
    targets = {key: folder / key.rsplit("/", 1)[-1] for key in keys}

    def _get() -> None:
        pending = [key for key, path in targets.items() if not path.exists() or path.stat().st_size != sizes[key]]
        if pending:
            fs.get(pending, [str(targets[key]) for key in pending])
        for key, path in targets.items():
            if not path.exists() or path.stat().st_size != sizes[key]:
                raise IncompleteDownload(f"Incomplete download: {path.name}")

    make_retrying(retry, is_transient_s3)(_get)
    return list(targets.values())


def decompress(path: Path) -> Path:
    """Unpack a .bz2 file next to itself and delete the compressed copy."""
    target = path.with_suffix("")
    with bz2.open(path, "rb") as source, open(target, "wb") as sink:
        shutil.copyfileobj(source, sink, length=1 << 20)
    path.unlink()
    return target


def remove_folder(folder: Path) -> None:
    """Delete a folder; on Windows, wait for memory-mapped files to be released."""
    for attempt in range(5):
        gc.collect()
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.5 * (attempt + 1))
    log.warning("Could not delete temporary folder %s", folder)


def remove_stale_folders(temp_root: Path, older_than_hours: int = 24) -> None:
    """Clear raw files left behind by a run that was killed."""
    limit = time.time() - older_than_hours * 3600
    for folder in temp_root.glob(f"{TEMP_PREFIX}*"):
        if folder.is_dir() and folder.stat().st_mtime < limit:
            log.info("Removing leftover temporary folder %s", folder.name)
            remove_folder(folder)


# ------------------------------------------------------------------ Processing
def target_area(config: dict[str, Any]) -> AreaDefinition:
    """The standard Java grid."""
    aoi, grid = config["aoi"], config["grid"]
    return AreaDefinition(
        aoi["name"], "Java AOI", aoi["name"], grid["crs"], grid["width"], grid["height"],
        (aoi["lon_min"], aoi["lat_min"], aoi["lon_max"], aoi["lat_max"]),
    )


def load_and_resample(files: list[Path], config: dict[str, Any]) -> dict[str, np.ndarray]:
    """Calibrated bands on the Java grid, as in-memory arrays."""
    from satpy import Scene  # slow import, needed only here

    himawari, aoi = config["himawari"], config["aoi"]
    scene = Scene(reader=himawari["reader"], filenames=[str(path) for path in files])
    scene.load(himawari["bands"], calibration=himawari["calibration"])
    margin = 0.5
    cropped = scene.crop(ll_bbox=(aoi["lon_min"] - margin, aoi["lat_min"] - margin, aoi["lon_max"] + margin, aoi["lat_max"] + margin))
    resampled = cropped.resample(target_area(config), resampler="nearest", radius_of_influence=himawari["radius_of_influence_m"])
    with warnings.catch_warnings():
        # Pixels without a valid radiance become NaN, which the QA step counts.
        warnings.filterwarnings("ignore", message="invalid value encountered in log", category=RuntimeWarning)
        bands = xr.Dataset({band: (("y", "x"), resampled[band].data) for band in himawari["bands"]}).compute()
    return {band: bands[band].values.astype("float32") for band in himawari["bands"]}


def build_dataset(bands: dict[str, np.ndarray], when: datetime, satellite: str, config: dict[str, Any]) -> xr.Dataset:
    """Assemble a CF-compliant dataset with dimensions (time, lat, lon)."""
    aoi, grid, himawari = config["aoi"], config["grid"], config["himawari"]
    step = grid["resolution_deg"]
    lon = np.round(aoi["lon_min"] + step * (np.arange(grid["width"]) + 0.5), 6)
    lat = np.round(aoi["lat_max"] - step * (np.arange(grid["height"]) + 0.5), 6)
    dims = ("time", "lat", "lon")

    data = xr.Dataset(coords={
        "time": ("time", [np.datetime64(when, "ns")], {"standard_name": "time", "long_name": "nominal scan start time", "axis": "T"}),
        "lat": ("lat", lat, {"standard_name": "latitude", "units": "degrees_north", "axis": "Y"}),
        "lon": ("lon", lon, {"standard_name": "longitude", "units": "degrees_east", "axis": "X"}),
    })
    for band, values in bands.items():
        data[band] = (dims, values[np.newaxis], {
            "standard_name": "toa_brightness_temperature", "long_name": LONG_NAMES.get(band, band), "units": "K",
        })
    for name, rule in himawari["derived"].items():
        data[name] = (dims, (bands[rule["minuend"]] - bands[rule["subtrahend"]])[np.newaxis], {
            "long_name": f"split window difference ({rule['minuend']} - {rule['subtrahend']})", "units": rule["units"],
        })
    data = data.rio.write_crs(grid["crs"], grid_mapping_name="crs")
    data.attrs = {
        "Conventions": "CF-1.8",
        "title": "Himawari AHI brightness temperature over Java",
        "platform": satellite,
        "instrument": "AHI",
        "source": f"{himawari['product']} Himawari Standard Data, NOAA Open Data on AWS",
        "processing": f"Nearest-neighbour resampling to {grid['crs']}, {step} degrees",
        "history": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} created by himawari_pipeline.py",
    }
    return data


def qa_metrics(data: xr.Dataset, qa: dict[str, Any]) -> dict[str, Any]:
    """Range and completeness of the reference band over the AOI."""
    values = data[qa["reference_band"]].values
    nan_fraction = float(np.isnan(values).mean())
    low, high = (float(np.nanmin(values)), float(np.nanmax(values))) if nan_fraction < 1 else (np.nan, np.nan)
    problems = []
    if nan_fraction >= qa["max_nan_fraction"]:
        problems.append(f"{nan_fraction:.1%} missing pixels")
    if low < qa["min_valid_k"] or high > qa["max_valid_k"]:
        problems.append(f"range {low:.1f}-{high:.1f} K is implausible")
    return {
        "status": "qa_failed" if problems else "ok", "message": "; ".join(problems),
        "min_bt_b13_k": low, "max_bt_b13_k": high, "nan_fraction": nan_fraction,
    }


# --------------------------------------------------------------------- Outputs
def output_paths(when: datetime, config: dict[str, Any]) -> tuple[Path, Path]:
    stem = f"himawari_java_{when:%Y%m%d_%H%M}"
    month = f"{when:%Y/%m}"
    band = config["output"]["cog"]["band"]
    return (
        resolve_path(config, "himawari_nc") / month / f"{stem}.nc",
        resolve_path(config, "himawari_cog") / month / f"{stem}_{band}.tif",
    )


def write_netcdf(data: xr.Dataset, path: Path, options: dict[str, Any]) -> None:
    """Write through a temporary name, so a partial file is never mistaken for a scene."""
    path.parent.mkdir(parents=True, exist_ok=True)
    encoding: dict[str, Any] = {
        name: {"zlib": options["zlib"], "complevel": options["complevel"], "dtype": options["dtype"], "_FillValue": np.float32(np.nan)}
        for name in data.data_vars
    }
    encoding |= {"lat": {"_FillValue": None}, "lon": {"_FillValue": None}}
    encoding["time"] = {"units": "minutes since 1970-01-01 00:00:00", "calendar": "standard", "dtype": "int64"}
    partial = path.with_suffix(".nc.part")
    try:
        data.to_netcdf(partial, engine="netcdf4", format="NETCDF4", encoding=encoding)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def write_cog(data: xr.Dataset, path: Path, options: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.stem}.part.tif")
    raster = data[options["band"]].isel(time=0, drop=True).rio.set_spatial_dims("lon", "lat")
    try:
        raster.rio.write_nodata(np.nan).rio.to_raster(partial, driver="COG", compress=options["compress"])
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def relative(path: Path) -> str:
    """Repository-relative path, so the catalog works on every team member's PC."""
    return path.relative_to(PIPELINE_ROOT).as_posix() if path.is_relative_to(PIPELINE_ROOT) else str(path)


def load_catalog(path: Path) -> pd.DataFrame:
    return pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=CATALOG_COLUMNS)


def update_catalog(path: Path, result: SceneResult) -> None:
    """Insert or replace the row of one scene."""
    row = pd.DataFrame([asdict(result)], columns=CATALOG_COLUMNS)
    row[["timestamp", "processed_at"]] = row[["timestamp", "processed_at"]].astype("datetime64[ns]")
    if path.exists():
        old = load_catalog(path)
        row = pd.concat([old[old["timestamp"] != row["timestamp"].iloc[0]], row], ignore_index=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".parquet.part")
    row.sort_values("timestamp").to_parquet(partial, index=False)
    os.replace(partial, path)


def is_done(when: datetime, catalog: pd.DataFrame, config: dict[str, Any], need_cog: bool) -> bool:
    """True if the scene is catalogued as finished and its files still exist."""
    nc_path, cog_path = output_paths(when, config)
    if not nc_path.exists() or (need_cog and not cog_path.exists()):
        return False
    rows = catalog[catalog["timestamp"] == pd.Timestamp(when)]
    return not rows.empty and rows["status"].iloc[-1] in DONE


# --------------------------------------------------------------- Orchestration
def process_scene(when: datetime, fs: s3fs.S3FileSystem, config: dict[str, Any], make_cog: bool = False) -> SceneResult:
    """Run one scene from S3 to disk. Never raises for a bad scene."""
    himawari, retry = config["himawari"], config["retry"]
    result = SceneResult(timestamp=when)
    temp_root = resolve_path(config, "temp")
    temp_root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=temp_root))
    try:
        result.satellite = f"Himawari-{int(route(when, himawari['routing'])['platform'][1:])}"
        sizes = list_scene(fs, when, himawari, retry)
        result.source_layout, keys = select_files(when, sizes, himawari)
        result.download_mb = round(sum(sizes[key] for key in keys) / 1e6, 1)
        files = [decompress(path) for path in download(fs, keys, sizes, folder, retry)]
        data = build_dataset(load_and_resample(files, config), when, result.satellite, config)
        metrics = qa_metrics(data, config["qa"])

        nc_path, cog_path = output_paths(when, config)
        write_netcdf(data, nc_path, config["output"]["netcdf"])
        result.output_path = relative(nc_path)
        if make_cog:
            write_cog(data, cog_path, config["output"]["cog"])
            result.cog_path = relative(cog_path)
        for name, value in metrics.items():
            setattr(result, name, value)
    except SceneUnavailable as exc:
        result.status, result.message = "missing", str(exc)
    except Exception as exc:  # one bad scene must not stop a month-long run
        log.exception("%s failed", f"{when:%Y-%m-%d %H:%M}")
        result.status, result.message = "failed", f"{type(exc).__name__}: {exc}"
    finally:
        remove_folder(folder)
    result.processed_at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    return result


def run(times: list[datetime], config: dict[str, Any], make_cog: bool = False, overwrite: bool = False) -> dict[str, int]:
    """Process every scene not already done. Returns the number per status."""
    catalog_path = resolve_path(config, "catalog")
    catalog = load_catalog(catalog_path)
    todo = times if overwrite else [t for t in times if not is_done(t, catalog, config, make_cog)]
    counts = {"skipped": len(times) - len(todo)}
    log.info("%d scenes requested, %d already done, %d to process", len(times), counts["skipped"], len(todo))

    remove_stale_folders(resolve_path(config, "temp"))
    fs = s3fs.S3FileSystem(anon=True)
    for number, when in enumerate(todo, start=1):
        began = time.monotonic()
        result = process_scene(when, fs, config, make_cog)
        update_catalog(catalog_path, result)
        counts[result.status] = counts.get(result.status, 0) + 1
        log.info(
            "[%d/%d] %s %s %s: B13 %.1f-%.1f K, %.2f%% missing, %.1f MB, %.0f s%s", number, len(todo),
            f"{when:%Y-%m-%d %H:%M}", result.satellite, result.status, result.min_bt_b13_k, result.max_bt_b13_k,
            100 * result.nan_fraction, result.download_mb, time.monotonic() - began, f" ({result.message})" if result.message else "",
        )
    return counts


def main(
    mode: Mode = typer.Option(..., help="macro: 00, 06, 12, 18 UTC. event: every 10 minutes."),
    start: str = typer.Option(..., help="First time, UTC: 2026-12-01 or 2026-12-01T06:00."),
    end: str = typer.Option(..., help="Last time, UTC, inclusive. A bare date includes that whole day."),
    cog: bool = typer.Option(False, "--cog", help="Also write band 13 as a Cloud Optimized GeoTIFF."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Process scenes again even if already done."),
    config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file."),
) -> None:
    """Download, crop and catalogue Himawari scenes over Java."""
    setup_logging()
    try:
        config = load_config(config_path)
        times = scene_times(mode.value, parse_bound(start, False), parse_bound(end, True), config["himawari"]["sampling"])
    except (ConfigError, ValueError) as exc:
        log.error("%s", exc)
        raise typer.Exit(code=2) from exc
    if not times:
        log.error("No scene times between %s and %s", start, end)
        raise typer.Exit(code=2)
    counts = run(times, config, make_cog=cog or config["output"]["cog"]["enabled"], overwrite=overwrite)
    log.info("Finished: %s", ", ".join(f"{count} {status}" for status, count in counts.items()))
    if counts.get("failed"):
        raise typer.Exit(code=1)


if __name__ == "__main__":
    typer.run(main)
