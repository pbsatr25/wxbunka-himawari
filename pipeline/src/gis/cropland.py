"""Cropland share of each rainfall cell, from ESA WorldCover (10 m, 2021).

    python -m src.gis.cropland

Needs data/geo/java_admin.gpkg (src.gis.aoi_setup). Writes to data/geo/:
    worldcover/<tile>_java.tif              the map over Java, downloaded once (~95 MB)
    java_weights_chirps_cropland.parquet    cropland of each regency in each CHIRPS cell

The weights have the same columns as java_weights_chirps.parquet, so region_mean()
gives the mean rain over cropland. "Cropland" is every annual crop: paddy, but also
maize and vegetables. Tree crops are not in it.
"""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import typer
from rasterio.errors import RasterioError
from rasterio.features import rasterize
from shapely import box

from src.gis.aoi_setup import FIRST_NON_REGENCY, grid_axes
from src.utils.config import DEFAULT_CONFIG, ConfigError, load_config, resolve_path
from src.utils.logger import setup_logging

log = logging.getLogger(__name__)

EARTH_KM_PER_DEG = 111.32
REMOTE = {"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "GDAL_HTTP_MAX_RETRY": "5", "GDAL_HTTP_RETRY_DELAY": "2"}


def tile_names(shapes: gpd.GeoSeries, size: int) -> list[str]:
    """WorldCover tiles that hold land of these shapes, named by their south-west corner."""
    west, south, east, north = (int(np.floor(value / size)) * size for value in shapes.total_bounds)
    corners = [(x, y) for x in range(west, east + 1, size) for y in range(south, north + 1, size)]
    used = [(x, y) for x, y in corners if shapes.intersects(box(x, y, x + size, y + size)).any()]
    return [f"{'S' if y < 0 else 'N'}{abs(y):02d}{'W' if x < 0 else 'E'}{abs(x):03d}" for x, y in used]


def java_windows(source: rasterio.DatasetReader, shapes: gpd.GeoSeries) -> list[Any]:
    """Blocks of a raster that touch the shapes."""
    windows = [window for _, window in source.block_windows(1)]
    boxes = gpd.GeoSeries([box(*source.window_bounds(window)) for window in windows], crs=shapes.crs)
    touched = np.unique(shapes.sindex.query(boxes, predicate="intersects")[0])
    return [windows[index] for index in touched]


def fetch_tile(url: str, path: Path, shapes: gpd.GeoSeries, workers: int = 6) -> None:
    """Copy the blocks over Java; the rest of the file stays empty."""
    partial = path.with_suffix(".part.tif")
    with rasterio.Env(**REMOTE), rasterio.open(url) as first:
        windows = java_windows(first, shapes)
        profile = {"driver": "GTiff", "dtype": "uint8", "count": 1, "width": first.width, "height": first.height, "crs": first.crs,
                   "transform": first.transform, "nodata": 0, "tiled": True, "blockxsize": 1024, "blockysize": 1024, "compress": "deflate", "sparse_ok": True}

    def read(part: list[Any]) -> list[tuple[Any, np.ndarray]]:
        with rasterio.Env(**REMOTE), rasterio.open(url) as source:  # one reader per thread
            return [(window, source.read(1, window=window)) for window in part]

    try:
        with rasterio.open(partial, "w", **profile) as sink, ThreadPoolExecutor(workers) as pool:
            for blocks in pool.map(read, [windows[start:start + 8] for start in range(0, len(windows), 8)]):
                for window, values in blocks:
                    sink.write(values, 1, window=window)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)
    log.info("%s: %d blocks, %.0f MB on disk", path.name, len(windows), path.stat().st_size / 1e6)


