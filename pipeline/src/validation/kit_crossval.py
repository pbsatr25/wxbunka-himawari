"""Compare a receiving-kit image with the matching Himawari scene.

    python -m src.validation.kit_crossval capture.tif capture.json

The input contract is in docs/receiving_kit_protocol.md. Writes to
data/processed/validation/:
    <capture_id>_metrics.json     all metrics and the capture metadata
    <capture_id>_comparison.png   kit, Himawari and cloud agreement
    <capture_id>_kit.tif, <capture_id>_himawari.tif   COGs on the same grid
    kit_crossval.csv              one row per capture
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import rioxarray
import typer
import xarray as xr
from rasterio.enums import Resampling
from scipy.ndimage import minimum_filter, uniform_filter

from src.utils.config import DEFAULT_CONFIG, ConfigError, load_config, resolve_path
from src.utils.logger import setup_logging

log = logging.getLogger(__name__)

QUANTITIES = ("brightness_temperature", "image")
METRES_PER_DEGREE = 111_320


class CaptureError(ValueError):
    """The capture does not meet the input contract."""


# -------------------------------------------------------------- Input contract
@dataclass
class CaptureInfo:
    """Metadata of one capture (the JSON file)."""

    capture_id: str
    capture_time_utc: datetime
    satellite: str
    channel: str
    quantity: str                       # brightness_temperature (kelvin) or image (uncalibrated)
    clouds_are_bright: bool = True      # image only
    elevation_deg: float | None = None
    snr_db: float | None = None
    latency_s: float | None = None
    receiver: str = ""
    notes: str = ""

    @classmethod
    def from_json(cls, path: Path) -> CaptureInfo:
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CaptureError(f"Cannot read {path}: {exc}") from exc
        known = cls.__dataclass_fields__
        if unknown := set(raw) - set(known):
            raise CaptureError(f"Unknown metadata: {', '.join(sorted(unknown))}")
        required = ("capture_id", "capture_time_utc", "satellite", "channel", "quantity")
        if missing := [name for name in required if raw.get(name) in (None, "")]:
            raise CaptureError(f"Missing metadata: {', '.join(missing)}")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", str(raw["capture_id"])):
            raise CaptureError("capture_id may use only letters, digits, - and _")
        if raw["quantity"] not in QUANTITIES:
            raise CaptureError(f"quantity must be one of {', '.join(QUANTITIES)}")
        try:
            when = datetime.fromisoformat(raw["capture_time_utc"])
            for name in ("elevation_deg", "snr_db", "latency_s"):
                raw[name] = None if raw.get(name) is None else float(raw[name])
        except (TypeError, ValueError) as exc:
            raise CaptureError(f"Bad metadata value: {exc}") from exc
        if raw["elevation_deg"] is not None and not 0 <= raw["elevation_deg"] <= 90:
            raise CaptureError("elevation_deg must be between 0 and 90")
        if when.tzinfo is not None:
            when = when.astimezone(timezone.utc).replace(tzinfo=None)
        return cls(**{**raw, "capture_time_utc": when})


def read_raster(path: Path, info: CaptureInfo) -> xr.DataArray:
    """First band of a georeferenced GeoTIFF, with missing pixels as NaN."""
    try:
        with rioxarray.open_rasterio(path, masked=True) as source:  # closed here: Windows locks open files
            raster = source.isel(band=0, drop=True).load().astype("float32")
            crs = source.rio.crs
    except (OSError, ValueError) as exc:
        raise CaptureError(f"Cannot read {path}: {exc}") from exc
    if crs is None:
        raise CaptureError(f"{Path(path).name} is not georeferenced (no CRS)")
    raster = raster.rio.write_crs(crs)
    if info.quantity == "brightness_temperature":
        low, high = np.nanpercentile(raster, [1, 99])
        if not (150 < low and high < 350):
            raise CaptureError(f"Values {low:.0f} to {high:.0f} are not kelvin; use quantity 'image' for uncalibrated data")
    return raster


# ------------------------------------------------------------------- Alignment
def align_to_grid(raster: xr.DataArray, config: dict[str, Any]) -> xr.DataArray:
    """Warp a raster onto the standard 0.02-degree Java grid."""
    aoi, grid = config["aoi"], config["grid"]
    step = grid["resolution_deg"]
    lat = np.round(aoi["lat_max"] - step * (np.arange(grid["height"]) + 0.5), 6)
    lon = np.round(aoi["lon_min"] + step * (np.arange(grid["width"]) + 0.5), 6)
    template = xr.DataArray(np.zeros((len(lat), len(lon)), "float32"), {"y": lat, "x": lon}, ("y", "x")).rio.write_crs(grid["crs"])
    pixel = abs(raster.rio.resolution()[0]) / (1 if raster.rio.crs.is_geographic else METRES_PER_DEGREE)
    # Average fine pixels so that small clouds are not skipped; interpolate coarse ones.
    method = Resampling.average if pixel < step else Resampling.bilinear
    warped = raster.rio.write_nodata(np.nan, encoded=False).rio.reproject_match(template, resampling=method, nodata=np.nan)
    return xr.DataArray(warped.values, {"lat": lat, "lon": lon}, ("lat", "lon"), name="kit")


def java_scan_time(nominal: datetime, config: dict[str, Any]) -> datetime:
    """Approximate time at which a scene actually observed Java."""
    return nominal + timedelta(minutes=config["validation"]["java_scan_offset_min"])


def find_scene(when: datetime, config: dict[str, Any]) -> Path:
    """The Himawari file that saw Java closest to `when`, within the allowed difference."""
    limit = timedelta(minutes=config["validation"]["max_time_difference_min"])
    root = resolve_path(config, "himawari_nc")
    candidates = {}
    for day in {(when + shift).date() for shift in (-2 * limit, timedelta(0), limit)}:
        for path in (root / f"{day:%Y/%m}").glob(f"himawari_java_{day:%Y%m%d}_*.nc"):
            candidates[path] = abs(java_scan_time(datetime.strptime(path.stem[-13:], "%Y%m%d_%H%M"), config) - when)
    if candidates and min(candidates.values()) <= limit:
        return min(candidates, key=candidates.__getitem__)
    wanted = when - timedelta(minutes=config["validation"]["java_scan_offset_min"])
    slot = wanted.replace(minute=wanted.minute // 10 * 10, second=0, microsecond=0)
    raise FileNotFoundError(
        f"No Himawari scene within {limit.seconds // 60} minutes of {when:%Y-%m-%d %H:%M} UTC. Fetch it with: "
        f"python -m src.ingest.himawari_pipeline --mode event --start {slot:%Y-%m-%dT%H:%M} --end {slot + timedelta(minutes=10):%Y-%m-%dT%H:%M}"
    )


# --------------------------------------------------------------------- Metrics
def structural_similarity(a: np.ndarray, b: np.ndarray, valid: np.ndarray, window: int) -> float:
    """Mean SSIM of two standardised fields, over windows without missing pixels."""
    def standardise(field: np.ndarray) -> np.ndarray:
        spread = field[valid].std()
        return np.where(valid, (field - field[valid].mean()) / spread, 0.0) if spread > 0 else np.zeros_like(field)

    a, b = standardise(a.astype("float64")), standardise(b.astype("float64"))
    full = minimum_filter(valid.astype("uint8"), window, mode="constant") == 1
    if not full.any():
        return math.nan
    span = max(np.ptp(a[valid]), np.ptp(b[valid]), 1e-9)
    c1, c2 = (0.01 * span) ** 2, (0.03 * span) ** 2
    mean_a, mean_b = uniform_filter(a, window), uniform_filter(b, window)
    var_a, var_b = uniform_filter(a * a, window) - mean_a**2, uniform_filter(b * b, window) - mean_b**2
    cov = uniform_filter(a * b, window) - mean_a * mean_b
    score = (2 * mean_a * mean_b + c1) * (2 * cov + c2) / ((mean_a**2 + mean_b**2 + c1) * (var_a + var_b + c2))
    return float(score[full].mean())


def cloud_masks(kit: np.ndarray, b13: np.ndarray, valid: np.ndarray, info: CaptureInfo, threshold: float) -> tuple[np.ndarray, np.ndarray, str]:
    """Cloud masks of both images and the rule used for the kit."""
    reference = valid & (b13 < threshold)
    if info.quantity == "brightness_temperature":
        return valid & (kit < threshold), reference, "same temperature threshold"
    # Uncalibrated: take the brightest pixels, as many as Himawari has cloud.
    # This tests where the clouds are, not how many there are.
    score = kit if info.clouds_are_bright else -kit
    count = int(reference.sum())
    mask = np.zeros_like(reference)
    if count:
        mask = valid & (score >= np.partition(score[valid], -count)[-count])
    return mask, reference, "same cloud fraction as Himawari"


def compare(kit: np.ndarray, b13: np.ndarray, info: CaptureInfo, config: dict[str, Any]) -> tuple[dict[str, Any], np.ndarray, np.ndarray]:
    """Cross-validation metrics and the two cloud masks."""
    settings = config["validation"]
    valid = np.isfinite(kit) & np.isfinite(b13)
    overlap = float(valid.mean())
    if overlap < settings["min_overlap_fraction"]:
        raise CaptureError(f"The capture covers only {overlap:.1%} of the Java grid")
    mine, reference, rule = cloud_masks(kit, b13, valid, info, settings["cloud_threshold_k"])
    both, either = int((mine & reference).sum()), int((mine | reference).sum())
    total = int(mine.sum() + reference.sum())

    calibrated = info.quantity == "brightness_temperature"
    # Make both fields rise together, so a good match has a positive correlation.
    oriented = kit if calibrated or not info.clouds_are_bright else -kit
    constant = kit[valid].std() == 0 or b13[valid].std() == 0
    metrics: dict[str, Any] = {
        "overlap_fraction": overlap, "cloud_rule": rule,
        "kit_cloud_fraction": float(mine.sum() / valid.sum()), "himawari_cloud_fraction": float(reference.sum() / valid.sum()),
        "iou": both / either if either else math.nan, "f1": 2 * both / total if total else math.nan,
        "pearson_r": math.nan if constant else float(np.corrcoef(oriented[valid], b13[valid])[0, 1]),
        "ssim": structural_similarity(oriented, b13, valid, settings["structure_window_px"]),
        "bias_k": float((kit - b13)[valid].mean()) if calibrated else math.nan,
        "rmse_k": float(np.sqrt(((kit - b13)[valid] ** 2).mean())) if calibrated else math.nan,
    }
    return metrics, mine, reference


# --------------------------------------------------------------------- Outputs
def write_cog(data: xr.DataArray, path: Path, config: dict[str, Any]) -> None:
    raster = data.astype("float32").drop_vars("time", errors="ignore").rename(lat="y", lon="x").rio.write_crs(config["grid"]["crs"])
    raster.rio.write_nodata(np.nan).rio.to_raster(path, driver="COG", compress=config["output"]["cog"]["compress"])


def plot_comparison(
    kit: xr.DataArray, scene: xr.Dataset, masks: tuple[np.ndarray, np.ndarray], info: CaptureInfo,
    metrics: dict[str, Any], path: Path, config: dict[str, Any],
) -> None:
    """Kit, Himawari and cloud agreement on the same map."""
    from matplotlib.colors import ListedColormap
    from matplotlib.patches import Patch

    from src.viz.qc_plots import draw_borders, ir_enhancement, plt

    colours = {"Cloud in both": "#2a78d6", "Kit only": "#eb6834", "Himawari only": "#1baf7a", "No cloud": "#e4e4e4"}
    lon, lat = kit["lon"], kit["lat"]
    options = {"shading": "nearest", "rasterized": True}
    cmap, norm = ir_enhancement()
    with plt.rc_context({"font.size": 8, "axes.titlesize": 9, "axes.titleweight": "bold", "axes.titlelocation": "left"}):
        fig, (a, b, c) = plt.subplots(3, 1, figsize=(7.2, 9.6), layout="constrained")
        if info.quantity == "brightness_temperature":
            image, label = a.pcolormesh(lon, lat, kit, cmap=cmap, norm=norm, **options), "Brightness temperature (K)"
        else:
            image, label = a.pcolormesh(lon, lat, kit, cmap="gray" if info.clouds_are_bright else "gray_r", **options), "Image value"
        bar = fig.colorbar(image, ax=a, label=label, shrink=0.92, pad=0.01, aspect=22)
        if info.quantity == "brightness_temperature":
            bar.ax.invert_yaxis()  # cold at the top, as in the QC figures
        a.set_title(f"A. Receiving kit: {info.satellite} {info.channel}, {info.capture_time_utc:%d %b %Y %H:%M} UTC")
        image = b.pcolormesh(lon, lat, scene["B13"], cmap=cmap, norm=norm, **options)
        fig.colorbar(image, ax=b, label="Brightness temperature (K)", shrink=0.92, pad=0.01, aspect=22).ax.invert_yaxis()
        b.set_title(f"B. Himawari band 13, {pd.Timestamp(scene['time'].item()):%d %b %Y %H:%M} UTC")

        mine, reference = masks
        classes = np.select([mine & reference, mine, reference], [0, 1, 2], 3).astype("float32")
        classes[~np.isfinite(kit.values)] = np.nan
        c.pcolormesh(lon, lat, classes, cmap=ListedColormap(list(colours.values())), vmin=-0.5, vmax=3.5, **options)
        c.set_title(f"C. Cloud agreement: IoU {metrics['iou']:.2f}, F1 {metrics['f1']:.2f}, r {metrics['pearson_r']:.2f}")
        c.legend(handles=[Patch(color=colour, label=name) for name, colour in colours.items()], loc="lower left", ncols=4, fontsize=6.5, framealpha=1).set_zorder(10)
        for ax, colour, halo in ((a, "white", "black"), (b, "white", "black"), (c, "#333333", "#ffffff80")):
            draw_borders(ax, config, colour, halo)
        fig.savefig(path, dpi=300, facecolor="white")
        plt.close(fig)


def cross_validate(tif: Path, metadata: Path, config: dict[str, Any], himawari_path: Path | None = None) -> dict[str, Any]:
    """Run the whole comparison for one capture and return its metrics."""
    info = CaptureInfo.from_json(metadata)
    kit = align_to_grid(read_raster(tif, info), config)
    himawari_path = himawari_path or find_scene(info.capture_time_utc, config)
    with xr.open_dataset(himawari_path) as source:
        scene = source.isel(time=0).load()
    metrics, *masks = compare(kit.values, scene["B13"].values, info, config)

    when = pd.Timestamp(scene["time"].item())
    record = {
        **asdict(info), "capture_time_utc": f"{info.capture_time_utc:%Y-%m-%dT%H:%M:%S}", "himawari_time_utc": f"{when:%Y-%m-%dT%H:%M:%S}",
        "time_difference_min": (info.capture_time_utc - java_scan_time(when.to_pydatetime(), config)).total_seconds() / 60,
        "himawari_file": himawari_path.name, **metrics,
    }
    out = resolve_path(config, "validation")
    out.mkdir(parents=True, exist_ok=True)
    stem = out / info.capture_id
    clean = {key: None if isinstance(value, float) and math.isnan(value) else value for key, value in record.items()}
    Path(f"{stem}_metrics.json").write_text(json.dumps(clean, indent=2), encoding="utf-8")
    write_cog(kit, Path(f"{stem}_kit.tif"), config)
    write_cog(scene["B13"], Path(f"{stem}_himawari.tif"), config)
    plot_comparison(kit, scene, (masks[0], masks[1]), info, metrics, Path(f"{stem}_comparison.png"), config)

    table_path, row = out / "kit_crossval.csv", pd.DataFrame([clean])
    if table_path.exists():
        old = pd.read_csv(table_path, dtype={"capture_id": str})
        row = pd.concat([old[old["capture_id"] != info.capture_id].astype(object), row.astype(object)], ignore_index=True)
    row.to_csv(table_path, index=False)
    return record


def main(
    tif: Path = typer.Argument(..., help="Georeferenced GeoTIFF from the receiving kit."),
    metadata: Path = typer.Argument(..., help="Capture metadata (JSON)."),
    himawari: Path | None = typer.Option(None, help="Himawari NetCDF to compare with. Default: the nearest scene on disk."),
    config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file."),
) -> None:
    """Cross-validate one receiving-kit capture against Himawari."""
    setup_logging()
    try:
        record = cross_validate(tif, metadata, load_config(config_path), himawari)
    except (ConfigError, CaptureError, OSError) as exc:
        log.error("%s", exc)
        raise typer.Exit(code=1) from exc
    for name in ("himawari_time_utc", "time_difference_min", "overlap_fraction", "cloud_rule", "iou", "f1", "pearson_r", "ssim", "bias_k", "rmse_k"):
        value = record[name]
        print(f"{name:22s} {value:.3f}" if isinstance(value, float) else f"{name:22s} {value}")


if __name__ == "__main__":
    typer.run(main)
