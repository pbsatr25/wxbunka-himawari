"""Write the files the TaniJawa Watch site reads, into web/public/data/.

    python -m src.viz.export_web_data

Everything comes from files already on disk; nothing is downloaded. Settings are
in the `web` section of config/pipeline.yaml. Rain figures are means over cropland
when src.gis.cropland has run, otherwise over the whole regency; meta.json says which.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import typer
import xarray as xr
from PIL import Image
from scipy.ndimage import median_filter
from shapely import MultiLineString, coverage_simplify, get_parts

from src.gis.aoi_setup import OTHER_LAND, load_weights, region_mean
from src.gis.cropland import EARTH_KM_PER_DEG, cropland_area_km2
from src.gis.zonal_stats import zonal_stats
from src.utils.config import DEFAULT_CONFIG, PIPELINE_ROOT, ConfigError, load_config, resolve_path
from src.utils.convection import cold_cloud, deep_convection
from src.utils.logger import setup_logging

log = logging.getLogger(__name__)

PROVINCES = {31: "DKI Jakarta", 32: "West Java", 33: "Central Java", 34: "DI Yogyakarta", 35: "East Java", 36: "Banten"}
# Upper edge of each class (K) and its colour, as in the legend of the site.
CLOUD_CLASSES = [(240, "#22D3EE"), (224, "#FACC15"), (216, "#F97316"), (208, "#EF4444"), (205, "#A855F7")]


# ------------------------------------------------------------------ Dekads
def dekad_label(day: pd.Timestamp) -> str:
    """2027-01-07 -> 2027-01-D1. The third dekad runs to the end of the month."""
    return f"{day:%Y-%m}-D{min((day.day - 1) // 10 + 1, 3)}"


def dekad_days(label: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """First and last day of a dekad."""
    month, part = pd.Period(label[:7]), int(label[-1])
    first = month.start_time + pd.Timedelta(days=10 * (part - 1))
    return first, month.end_time.normalize() if part == 3 else first + pd.Timedelta(days=9)


def season_dekads(start_year: int) -> list[str]:
    """The 18 dekads of a wet season, October to March."""
    return [f"{month}-D{part}" for month in pd.period_range(f"{start_year}-10", periods=6, freq="M") for part in (1, 2, 3)]


def season_name(start_year: int) -> str:
    return f"{start_year}_{(start_year + 1) % 100:02d}"


def dekad_totals(daily: pd.DataFrame, start_year: int) -> pd.DataFrame:
    """Rain per dekad (columns) from daily rain (rows = days); incomplete dekads are NaN."""
    totals = {}
    for label in season_dekads(start_year):
        days = daily.reindex(pd.date_range(*dekad_days(label)))
        totals[label] = days.sum(min_count=len(days))
    return pd.DataFrame(totals)


# ------------------------------------------------------- Planting calendar
def onset_index(rain: np.ndarray, threshold: float, run: int) -> int | None:
    """First dekad of the first run of `run` consecutive wet dekads (BMKG rule)."""
    wet = np.asarray(rain) >= threshold
    for start in range(len(wet) - run + 1):
        if wet[start:start + run].all():
            return start
    return None


def planting(rain: np.ndarray, threshold: float, run: int) -> tuple[str, int, int]:
    """Status, earliest dekad the onset can have, and wet dekads in a row, at the last dekad of `rain`.

    Once a wet dekad has been followed by a dry one, the risk of a false start
    stays until the onset is confirmed, even while it rains again.
    """
    onset = onset_index(rain, threshold, run)
    wet = np.asarray(rain) >= threshold
    streak = len(wet) if wet.all() else int(np.argmin(wet[::-1]))
    if onset is not None:
        return "ready_to_plant", onset, streak
    broken = (wet[:-1] & ~wet[1:]).any()
    status = "false_start" if broken else "transition_caution" if streak else "delay_planting"
    return status, len(wet) - streak, streak


# ------------------------------------------------------------------- Images
def mercator_rows(lat: np.ndarray, height: int) -> np.ndarray:
    """Row of a north-to-south latitude grid for each row of a Web Mercator image."""
    step = abs(lat[1] - lat[0])
    edges = np.array([lat[0] + step / 2, lat[-1] - step / 2])
    to_y = lambda degrees: np.arctanh(np.sin(np.deg2rad(degrees)))
    y = np.linspace(*to_y(edges), height * 2 + 1)[1::2]
    return np.clip(((edges[0] - np.rad2deg(np.arcsin(np.tanh(y)))) / step).astype(int), 0, len(lat) - 1)


def cloud_image(b13: np.ndarray, grey_clouds: bool) -> np.ndarray:
    """RGBA picture of B13 (K): coloured below 240 K, clear or grey above."""
    rgba = np.zeros((*b13.shape, 4), "uint8")
    if grey_clouds:
        rgba[..., :3] = 214
        rgba[..., 3] = np.nan_to_num(np.clip((284 - b13) / 44, 0, 1) ** 1.5 * 190).astype("uint8")
    for upper, colour in CLOUD_CLASSES:
        rgba[b13 < upper] = [int(colour[i:i + 2], 16) for i in (1, 3, 5)] + [235]
    return rgba


def outline_image(mask: np.ndarray, scale: int = 2) -> np.ndarray:
    """White outline of a mask, drawn at `scale` times its resolution."""
    big = np.pad(mask.repeat(scale, 0).repeat(scale, 1), 2)
    inner = big.copy()
    for axis in (0, 1):
        for shift in (-1, 1):
            inner &= np.roll(big, shift, axis)
    rgba = np.zeros((*big.shape, 4), "uint8")
    rgba[big & ~inner] = 255
    return rgba[2:-2, 2:-2]


def feather(rgba: np.ndarray, pixels: int = 14) -> np.ndarray:
    """Fade the borders, where the processed area ends but the clouds do not."""
    height, width = rgba.shape[:2]
    ramp = lambda size: np.clip((np.minimum(np.arange(size), np.arange(size)[::-1]) + 1) / pixels, 0, 1)
    out = rgba.copy()
    out[..., 3] = (rgba[..., 3] * np.minimum.outer(ramp(height), ramp(width))).astype("uint8")
    return out


def save_webp(rgba: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba).save(path, "WEBP", lossless=True, method=6)


# ------------------------------------------------------------------- Inputs
def season_rain(start_year: int, config: dict[str, Any]) -> xr.Dataset:
    """Daily CHIRPS rain for the months of a season that are on disk."""
    months = pd.period_range(f"{start_year}-10", periods=6, freq="M")
    folder = resolve_path(config, "rainfall") / "chirps"
    paths = [path for month in months if (path := folder / f"chirps_java_{month:%Y%m}.nc").exists()]
    if not paths:
        raise FileNotFoundError(f"No CHIRPS files for the {start_year} season in {folder}")
    return xr.concat([xr.load_dataset(path) for path in paths], "time", data_vars="minimal", coords="minimal", compat="override")


def scene_path(time: pd.Timestamp, config: dict[str, Any]) -> Path:
    return resolve_path(config, "himawari_nc") / f"{time:%Y/%m}" / f"himawari_java_{time:%Y%m%d_%H%M}.nc"


def cropland_weights(config: dict[str, Any]) -> pd.DataFrame | None:
    """Cropland of each regency in each rainfall cell, or None until src.gis.cropland has run."""
    return load_weights("chirps_cropland", config) if (resolve_path(config, "geo") / "java_weights_chirps_cropland.parquet").exists() else None


def regency_rain(start_year: int, config: dict[str, Any], farmed: list[int]) -> pd.DataFrame:
    """Dekad totals, one row per regency: over cropland where `farmed`, else over the whole regency."""
    precip = season_rain(start_year, config)["precip"]
    daily = region_mean(precip, load_weights("chirps", config)).to_pandas()
    if farmed:
        weights = cropland_weights(config)
        daily[farmed] = region_mean(precip, weights[weights["regency_code"].isin(farmed)]).to_pandas()[farmed]
    return dekad_totals(daily, start_year)


# ------------------------------------------------------------------ Outputs
def extreme_clouds(config: dict[str, Any]) -> tuple[pd.DataFrame, list[pd.Timestamp]]:
    """Events and coldest top per regency over the last days with 6-hourly scenes."""
    settings = config["web"]
    hours = config["himawari"]["sampling"]["macro"]["hours"]
    folder = resolve_path(config, "himawari_nc")
    newest = max(path.stem[-13:] for path in folder.glob("*/*/himawari_java_*.nc") if int(path.stem[-4:-2]) in hours and path.stem.endswith("00"))
    last = pd.to_datetime(newest, format="%Y%m%d_%H%M")
    times = [time for time in pd.date_range(last - pd.Timedelta(days=settings["extreme_cloud_days"]), last, freq="6h", inclusive="right")
             if scene_path(time, config).exists()]
    table = pd.concat([zonal_stats(xr.load_dataset(scene_path(time, config)), config) for time in times])
    table["event"] = table["deep_convective_fraction"] >= settings["extreme_cloud_min_fraction"]
    return table.groupby("regency_code").agg(events=("event", "sum"), coldest=("b13_min_k", "min")), times


def regency_records(
    rain: dict[int, pd.DataFrame], names: pd.DataFrame, clouds: pd.DataFrame, settings: dict[str, Any], cropland: pd.Series | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """One record per regency, and the newest complete dekad.

    With `cropland` (km2), a regency below the minimum gets no planting status.
    """
    threshold, run = settings["wet_dekad_mm"], settings["onset_dekads"]
    current, normal = rain[settings["season"]], rain[settings["normal_season"]]
    complete = current.columns[current.notna().all()]
    count = len(complete)
    if list(complete) != season_dekads(settings["season"])[:count] or count < settings["window_dekads"]:
        raise ValueError(f"Need at least {settings['window_dekads']} dekads without gaps since October, found {count}")
    window = range(count - settings["window_dekads"], count)
    number = lambda value, digits=1: None if pd.isna(value) else round(float(value), digits)

    records = []
    for code, row in names.iterrows():
        values, usual = current.loc[code].to_numpy()[:count], normal.loc[code].to_numpy()
        status, onset, streak = planting(values, threshold, run)
        usual_onset = onset_index(usual, threshold, run)
        delay = None if usual_onset is None else onset - usual_onset
        if delay is not None and status != "ready_to_plant":
            delay = max(delay, 0)  # not started yet: late only once the usual date has passed
        area = None if cropland is None else float(cropland.get(code, 0))
        if area is not None and area < settings["min_cropland_km2"]:
            status, delay = None, None
        others = {year: frame.loc[code].to_numpy() for year, frame in rain.items()}
        records.append({
            "regency_id": str(code), "name": row["regency"], "province": PROVINCES[code // 100],
            "cropland_area_km2": None if area is None else round(area, 2 if area < 10 else None), "planting_status": status, "wet_dekads_in_a_row": streak,
            "onset_delay_dekads": delay,
            "rain_since_oct1_mm": number(values.sum()), "normal_since_oct1_mm": number(usual[:count].sum()),
            "rainfall_anomaly_pct": number(100 * (values.sum() / usual[:count].sum() - 1)),
            "extreme_cloud_events_30d": int(clouds.loc[code, "events"]), "min_bt_b13_k": number(clouds.loc[code, "coldest"]),
            "dekad_history": [{
                "dekad": complete[i], "rain_mm": number(values[i]), "normal_mm": number(usual[i]),
                "el_nino_2015_mm": number(others[2015][i]), "el_nino_2023_mm": number(others[2023][i]),
            } for i in window],
        })
    return records, complete[-1]


def rain_front(config: dict[str, Any], dekads: list[str]) -> dict[str, Any]:
    """Mean rain over land per strip of longitude and dekad."""
    step = config["web"]["strip_step_deg"]
    rain = season_rain(config["web"]["season"], config)["precip"]
    land = load_weights("chirps", config)
    land = land[land["regency_code"] != OTHER_LAND].groupby(["lat", "lon"], as_index=False)["fraction"].sum()
    west = config["aoi"]["lon_min"]
    land["strip"] = ((land["lon"] - west) / step + 1e-6).astype(int)
    rows, columns = (rain.get_index(axis).get_indexer(land[axis], method="nearest", tolerance=1e-4) for axis in ("lat", "lon"))
    daily = pd.DataFrame(rain.values[:, rows, columns].T)
    valid = daily.notna().all(axis=1)
    weights = land["fraction"].where(valid, 0)
    means = daily.fillna(0).mul(weights, axis=0).groupby(land["strip"]).sum().div(weights.groupby(land["strip"]).sum(), axis=0)
    totals = dekad_totals(means.T.set_axis(rain.get_index("time")), config["web"]["season"])[dekads]
    strips = [round(west + step * index, 3) for index in totals.index]
    return {"step_deg": step, "west_edges": strips, "rain_mm": {label: [None if pd.isna(v) else round(v, 1) for v in totals[label]] for label in dekads}}


def export_replay(event: dict[str, Any], config: dict[str, Any], target: Path) -> dict[str, Any] | None:
    """Pictures and figures of one event; None when too few scenes are on disk."""
    times = pd.date_range(event["start_utc"], event["end_utc"], freq=f"{config['himawari']['sampling']['event']['step_minutes']}min")
    found = [time for time in times if scene_path(time, config).exists()]
    if len(found) < len(times) / 2:
        log.warning("Replay %s skipped: %d of %d scenes on disk", event["id"], len(found), len(times))
        return None
    weights = load_weights("himawari", config)
    frames = []
    for time in times:
        frame: dict[str, Any] = {"time_utc": f"{time:%Y-%m-%dT%H:%MZ}"}
        frames.append(frame)
        if time not in found:
            continue
        scene = xr.load_dataset(scene_path(time, config))
        b13, core = scene["B13"].values[0], deep_convection(scene, config).values[0]
        area = (config["grid"]["resolution_deg"] * EARTH_KM_PER_DEG) ** 2 * np.cos(np.deg2rad(scene["lat"].values))[:, None]
        over_regency = region_mean(deep_convection(scene, config).astype("float32").where(scene["B13"].notnull()), weights)
        rows, base = mercator_rows(scene["lat"].values, b13.shape[0]), f"{time:%H%M}"
        save_webp(feather(cloud_image(b13[rows], grey_clouds=True)), target / event["id"] / f"{base}_b13.webp")
        save_webp(outline_image(median_filter(core[rows], size=5)),  # drops specks; for the picture only
                  target / event["id"] / f"{base}_swd.webp")
        frame.update(
            b13=f"/data/events/{event['id']}/{base}_b13.webp", swd=f"/data/events/{event['id']}/{base}_swd.webp",
            coldest_k=round(float(np.nanmin(b13)), 1), cold_area_km2=int(round(float((cold_cloud(scene, config).values[0] * area).sum()), -2)),
            regencies_under_core=int((over_regency >= config["web"]["extreme_cloud_min_fraction"]).sum()),
        )
    peak = max((frame for frame in frames if "b13" in frame), key=lambda frame: frame["cold_area_km2"])
    info = {key: event[key] for key in ("id", "title", "date_label", "fact") if key in event}
    return {**info, "source_url": event.get("source_url"), "marker": event.get("marker"), "thumbnail": peak["b13"], "peak_utc": peak["time_utc"], "frames": frames}


def regency_shapes(config: dict[str, Any]) -> gpd.GeoDataFrame:
    shapes = gpd.read_file(resolve_path(config, "geo") / "java_admin_web.geojson")
    shapes = shapes[(shapes["level"] == "regency") & shapes["is_regency"]].reset_index(drop=True)
    shapes["geometry"] = coverage_simplify(shapes.geometry.values, config["web"]["simplify_deg"])
    shapes["regency_id"] = shapes["regency_code"].astype("int64").astype(str)
    return shapes[["regency_id", "regency", "province", "geometry"]]


def write_json(content: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    log.info("%s: %.0f kB", path.name, path.stat().st_size / 1e3)


def read_json(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def export_replays(config: dict[str, Any], folder: Path) -> list[dict[str, Any]]:
    """Every configured replay; one whose scenes are not on this computer stays as it was published."""
    published = {replay["id"]: replay for replay in read_json(folder / "index.json", [])}
    replays = [export_replay(event, config, folder) or published.get(event["id"]) for event in config["web"]["replays"]]
    return [replay for replay in replays if replay]


def run(config: dict[str, Any], target: Path) -> None:
    settings = config["web"]
    season = season_name(settings["season"])
    shapes = regency_shapes(config)
    names = shapes.assign(code=shapes["regency_id"].astype(int)).set_index("code")[["regency"]].sort_index()

    weights = cropland_weights(config)
    cropland = None if weights is None else cropland_area_km2(weights, config["rainfall"]["chirps"]["resolution_deg"])
    farmed = [] if cropland is None else sorted(cropland.index[cropland >= settings["min_cropland_km2"]])
    rain = {year: regency_rain(year, config, farmed) for year in {settings["season"], settings["normal_season"], 2015, 2023}}
    clouds, times = extreme_clouds(config)
    records, active = regency_records(rain, names, clouds, settings, cropland)
    dekads = [item["dekad"] for item in records[0]["dekad_history"]]

    daily = season_rain(settings["season"], config)
    first, last = pd.Timestamp(f"{settings['season']}-10-01"), dekad_days(active)[1]
    preliminary = bool(daily["preliminary"].sel(time=slice(first, last)).any())
    climate = pd.read_csv(resolve_path(config, "climate") / "climate_indices.csv", parse_dates=["month"]).set_index("month")
    seasons = pd.read_csv(resolve_path(config, "climate") / "wet_seasons.csv").set_index("start_year")
    oni, dmi = climate["oni"].dropna(), climate["dmi_cpc"].dropna()
    regime = lambda year: str(seasons.loc[year, "enso"]).replace("Nino", "Niño").replace("Nina", "Niña")

    latest = xr.load_dataset(scene_path(times[-1], config))
    picture = cloud_image(latest["B13"].values[0][mercator_rows(latest["lat"].values, latest.sizes["lat"])], grey_clouds=False)
    save_webp(feather(picture), target / "clouds" / "latest.webp")

    aoi = config["aoi"]
    meta = {
        "last_updated_utc": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}", "active_season": season, "active_dekad": active,
        "chirps_data_status": "preliminary" if preliminary else "final", "chirps_version": config["rainfall"]["chirps"]["version"],
        "chirps_last_day": str(daily["time"].values[-1])[:10],
        "rain_basis": "regency" if cropland is None else "cropland", "normal_season": season_name(settings["normal_season"]), "wet_dekad_mm": settings["wet_dekad_mm"],
        "climate_indices": {
            "oni_latest": round(float(oni.iloc[-1]), 2), "oni_regime": regime(settings["season"]), "oni_month": f"{oni.index[-1]:%Y-%m}",
            "dmi_latest": round(float(dmi.iloc[-1]), 2), "dmi_month": f"{dmi.index[-1]:%Y-%m}", "source": "NOAA CPC",
        },
        "available_seasons": [season] + [season_name(year) for year in settings["compare_seasons"]],
        "season_regimes": {season_name(year): regime(year) for year in settings["compare_seasons"]},
        "clouds": {
            "image_url": "/data/clouds/latest.webp", "time_utc": f"{times[-1]:%Y-%m-%dT%H:%MZ}", "first_utc": f"{times[0]:%Y-%m-%dT%H:%MZ}", "scenes": len(times),
            "min_fraction": settings["extreme_cloud_min_fraction"],
        },
        "image_bounds": [aoi["lon_min"], aoi["lat_min"], aoi["lon_max"], aoi["lat_max"]],
    }
    # Same figures as before: keep the old time, so a run without new data changes no file.
    published = read_json(target / "meta.json", {})
    table_path = target / "seasons" / f"regencies_{season}.json"
    if records == read_json(table_path, None) and {**published, "last_updated_utc": meta["last_updated_utc"]} == meta:
        meta["last_updated_utc"] = published["last_updated_utc"]
    write_json(meta, target / "meta.json")
    write_json(records, table_path)
    write_json(rain_front(config, dekads), target / "seasons" / f"summary_{season}.json")

    shapes = shapes.assign(province=shapes["regency_id"].str[:2].astype(int).map(PROVINCES)).rename(columns={"regency": "name"})
    shapes.to_file(target / "java_regencies.geojson", driver="GeoJSON", COORDINATE_PRECISION=4, RFC7946="YES")
    log.info("java_regencies.geojson: %.0f kB", (target / "java_regencies.geojson").stat().st_size / 1e3)

    # Outer coast only, drawn over the antenna pictures; islets under ~5 km2 are left out.
    coast = [part.exterior.simplify(0.01) for part in get_parts(shapes.geometry.union_all()) if part.area > 4e-4]
    gpd.GeoSeries([MultiLineString(coast)], crs=shapes.crs).to_file(target / "java_coast.geojson", driver="GeoJSON", COORDINATE_PRECISION=3)

    table = pd.DataFrame(records)
    table.insert(4, "rain_basis", ["cropland" if int(code) in farmed else "regency" for code in table["regency_id"]])
    history = pd.DataFrame([{f"rain_mm_{item['dekad']}": item["rain_mm"] for item in record["dekad_history"]} for record in records])
    (target / "exports").mkdir(parents=True, exist_ok=True)
    pd.concat([table.drop(columns="dekad_history"), history], axis=1).to_csv(target / "exports" / "tanijawa_regencies_latest.csv", index=False)

    write_json(export_replays(config, target / "events"), target / "events" / "index.json")
    snapshots = target / "crossval" / "snapshots.json"
    if not snapshots.exists():  # filled in by hand after the first antenna capture
        write_json([], snapshots)
    log.info("Dekad %s: %s", active, table["planting_status"].value_counts().to_dict())


def main(
    target: Path = typer.Option(PIPELINE_ROOT.parent / "web" / "public" / "data", help="Folder to write to."),
    config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file."),
) -> None:
    """Write the data files of the site."""
    setup_logging()
    try:
        run(load_config(config_path), target)
    except (ConfigError, ValueError, KeyError, OSError) as exc:
        log.error("%s: %s", type(exc).__name__, exc)
        raise typer.Exit(code=1) from exc


if __name__ == "__main__":
    typer.run(main)
