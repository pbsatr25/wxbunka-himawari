"""Test the cirrus filter at Java's peak storm hours (09, 12 and 15 UTC).

    python scripts/validate_swd_filter.py
    python scripts/validate_swd_filter.py --date 2026-12-19 --date 2026-12-27

Fetches any scene not yet on disk, then writes to data/processed/qc/:
    swd_validation.csv               one row per scene
    diagnostic_YYYYMMDD_HHMM.png     three-panel figure per scene

The rejection rate is the share of cold pixels the filter removes. There is no
rain measurement in this test, so it does not show that they were all cirrus. As
a warning sign, `rejected_very_cold_pct` is the share removed among pixels below
208 K: thin cirrus is rarely that cold, so a high value suggests lost storm cores.
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd
import typer
import xarray as xr

from src.ingest.himawari_pipeline import output_paths, run
from src.utils.config import DEFAULT_CONFIG, load_config, resolve_path
from src.utils.convection import cold_cloud, deep_convection
from src.utils.logger import setup_logging
from src.viz.qc_plots import diagnostic_figure

log = logging.getLogger("validate_swd_filter")

HOURS = (9, 12, 15)
# Largest storm of December 2026, wettest 2026 day so far, wettest 2015/16 day.
DATES = ["2026-12-19", "2026-12-15", "2016-02-02"]
REQUIRED = ("B08", "B13", "B15", "SWD")
SENSITIVITY_K = (1.5, 2.0, 2.5, 3.0, 4.0)


def percent(part: float, whole: float) -> float:
    return 100 * part / whole if whole else np.nan


def scene_metrics(data: xr.Dataset, land: np.ndarray, config: dict[str, Any]) -> dict[str, Any]:
    """Pixel counts before and after the filter, for the whole AOI and Java land."""
    if absent := [name for name in REQUIRED if name not in data]:
        raise ValueError(f"Scene lacks {', '.join(absent)}")
    cold, core = cold_cloud(data, config).values, deep_convection(data, config).values
    very_cold = data["B13"].values < config["himawari"]["convective_thresholds_k"]["very_deep"]
    return {
        "raw_px": int(cold.sum()),
        "filtered_px": int(core.sum()),
        "rejected_pct": percent(cold.sum() - core.sum(), cold.sum()),
        "rejected_very_cold_pct": percent((very_cold & ~core).sum(), very_cold.sum()),
        "java_raw_px": int((cold & land).sum()),
        "java_filtered_px": int((core & land).sum()),
        "java_rejected_pct": percent((cold & ~core & land).sum(), (cold & land).sum()),
        "java_min_b13_k": float(np.nanmin(np.where(land, data["B13"].values, np.nan))),
    }


def main(
    dates: list[str] = typer.Option(DATES, "--date", help="Test day, UTC (YYYY-MM-DD). Repeat for several."),
    config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file."),
) -> None:
    """Measure how many cold-cloud pixels the SWD filter removes."""
    setup_logging()
    config = load_config(config_path)
    mask_path = resolve_path(config, "geo") / "java_mask_himawari.nc"
    if not mask_path.exists():
        log.error("%s not found; run: python -m src.gis.aoi_setup", mask_path)
        raise typer.Exit(code=1)
    with xr.open_dataset(mask_path) as mask:
        land = mask["java_fraction"].values >= 0.5

    times = [datetime.fromisoformat(day) + timedelta(hours=hour) for day in dates for hour in HOURS]
    run(times, config)

    rows, very_cold_total, pooled = [], 0, {limit: np.zeros(2) for limit in SENSITIVITY_K}
    for when in times:
        path = output_paths(when, config)[0]
        if not path.exists():
            log.warning("%s is not available; skipped", f"{when:%Y-%m-%d %H:%M}")
            continue
        with xr.open_dataset(path) as source:
            data = source.isel(time=0).load()
            satellite = source.attrs["platform"]
        rows.append({"time_utc": f"{when:%Y-%m-%d %H:%M}", "satellite": satellite, **scene_metrics(data, land, config)})
        very_cold = data["B13"].values < config["himawari"]["convective_thresholds_k"]["very_deep"]
        very_cold_total += very_cold.sum()
        for limit in SENSITIVITY_K:
            kept = deep_convection(data, config, limit).values
            pooled[limit] += kept.sum(), (kept & very_cold).sum()
        diagnostic_figure(path, resolve_path(config, "qc") / f"diagnostic_{when:%Y%m%d_%H%M}.png", config)
    if not rows:
        log.error("None of the scenes is available")
        raise typer.Exit(code=1)

    table = pd.DataFrame(rows)
    out = resolve_path(config, "qc") / "swd_validation.csv"
    table.to_csv(out, index=False, float_format="%.2f")
    print("\n" + table.to_string(index=False, float_format=lambda value: f"{value:.1f}"))
    total, kept = table["raw_px"].sum(), table["filtered_px"].sum()
    print(f"\nAll scenes: {total} cold pixels, {kept} kept, {percent(total - kept, total):.1f}% rejected")

    print("\nSensitivity to the SWD limit:")
    print(pd.DataFrame({
        "limit_k": SENSITIVITY_K,
        "rejected_pct": [percent(total - pooled[limit][0], total) for limit in SENSITIVITY_K],
        "rejected_very_cold_pct": [percent(very_cold_total - pooled[limit][1], very_cold_total) for limit in SENSITIVITY_K],
    }).to_string(index=False, float_format=lambda value: f"{value:.1f}"))
    print(f"\nTable: {out}")


if __name__ == "__main__":
    typer.run(main)