def count_cropland(path: Path, regencies: gpd.GeoDataFrame, resolution: float, config: dict[str, Any]) -> pd.Series:
    """Cropland pixels by row, column of the rainfall grid and regency."""
    aoi, counts = config["aoi"], []
    with rasterio.open(path) as source:
        for window in java_windows(source, regencies.geometry):
            crops = source.read(1, window=window) == config["cropland"]["class_value"]
            if not crops.any():
                continue
            transform = source.window_transform(window)
            near = regencies.iloc[regencies.sindex.query(box(*source.window_bounds(window)), predicate="intersects")]
            codes = rasterize(zip(near.geometry, near["regency_code"]), out_shape=crops.shape, transform=transform, fill=0, dtype="int32")
            row, column = np.nonzero(crops & (codes > 0))
            lon, lat = transform.c + transform.a * (column + 0.5), transform.f + transform.e * (row + 0.5)
            # Sumenep has islands east of the AOI, where there is no rainfall data either.
            inside = (lon > aoi["lon_min"]) & (lon < aoi["lon_max"]) & (lat > aoi["lat_min"]) & (lat < aoi["lat_max"])
            frame = pd.DataFrame({
                "row": ((aoi["lat_max"] - lat[inside]) / resolution).astype(int), "column": ((lon[inside] - aoi["lon_min"]) / resolution).astype(int),
                "regency_code": codes[row, column][inside],
            })
            counts.append(frame.value_counts())
    return pd.concat(counts).groupby(level=[0, 1, 2]).sum() if counts else pd.Series(dtype="int64")


def cropland_area_km2(weights: pd.DataFrame, resolution: float) -> pd.Series:
    """Cropland per regency."""
    cell = (resolution * EARTH_KM_PER_DEG) ** 2 * np.cos(np.deg2rad(weights["lat"]))
    return (weights["fraction"] * cell).groupby(weights["regency_code"]).sum()


def run(config: dict[str, Any]) -> pd.DataFrame:
    settings, geo = config["cropland"], resolve_path(config, "geo")
    resolution = config["rainfall"]["chirps"]["resolution_deg"]
    regencies = gpd.read_file(geo / "java_admin.gpkg", layer="regencies")
    regencies = regencies[regencies["regency_code"] % 100 < FIRST_NON_REGENCY].reset_index(drop=True)
    folder = geo / "worldcover"
    folder.mkdir(parents=True, exist_ok=True)

    paths = []
    for name in tile_names(regencies.geometry, settings["tile_deg"]):
        url = settings["url"].format(tile=name)
        paths.append(folder / f"{url.rsplit('/', 1)[-1].removesuffix('.tif')}_java.tif")
        if not paths[-1].exists():
            fetch_tile(url, paths[-1], regencies.geometry)

    with rasterio.open(paths[0]) as source:
        per_cell = round(resolution / source.transform.a) ** 2
    with ThreadPoolExecutor(4) as pool:
        counts = pd.concat(pool.map(lambda path: count_cropland(path, regencies, resolution, config), paths)).groupby(level=[0, 1, 2]).sum()
    row, column, code = (counts.index.get_level_values(level).to_numpy() for level in range(3))
    lat, lon = grid_axes(resolution, config["aoi"])
    weights = pd.DataFrame({"lat": lat[row], "lon": lon[column], "regency_code": code, "fraction": counts.to_numpy() / per_cell})
    weights = weights.sort_values(["regency_code", "lat", "lon"], ascending=[True, False, True], ignore_index=True)
    weights.to_parquet(geo / "java_weights_chirps_cropland.parquet", index=False)
    log.info("Cropland: %.0f km2 in %d regencies", cropland_area_km2(weights, resolution).sum(), weights["regency_code"].nunique())
    return weights


def main(config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file.")) -> None:
    """Build the cropland weights of the rainfall grid."""
    setup_logging()
    try:
        run(load_config(config_path))
    except (ConfigError, ValueError, OSError, RasterioError) as exc:
        log.error("%s: %s", type(exc).__name__, exc)
        raise typer.Exit(code=1) from exc


if __name__ == "__main__":
    typer.run(main)
