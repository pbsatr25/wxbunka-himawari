"""Collect the regency statistics shown on the web page in one script file.

    python -m src.viz.web_data --rain rain_202611 --cloud cloud_6h_202612

Reads the tables that src.gis.zonal_stats wrote and data/geo/java_admin_web.geojson,
and writes web/data.js. A script instead of JSON, because browsers refuse to
fetch files when a page is opened from disk.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pandas as pd
import typer

from src.utils.config import DEFAULT_CONFIG, REPO_ROOT, ConfigError, load_config, resolve_path
from src.utils.logger import setup_logging

log = logging.getLogger(__name__)

WIB = pd.Timedelta(hours=7)
KELVIN = 273.15


def _numbers(values: pd.Series, digits: int) -> list[float | None]:
    return [None if pd.isna(value) else round(float(value), digits) for value in values]


def _month(table: pd.DataFrame) -> pd.Period:
    """The single month in a table; the page labels everything with it."""
    months = table["time"].dt.to_period("M").unique()
    if len(months) != 1:
        raise ValueError(f"Expected one month, found {', '.join(map(str, months))}")
    return months[0]


def rain_block(table: pd.DataFrame) -> dict[str, Any]:
    """Total and daily rainfall (mm) per regency."""
    month = _month(table)
    days = pd.date_range(month.start_time, periods=month.days_in_month)
    daily = table.pivot(index="regency_code", columns="time", values="rain_mean_mm").reindex(columns=days)
    return {
        "month": str(month), "days": int(daily.notna().any().sum()),
        "values": {str(code): {"total": round(float(row.sum()), 1), "daily": _numbers(row, 1)} for code, row in daily.iterrows()},
    }


def cloud_block(table: pd.DataFrame) -> dict[str, Any]:
    """Storm-cloud cover (% of the regency) per regency: average, per day, per hour.

    Days and hours are in WIB. The 18 UTC scene of the last day falls on the
    next month in WIB; it counts in the averages but has no daily bar.
    """
    month = _month(table)
    local = table.assign(local=table["time"] + WIB, storm=100 * table["deep_convective_fraction"])
    local["day"], local["hour"] = local["local"].dt.normalize(), local["local"].dt.hour
    days = pd.date_range(month.start_time, periods=month.days_in_month)
    daily = local.pivot_table(index="regency_code", columns="day", values="storm").reindex(columns=days)
    hourly = local.pivot_table(index="regency_code", columns="hour", values="storm")
    average = local.groupby("regency_code")["storm"].mean()
    coldest = local.loc[local.groupby("regency_code")["b13_min_k"].idxmin()].set_index("regency_code")
    return {
        "month": str(month), "scenes": int(table["time"].nunique()), "hours": [int(hour) for hour in hourly.columns],
        "values": {
            str(code): {
                "average": round(float(average[code]), 1), "daily": _numbers(daily.loc[code], 1), "hourly": _numbers(hourly.loc[code], 1),
                "coldest_c": round(float(coldest.loc[code, "b13_min_k"]) - KELVIN), "coldest_time": f"{coldest.loc[code, 'local']:%Y-%m-%dT%H:%M}",
            } for code in average.index
        },
    }


def build(rain: pd.DataFrame, cloud: pd.DataFrame, shapes: dict[str, Any]) -> dict[str, Any]:
    """Everything the page needs."""
    regencies, provinces = [], []
    for feature in shapes["features"]:
        source = feature["properties"]
        if source["level"] == "province":
            provinces.append({"type": "Feature", "properties": {"name": source["province"]}, "geometry": feature["geometry"]})
        elif source["is_regency"]:  # reservoirs and forest have no statistics
            properties = {"code": int(source["regency_code"]), "name": source["regency"], "province": source["province"]}
            regencies.append({"type": "Feature", "id": properties["code"], "properties": properties, "geometry": feature["geometry"]})
    blocks = {"rain": rain_block(rain), "cloud": cloud_block(cloud)}
    codes = {str(feature["id"]) for feature in regencies}
    for name, block in blocks.items():
        if set(block["values"]) != codes:
            raise ValueError(f"The {name} table and the map do not have the same regencies")
    collection = lambda features: {"type": "FeatureCollection", "features": features}
    return {**blocks, "regencies": collection(regencies), "provinces": collection(provinces)}


def main(
    rain: str = typer.Option(..., help="Name of a CHIRPS table from zonal_stats."),
    cloud: str = typer.Option(..., help="Name of a 6-hourly Himawari table from zonal_stats."),
    config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file."),
) -> None:
    """Write web/data.js."""
    setup_logging()
    try:
        config = load_config(config_path)
        tables = [pd.read_parquet(resolve_path(config, "zonal") / f"{name}.parquet") for name in (rain, cloud)]
        shapes = json.loads((resolve_path(config, "geo") / "java_admin_web.geojson").read_text(encoding="utf-8"))
        text = json.dumps(build(*tables, shapes), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (ConfigError, ValueError, KeyError, OSError) as exc:
        log.error("%s", exc)
        raise typer.Exit(code=1) from exc
    target = REPO_ROOT / "web" / "data.js"
    target.write_text(f"window.JAVA = {text};\n", encoding="utf-8")
    log.info("%s: %.1f MB", target, target.stat().st_size / 1e6)


if __name__ == "__main__":
    typer.run(main)
