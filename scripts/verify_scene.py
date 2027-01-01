"""Quality control: run one Himawari-8 and one Himawari-9 scene end to end.

    python scripts/verify_scene.py

For each scene it checks that band 13 is physically plausible and nearly free of
gaps, then saves a quick-look map with coastlines to data/processed/qc/. The exit
code is 0 only if both scenes pass. The first run also downloads the Natural
Earth coastline (through cartopy).
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cartopy.crs as ccrs
import cartopy.feature as cfeature
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import s3fs
import typer
import xarray as xr

from src.ingest.himawari_pipeline import output_paths, process_scene, update_catalog
from src.utils.config import DEFAULT_CONFIG, load_config, resolve_path
from src.utils.logger import setup_logging

log = logging.getLogger("verify_scene")


def quicklook(nc_path: Path, png_path: Path, config: dict[str, Any]) -> None:
    """Map of band 13 with coastlines, cold cloud tops dark."""
    aoi, limits = config["aoi"], config["himawari"]["convective_thresholds_k"]
    with xr.open_dataset(nc_path) as data:
        band = data["B13"].isel(time=0).load()
        platform = data.attrs["platform"]
    projection = ccrs.PlateCarree()
    fig, ax = plt.subplots(figsize=(9, 4.6), subplot_kw={"projection": projection}, layout="constrained")
    image = ax.pcolormesh(band["lon"], band["lat"], band, cmap="Blues_r", vmin=190, vmax=310, transform=projection, rasterized=True)
    if float(band.min()) < limits["deep"]:
        ax.contour(band["lon"], band["lat"], band, levels=[limits["deep"]], colors="#f47230", linewidths=0.8, transform=projection)
    ax.add_feature(cfeature.COASTLINE.with_scale("10m"), edgecolor="#191919", linewidth=0.9)
    ax.set_extent([aoi["lon_min"], aoi["lon_max"], aoi["lat_min"], aoi["lat_max"]], crs=projection)
    lines = ax.gridlines(draw_labels=True, linewidth=0.3, color="#9c9c9c")
    lines.top_labels = lines.right_labels = False
    fig.colorbar(image, ax=ax, shrink=0.8, label="Brightness temperature (K)")
    when = band["time"].dt.strftime("%Y-%m-%d %H:%M UTC").item()
    ax.set_title(f"{platform} band 13, {when}\nOrange outline: colder than {limits['deep']:.0f} K", loc="left", fontsize=10)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(png_path, dpi=150, facecolor="white")
    plt.close(fig)


def main(
    himawari9: str = typer.Option("2026-12-31T06:00", help="Himawari-9 test time, UTC."),
    himawari8: str = typer.Option("2016-01-15T06:00", help="Himawari-8 test time, UTC."),
    config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file."),
) -> None:
    """Verify the pipeline on one scene from each satellite."""
    setup_logging()
    config = load_config(config_path)
    fs = s3fs.S3FileSystem(anon=True)
    passed = True
    for expected, text in (("Himawari-9", himawari9), ("Himawari-8", himawari8)):
        when = datetime.fromisoformat(text)
        result = process_scene(when, fs, config, make_cog=True)
        update_catalog(resolve_path(config, "catalog"), result)
        ok = result.status == "ok" and result.satellite == expected
        passed &= ok
        print(f"\n{'PASS' if ok else 'FAIL'}  {result.satellite or expected}  {when:%Y-%m-%d %H:%M} UTC  ({result.source_layout}, {result.download_mb} MB)")
        print(f"      B13 {result.min_bt_b13_k:.1f} to {result.max_bt_b13_k:.1f} K, {result.nan_fraction:.2%} missing")
        if result.satellite != expected:
            print(f"      Expected {expected}; choose a time when it was in service.")
        if result.message:
            print(f"      {result.message}")
        if result.output_path:
            png_path = resolve_path(config, "qc") / f"quicklook_{when:%Y%m%d_%H%M}.png"
            quicklook(output_paths(when, config)[0], png_path, config)
            print(f"      Map: {png_path}")
    raise typer.Exit(code=0 if passed else 1)


if __name__ == "__main__":
    typer.run(main)
