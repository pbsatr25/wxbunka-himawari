"""Statistics per regency from Himawari or CHIRPS files.

    python -m src.gis.zonal_stats --name rain_202611 data/processed/rainfall/chirps/chirps_java_202611.nc
    python -m src.gis.zonal_stats --name cloud_202612 "data/processed/himawari_nc/2026/12/*.nc"

Writes to data/processed/zonal/:
    <name>.parquet, <name>.csv   one row per regency and time
    <name>.geojson               one feature per regency, summarised over the period

Himawari columns: b13_mean_k, b13_min_k, cold_fraction (B13 < 220 K) and
deep_convective_fraction (also SWD below the cirrus limit). CHIRPS columns:
rain_mean_mm and rain_max_mm (the wettest cell). Means are area-weighted.
"""

from __future__ import annotations

import glob
import logging
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import typer
import xarray as xr

from src.gis.aoi_setup import FIRST_NON_REGENCY, OTHER_LAND, load_weights, region_mean
from src.utils.config import DEFAULT_CONFIG, ConfigError, load_config, resolve_path
from src.utils.convection import cold_cloud, deep_convection
from src.utils.logger import setup_logging

log = logging.getLogger(__name__)

KEYS = ["time", "province_code", "province", "regency_code", "regency"]


def region_extreme(data: xr.DataArray, weights: pd.DataFrame, largest: bool) -> xr.DataArray:
    """Highest or lowest cell in each regency.

    Uses the cells at least half inside it or, for a city smaller than that, the
    cell it covers most.
    """
    cells = weights[(weights["regency_code"] != OTHER_LAND) & (weights["regency_code"] % 100 < FIRST_NON_REGENCY)]
    top = cells.groupby("regency_code")["fraction"].transform("max")
    cells = cells[cells["fraction"] >= np.minimum(top, 0.5)].sort_values("regency_code", kind="stable")
    rows, columns = (data.get_index(axis).get_indexer(cells[axis], method="nearest", tolerance=1e-4) for axis in ("lat", "lon"))
    if (rows < 0).any() or (columns < 0).any():
        raise ValueError("The data are not on the grid these weights were made for")
    values = data.transpose("time", "lat", "lon").values[:, rows, columns]
    codes, starts = np.unique(cells["regency_code"], return_index=True)
    reduce = np.fmax if largest else np.fmin  # both ignore missing cells
    return xr.DataArray(reduce.reduceat(values, starts, axis=1), dims=("time", "regency"), coords={"time": data["time"], "regency": codes})


def zonal_stats(data: xr.Dataset, config: dict[str, Any]) -> pd.DataFrame:
    """Tidy table, one row per regency and time, for either kind of file."""
    if "precip" in data:
        weights, rain = load_weights("chirps", config), data["precip"]
        columns = {"rain_mean_mm": region_mean(rain, weights), "rain_max_mm": region_extreme(rain, weights, largest=True)}
    elif {"B13", "SWD"} <= set(data.data_vars):
        weights, b13 = load_weights("himawari", config), data["B13"]
        observed = b13.notnull()
        columns = {
            "b13_mean_k": region_mean(b13, weights),
            "b13_min_k": region_extreme(b13, weights, largest=False),
            "cold_fraction": region_mean(cold_cloud(data, config).astype("float32").where(observed), weights),
            "deep_convective_fraction": region_mean(deep_convection(data, config).astype("float32").where(observed), weights),
        }
    else:
        raise ValueError("Expected a CHIRPS file (precip) or a Himawari file (B13 and SWD)")
    frames = [values.transpose("time", "regency").to_series().rename(name) for name, values in columns.items()]
    return pd.concat(frames, axis=1).rename_axis(index={"regency": "regency_code"}).reset_index()


def summarise(table: pd.DataFrame) -> pd.DataFrame:
    """One row per regency for the whole period."""
    rules = {
        "rain_total_mm": ("rain_mean_mm", lambda values: values.sum(min_count=1)), "rain_mean_mm": ("rain_mean_mm", "mean"), "rain_max_mm": ("rain_max_mm", "max"),
        "b13_mean_k": ("b13_mean_k", "mean"), "b13_min_k": ("b13_min_k", "min"),
        "cold_fraction": ("cold_fraction", "mean"), "deep_convective_fraction": ("deep_convective_fraction", "mean"),
    }
    chosen = {name: rule for name, rule in rules.items() if rule[0] in table}
    return table.groupby("regency_code").agg(time_steps=("time", "nunique"), **chosen).reset_index()


def run(paths: list[Path], name: str, config: dict[str, Any]) -> pd.DataFrame:
    """Process the files one at a time and write the three outputs."""
    tables = []
    for path in paths:
        with xr.open_dataset(path) as data:
            tables.append(zonal_stats(data.load(), config))
    table = pd.concat(tables, ignore_index=True)
    if table.duplicated(["time", "regency_code"]).any():
        raise ValueError("Some times appear in more than one input file")

    geo = resolve_path(config, "geo")
    regions = gpd.read_file(geo / "java_admin.gpkg", layer="regencies", ignore_geometry=True)
    table = table.merge(regions[KEYS[1:]], on="regency_code", how="left", validate="many_to_one")
    table = table[KEYS + [column for column in table if column not in KEYS]].sort_values(["time", "regency_code"], ignore_index=True)

    shapes = gpd.read_file(geo / "java_admin_web.geojson")
    shapes = shapes.loc[(shapes["level"] == "regency") & shapes["is_regency"], [*KEYS[1:], "geometry"]]
    shapes["regency_code"] = shapes["regency_code"].astype("int64")
    summary = shapes.merge(summarise(table).round(3), on="regency_code", validate="one_to_one")
    summary["period_start"], summary["period_end"] = (f"{when:%Y-%m-%dT%H:%MZ}" for when in (table["time"].min(), table["time"].max()))

    folder = resolve_path(config, "zonal")
    folder.mkdir(parents=True, exist_ok=True)
    table.to_parquet(folder / f"{name}.parquet", index=False)
    table.to_csv(folder / f"{name}.csv", index=False, float_format="%.3f")
    summary.to_file(folder / f"{name}.geojson", driver="GeoJSON", COORDINATE_PRECISION=5, RFC7946="YES")
    log.info("%s: %d regencies, %d times, written to %s", name, table["regency_code"].nunique(), table["time"].nunique(), folder)
    return table


def main(
    inputs: list[str] = typer.Argument(..., help="NetCDF files or patterns, all of the same kind."),
    name: str = typer.Option(..., help="Name of the output files."),
    config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file."),
) -> None:
    """Compute statistics per regency."""
    setup_logging()
    paths = sorted({Path(path) for pattern in inputs for path in glob.glob(pattern)})
    if not paths:
        log.error("No files match %s", " ".join(inputs))
        raise typer.Exit(code=2)
    try:
        run(paths, name, load_config(config_path))
    except (ConfigError, ValueError, OSError) as exc:
        log.error("%s", exc)
        raise typer.Exit(code=1) from exc


if __name__ == "__main__":
    typer.run(main)
