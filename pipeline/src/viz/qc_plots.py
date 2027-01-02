"""Infrared enhancement colours and the three-panel diagnostic figure."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.patheffects as effects
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xarray as xr
from matplotlib.colors import LinearSegmentedColormap, Normalize, TwoSlopeNorm
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from src.utils.config import resolve_path
from src.utils.convection import deep_convection

log = logging.getLogger(__name__)

# Temperature (K) and colour. 245 K appears twice: a sharp step separates the
# grey background from the coloured cold cloud tops.
IR_STOPS = (
    (180, "#4b0082"), (195, "#a000d0"), (205, "#ff00c8"), (210, "#e00000"), (220, "#ff8c00"),
    (230, "#ffe600"), (240, "#00d5e5"), (245, "#0b7d96"), (245, "#808080"), (250, "#808080"), (315, "#1a1a1a"),
)
COLD_TOP_K = 245
CORE = "#ff2d2d"


def ir_enhancement() -> tuple[LinearSegmentedColormap, Normalize]:
    """Meteorological IR colours: warm surfaces dark grey, cold tops coloured."""
    low, high = IR_STOPS[0][0], IR_STOPS[-1][0]
    stops = [((kelvin - low) / (high - low), colour) for kelvin, colour in IR_STOPS]
    return LinearSegmentedColormap.from_list("ir_enhancement", stops, N=1350), Normalize(low, high)


@lru_cache(maxsize=4)
def _borders(geo: Path, extent: tuple[float, float, float, float]) -> tuple[gpd.GeoSeries, xr.DataArray | None]:
    """Java provinces and, for neighbouring islands, the non-Java land mask."""
    package, mask = geo / "java_admin.gpkg", geo / "java_mask_himawari.nc"
    if package.exists() and mask.exists():
        with xr.open_dataset(mask) as data:
            other = (data["land_fraction"] - data["java_fraction"]).load()
        return gpd.read_file(package, layer="provinces").boundary, other
    log.warning("No boundaries in %s (run: python -m src.gis.aoi_setup); drawing coastlines only", geo)
    import cartopy.feature as cfeature

    coast = cfeature.COASTLINE.with_scale("10m").intersecting_geometries(extent)
    return gpd.GeoSeries(list(coast), crs="EPSG:4326"), None


def draw_borders(ax: plt.Axes, config: dict[str, Any], colour: str, halo: str) -> None:
    aoi = config["aoi"]
    lines, other = _borders(resolve_path(config, "geo"), (aoi["lon_min"], aoi["lon_max"], aoi["lat_min"], aoi["lat_max"]))
    outline = [effects.withStroke(linewidth=1.5, foreground=halo)]
    lines.plot(ax=ax, color=colour, linewidth=0.6, path_effects=outline, zorder=5)
    if other is not None and float(other.max()) >= 0.5:
        ax.contour(other["lon"], other["lat"], other, levels=[0.5], colors=colour, linewidths=0.6, zorder=5).set_path_effects(outline)
    ax.set(xlim=(aoi["lon_min"], aoi["lon_max"]), ylim=(aoi["lat_min"], aoi["lat_max"]), xlabel="", ylabel="", aspect="equal")
    ax.xaxis.set_major_formatter(lambda value, _: f"{value:g}°E")
    ax.yaxis.set_major_formatter(lambda value, _: f"{abs(value):g}°S")
    ax.tick_params(length=2, labelsize=7)


def diagnostic_figure(nc_path: Path, png_path: Path, config: dict[str, Any]) -> None:
    """Save the B13, SWD and B08 panels of one scene at 300 DPI."""
    cold_k, swd_k = config["himawari"]["convective_thresholds_k"]["deep"], config["himawari"]["cirrus_min_swd_k"]
    with xr.open_dataset(nc_path) as source:
        data = source.isel(time=0).load()
        platform = source.attrs["platform"]
    b13, swd, b08 = data["B13"], data["SWD"], data["B08"]
    core = deep_convection(data, config)
    lon, lat = data["lon"], data["lat"]
    when = pd.Timestamp(data["time"].item())

    with plt.rc_context({"font.size": 8, "axes.titlesize": 9, "axes.titleweight": "bold", "axes.titlelocation": "left"}):
        fig, (a, b, c) = plt.subplots(3, 1, figsize=(7.2, 9.6), layout="constrained")
        fig.suptitle(f"{platform}, {when:%d %B %Y}, {when:%H:%M} UTC ({when + pd.Timedelta(hours=7):%H:%M} WIB)",
                     fontsize=11, fontweight="bold", x=0.01, ha="left")
        common = {"shading": "nearest", "rasterized": True}
        bars = {"shrink": 0.92, "pad": 0.01, "aspect": 22}

        cmap, norm = ir_enhancement()
        image = a.pcolormesh(lon, lat, b13, cmap=cmap, norm=norm, **common)
        fig.colorbar(image, ax=a, label="Brightness temperature (K)", ticks=[180, 195, 205, 210, 220, 230, 240, 250, 270, 290, 310], **bars).ax.invert_yaxis()
        a.set_title("A. Band 13 (10.4 µm), infrared enhancement")
        draw_borders(a, config, "white", "black")

        # Clear sky and warm cloud also have a large SWD, so only cold tops are coloured.
        cirrus = LinearSegmentedColormap.from_list("swd", ["#08306b", "#2a78d6", "#f2f2f2", "#f5b041", "#9c5700"])
        b.set_facecolor("#c4c4c4")
        image = b.pcolormesh(lon, lat, swd.where(b13 < COLD_TOP_K), cmap=cirrus, norm=TwoSlopeNorm(swd_k, swd_k - 2, swd_k + 6), **common)
        fig.colorbar(image, ax=b, label="B13 − B15 (K)", extend="both", ticks=[0, 1, 2, 4, 6, 8], **bars)
        if float(b13.min()) < cold_k:
            b.contour(lon, lat, b13, levels=[cold_k], colors="black", linewidths=0.7)
        b.set_title(f"B. Split window difference: thick cloud (< {swd_k:g} K) and thin cirrus (≥ {swd_k:g} K)")
        draw_borders(b, config, "#333333", "#ffffff80")
        b.legend(handles=[Patch(color="#2a78d6", label="Thick"), Patch(color="#f5b041", label="Thin cirrus"),
                          Line2D([], [], color="black", lw=0.9, label=f"B13 = {cold_k:g} K"),
                          Patch(color="#c4c4c4", label=f"Warmer than {COLD_TOP_K} K")],
                 loc="lower left", ncols=4, fontsize=6.5, framealpha=1).set_zorder(10)

        image = c.pcolormesh(lon, lat, b08, cmap="gray_r", vmin=190, vmax=260, **common)
        fig.colorbar(image, ax=c, label="Brightness temperature (K)", extend="both", **bars).ax.invert_yaxis()
        if bool(core.any()):
            c.contour(lon, lat, core.astype("float32"), levels=[0.5], colors=CORE, linewidths=0.7, zorder=6)
        c.set_title("C. Band 08 (6.2 µm), upper-level water vapour (white = moist or cloudy)")
        draw_borders(c, config, "#00b3c7", "#00000080")
        c.legend(handles=[Line2D([], [], color=CORE, lw=1.2, label=f"Deep convection: B13 < {cold_k:g} K and SWD < {swd_k:g} K")],
                 loc="lower left", fontsize=6.5, framealpha=1).set_zorder(10)

        png_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(png_path, dpi=300, facecolor="white")
        plt.close(fig)
