"""Administrative boundaries, land masks and regional averages for Java.

    python -m src.gis.aoi_setup

Writes to data/geo/:
    java_admin.gpkg                 layers `regencies` and `provinces` (for QGIS)
    java_admin_web.geojson          both layers, simplified, for the WebGIS
    java_land_sea_mask.nc           1 = Java land, 0 = sea or other land (Himawari grid)
    java_mask_<grid>.nc             land and Java fractions, region code per cell
    java_weights_<grid>.parquet     area of each region in each cell

<grid> is `himawari` (0.02 degrees) or `chirps` (0.05 degrees). Use region_mean()
with the weights for provincial and regency averages: small cities are narrower
than one rainfall cell, so a simple mask would lose them.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rioxarray  # noqa: F401  (registers the .rio accessor)
import typer
import xarray as xr
from rasterio.features import rasterize
from rasterio.transform import from_origin
from scipy.sparse import csr_matrix
from shapely import GeometryType, coverage_simplify, get_parts, get_type_id, multipolygons

from src.utils.config import DEFAULT_CONFIG, ConfigError, load_config, resolve_path
from src.utils.logger import setup_logging
from src.utils.remote import RangeFile
from src.utils.retry import DownloadError

log = logging.getLogger(__name__)

OTHER_LAND = -1
# BPS numbers regencies 01-69 and cities 71-79. Higher numbers are reservoirs
# and forest (3288, 3388, 3399): part of Java, but not administrative regions.
FIRST_NON_REGENCY = 80


# ------------------------------------------------------------------ Boundaries
def fetch_regencies(config: dict[str, Any]) -> gpd.GeoDataFrame:
    """Every Indonesian regency that touches the AOI, read from the remote archive."""
    source, aoi = config["boundaries"], config["aoi"]
    temp_root = resolve_path(config, "temp")
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="boundaries_", dir=temp_root, ignore_cleanup_errors=True) as folder:
        path = Path(folder) / source["member"]
        with RangeFile(source["archive_url"], config["retry"]) as remote, zipfile.ZipFile(remote) as archive:
            try:
                size = archive.getinfo(source["member"]).compress_size
            except KeyError as exc:
                raise ValueError(f"{source['member']} is not in the boundary archive") from exc
            log.info("Downloading %s (%.0f MB)", source["member"], size / 1e6)
            with archive.open(source["member"]) as packed, open(path, "wb") as sink:
                shutil.copyfileobj(packed, sink, length=1 << 20)
        return gpd.read_file(path, bbox=(aoi["lon_min"], aoi["lat_min"], aoi["lon_max"], aoi["lat_max"]))


def polygons_only(geometry: Any) -> Any:
    """Drop the zero-length lines that repairing a polygon can leave behind."""
    parts = get_parts(get_parts(geometry))
    return multipolygons(parts[get_type_id(parts) == GeometryType.POLYGON])


def tidy_regencies(raw: gpd.GeoDataFrame, config: dict[str, Any]) -> gpd.GeoDataFrame:
    """Keep BPS codes and names, repair geometries and mark the Java provinces."""
    needed = {"adm2_srcid", "adm2_name", "adm1_srcid", "adm1_name"}
    if missing := needed - set(raw.columns):
        raise ValueError(f"Boundary file lacks columns: {', '.join(sorted(missing))}")
    data = gpd.GeoDataFrame(
        {
            "regency_code": raw["adm2_srcid"].str.removeprefix("ID").astype(int),
            "regency": raw["adm2_name"],
            "province_code": raw["adm1_srcid"].str.removeprefix("ID").astype(int),
            "province": raw["adm1_name"].replace("Dki Jakarta", "DKI Jakarta"),
        },
        geometry=[polygons_only(shape) for shape in raw.geometry.make_valid()],
        crs=raw.crs,
    ).to_crs(config["grid"]["crs"])
    data["is_regency"] = data["regency_code"] % 100 < FIRST_NON_REGENCY
    data["in_java"] = data["province_code"].isin(config["boundaries"]["java_provinces"])
    return data.sort_values("regency_code", ignore_index=True)


def write_vectors(java: gpd.GeoDataFrame, config: dict[str, Any], folder: Path) -> None:
    """Full-detail GeoPackage for QGIS, simplified GeoJSON for the WebGIS."""
    java = java.drop(columns="in_java")
    provinces = java.dissolve("province_code", as_index=False)[["province_code", "province", "geometry"]]
    package, partial = folder / "java_admin.gpkg", folder / "java_admin.part.gpkg"
    partial.unlink(missing_ok=True)
    java.to_file(partial, layer="regencies", driver="GPKG")
    provinces.to_file(partial, layer="provinces", driver="GPKG")
    os.replace(partial, package)

    # coverage_simplify keeps shared borders identical, so no gaps appear.
    light = java.set_geometry(coverage_simplify(java.geometry.values, config["boundaries"]["web_simplify_deg"]), crs=java.crs)
    light_provinces = light.dissolve("province_code", as_index=False)[["province_code", "province", "geometry"]]
    web = pd.concat([light_provinces.assign(level="province"), light.assign(level="regency")], ignore_index=True)
    web["regency_code"] = web["regency_code"].astype("Int64")  # empty for provinces
    web["is_regency"] = web["is_regency"].eq(True)
    web.to_file(folder / "java_admin_web.geojson", driver="GeoJSON", COORDINATE_PRECISION=5, RFC7946="YES")


# ------------------------------------------------------------- Masks and weights
def grid_axes(resolution: float, aoi: dict[str, float]) -> tuple[np.ndarray, np.ndarray]:
    """Cell centres, north to south and west to east, as in the data files."""
    rows = round((aoi["lat_max"] - aoi["lat_min"]) / resolution)
    columns = round((aoi["lon_max"] - aoi["lon_min"]) / resolution)
    lat = np.round(aoi["lat_max"] - resolution * (np.arange(rows) + 0.5), 6)
    lon = np.round(aoi["lon_min"] + resolution * (np.arange(columns) + 0.5), 6)
    return lat, lon


def rasterize_fine(regencies: gpd.GeoDataFrame, resolution: float, config: dict[str, Any]) -> np.ndarray:
    """Regency code on a grid `oversample` times finer: 0 sea, -1 land outside Java."""
    aoi, step = config["aoi"], resolution / config["boundaries"]["oversample"]
    lat, lon = grid_axes(step, aoi)
    codes = regencies["regency_code"].where(regencies["in_java"], OTHER_LAND)
    return rasterize(
        zip(regencies.geometry, codes), out_shape=(len(lat), len(lon)),
        transform=from_origin(aoi["lon_min"], aoi["lat_max"], step, step), fill=0, dtype="int32",
    )


def cell_weights(fine: np.ndarray, resolution: float, config: dict[str, Any]) -> pd.DataFrame:
    """Share of each grid cell covered by each region: lat, lon, regency_code, fraction."""
    factor = config["boundaries"]["oversample"]
    lat, lon = grid_axes(resolution, config["aoi"])
    row, column = np.nonzero(fine)
    shares = (
        pd.DataFrame({"row": row // factor, "column": column // factor, "regency_code": fine[row, column]})
        .value_counts().rename("count").reset_index().sort_values(["regency_code", "row", "column"])
    )
    return pd.DataFrame({
        "lat": lat[shares["row"]], "lon": lon[shares["column"]],
        "regency_code": shares["regency_code"].to_numpy(), "fraction": shares["count"].to_numpy() / factor**2,
    })


def build_mask(weights: pd.DataFrame, resolution: float, config: dict[str, Any]) -> xr.Dataset:
    """Land and Java fractions, and the main region of each mostly-Java cell."""
    lat, lon = grid_axes(resolution, config["aoi"])
    java = weights[weights["regency_code"] != OTHER_LAND]

    def to_grid(frame: pd.DataFrame, column: str, dtype: str) -> np.ndarray:
        grid = np.zeros((len(lat), len(lon)), dtype)
        rows = np.rint((lat[0] - frame["lat"]) / resolution).astype(int)
        columns = np.rint((frame["lon"] - lon[0]) / resolution).astype(int)
        grid[rows, columns] = frame[column]
        return grid

    def total(frame: pd.DataFrame) -> np.ndarray:
        return to_grid(frame.groupby(["lat", "lon"], as_index=False)["fraction"].sum(), "fraction", "float32")

    java_fraction = total(java)
    main = java.sort_values("fraction").drop_duplicates(["lat", "lon"], keep="last")
    regency = np.where(java_fraction >= 0.5, to_grid(main, "regency_code", "int32"), 0).astype("int32")
    dims = ("lat", "lon")
    mask = xr.Dataset(
        {
            "land_fraction": (dims, total(weights), {"long_name": "fraction of cell that is land", "units": "1"}),
            "java_fraction": (dims, java_fraction, {"long_name": "fraction of cell in a Java province", "units": "1"}),
            "regency_code": (dims, regency, {"long_name": "BPS regency code, 0 where less than half the cell is Java"}),
            "province_code": (dims, regency // 100, {"long_name": "BPS province code, 0 where less than half the cell is Java"}),
        },
        coords={
            "lat": ("lat", lat, {"standard_name": "latitude", "units": "degrees_north", "axis": "Y"}),
            "lon": ("lon", lon, {"standard_name": "longitude", "units": "degrees_east", "axis": "X"}),
        },
        attrs={"Conventions": "CF-1.8", "title": "Land and administrative mask over Java",
               "source": f"BPS and OCHA administrative boundaries, CC BY-IGO, {config['boundaries']['page']}"},
    )
    return mask.rio.write_crs(config["grid"]["crs"], grid_mapping_name="crs")


def land_sea_mask(mask: xr.Dataset) -> xr.Dataset:
    """Binary mask: 1 where at least half the cell is Java land."""
    flag = (mask["java_fraction"] >= 0.5).astype("int8")
    flag.attrs = {"long_name": "Java land mask", "flag_values": np.array([0, 1], "int8"), "flag_meanings": "sea_or_other_land java_land"}
    return flag.to_dataset(name="java_land").assign_attrs(mask.attrs).rio.write_crs(mask.rio.crs, grid_mapping_name="crs")


def load_weights(grid: str, config: dict[str, Any]) -> pd.DataFrame:
    """Weights for `himawari` or `chirps` data, as written by this module."""
    path = resolve_path(config, "geo") / f"java_weights_{grid}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found; run: python -m src.gis.aoi_setup")
    return pd.read_parquet(path)


def region_mean(data: xr.DataArray, weights: pd.DataFrame, level: str = "regency") -> xr.DataArray:
    """Area-weighted mean over each `regency`, each `province`, or all of `java`.

    Missing cells are left out; a region with under half its area observed is NaN.
    """
    java = weights[weights["regency_code"] != OTHER_LAND]
    if level == "regency":
        java = java[java["regency_code"] % 100 < FIRST_NON_REGENCY]
    groups = {"regency": java["regency_code"], "province": java["regency_code"] // 100, "java": java["regency_code"] * 0}
    if level not in groups:
        raise ValueError(f"level must be one of {', '.join(groups)}")
    codes, region = np.unique(groups[level], return_inverse=True)

    rows, columns = (data.get_index(axis).get_indexer(java[axis], method="nearest", tolerance=1e-4) for axis in ("lat", "lon"))
    if (rows < 0).any() or (columns < 0).any():
        raise ValueError("The data are not on the grid these weights were made for")
    area = java["fraction"].to_numpy() * np.cos(np.deg2rad(java["lat"].to_numpy()))
    stacked = data.transpose(..., "lat", "lon")
    values = stacked.values.reshape(-1, data.sizes["lat"] * data.sizes["lon"]).T.astype("float64")
    matrix = csr_matrix((area, (region, rows * data.sizes["lon"] + columns)), shape=(len(codes), values.shape[0]))

    valid = np.isfinite(values)
    observed = matrix @ valid.astype("float64")
    with np.errstate(invalid="ignore", divide="ignore"):
        means = (matrix @ np.where(valid, values, 0.0)) / observed
    means[observed < 0.5 * np.asarray(matrix.sum(axis=1))] = np.nan

    others = stacked.dims[:-2]
    result = xr.DataArray(
        means.T.reshape(*(stacked.sizes[dim] for dim in others), len(codes)), dims=(*others, level),
        coords={**{dim: stacked[dim] for dim in others if dim in stacked.coords}, level: codes}, name=data.name, attrs=data.attrs,
    )
    return result.isel(java=0, drop=True) if level == "java" else result


# ---------------------------------------------------------------- Orchestration
def run(config: dict[str, Any]) -> gpd.GeoDataFrame:
    """Build every boundary product and return the Java regions."""
    regencies = tidy_regencies(fetch_regencies(config), config)
    java = regencies[regencies["in_java"]]
    expected = config["boundaries"]["expected_regencies"]
    if java["is_regency"].sum() != expected:
        log.warning("Found %d Java regencies, expected %d; check the source file", java["is_regency"].sum(), expected)

    folder = resolve_path(config, "geo")
    folder.mkdir(parents=True, exist_ok=True)
    write_vectors(java, config, folder)
    grids = {"himawari": config["grid"]["resolution_deg"], "chirps": config["rainfall"]["chirps"]["resolution_deg"]}
    for name, resolution in grids.items():
        weights = cell_weights(rasterize_fine(regencies, resolution, config), resolution, config)
        absent = set(java["regency_code"]) - set(weights["regency_code"])
        if absent:
            log.warning("%s grid: no cells for regencies %s", name, sorted(absent))
        weights.to_parquet(folder / f"java_weights_{name}.parquet", index=False)
        mask = build_mask(weights, resolution, config)
        mask.to_netcdf(folder / f"java_mask_{name}.nc", engine="netcdf4")
        if name == "himawari":
            land_sea_mask(mask).to_netcdf(folder / "java_land_sea_mask.nc", engine="netcdf4", encoding={"java_land": {"zlib": True}})
        log.info("%s grid: %d cells touch Java", name, weights.loc[weights["regency_code"] != OTHER_LAND, ["lat", "lon"]].drop_duplicates().shape[0])
    log.info("Wrote boundaries, masks and weights to %s", folder)
    return java


def main(config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file.")) -> None:
    """Build the Java boundaries, land masks and regional weights."""
    setup_logging()
    try:
        java = run(load_config(config_path))
    except (ConfigError, DownloadError, ValueError, OSError) as exc:
        log.error("%s", exc)
        raise typer.Exit(code=1) from exc
    print()
    print(java.groupby(["province_code", "province"])["is_regency"].sum().rename("regencies").reset_index().to_string(index=False))


if __name__ == "__main__":
    typer.run(main)
