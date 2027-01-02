"""Join the 6-hourly scenes of a month into one file for time-series analysis.

    python -m src.ingest.stacker --month 2026-12

Writes data/processed/himawari_monthly/himawari_java_6h_YYYYMM.nc. The single
scenes stay in place. Event scenes (10-minute) are left out, so every month has
the same time step, and so are scenes with too many missing pixels;
`missing_scenes` in the attributes counts absent and rejected times.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import typer
import xarray as xr

from src.ingest.himawari_pipeline import output_paths, scene_times
from src.utils.config import DEFAULT_CONFIG, ConfigError, load_config, resolve_path
from src.utils.logger import setup_logging

log = logging.getLogger(__name__)

CHUNK = {"lat": 45, "lon": 55}  # whole month in time, small blocks in space


def stack_month(month: pd.Period, config: dict[str, Any]) -> Path:
    """Write one month and return its path."""
    times = scene_times("macro", month.start_time.to_pydatetime(), month.end_time.to_pydatetime(), config["himawari"]["sampling"])
    paths = [path for when in times if (path := output_paths(when, config)[0]).exists()]
    if not paths:
        raise FileNotFoundError(f"No 6-hourly scenes on disk for {month}")
    scenes, limit = [], config["qa"]["max_nan_fraction"]
    for path in paths:
        with xr.open_dataset(path) as scene:
            missing = float(scene["B13"].isnull().mean())
            if missing >= limit:
                log.warning("%s left out: %.0f%% missing pixels", path.name, 100 * missing)
                continue
            scenes.append(scene.load())
    if not scenes:
        raise ValueError(f"No usable 6-hourly scenes for {month}")
    bands = [*config["himawari"]["bands"], *config["himawari"]["derived"]]
    data = xr.concat([scene[bands] for scene in scenes], dim="time", join="exact", combine_attrs="drop_conflicts")
    data = data.rio.write_crs(config["grid"]["crs"], grid_mapping_name="crs")
    data.attrs |= {"platform": ", ".join(sorted({scene.attrs["platform"] for scene in scenes})), "missing_scenes": len(times) - len(scenes)}

    options = config["output"]["netcdf"]
    chunks = (len(scenes), min(CHUNK["lat"], data.sizes["lat"]), min(CHUNK["lon"], data.sizes["lon"]))
    encoding: dict[str, Any] = {
        name: {"zlib": options["zlib"], "complevel": options["complevel"], "dtype": options["dtype"],
               "_FillValue": np.float32(np.nan), "chunksizes": chunks} for name in bands
    }
    encoding["time"] = {"units": "minutes since 1970-01-01 00:00:00", "calendar": "standard", "dtype": "int64"}
    for name in data.variables:
        data[name].encoding = {}
    target = resolve_path(config, "himawari_monthly") / f"himawari_java_6h_{month.year}{month.month:02d}.nc"
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".nc.part")
    try:
        data.to_netcdf(partial, engine="netcdf4", encoding=encoding)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    log.info("%s: %d scenes, %d missing, %.0f MB", target.name, len(scenes), len(times) - len(scenes), target.stat().st_size / 1e6)
    return target


def main(
    month: list[str] = typer.Option(..., "--month", help="YYYY-MM. Repeatable."),
    config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file."),
) -> None:
    """Build monthly 6-hourly files."""
    setup_logging()
    try:
        config = load_config(config_path)
        for text in month:
            stack_month(pd.Period(datetime.strptime(text, "%Y-%m"), "M"), config)
    except (ConfigError, ValueError, OSError) as exc:
        log.error("%s", exc)
        raise typer.Exit(code=1) from exc


if __name__ == "__main__":
    typer.run(main)
