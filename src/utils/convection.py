"""Cold-cloud and deep-convection masks, shared by the QC and analysis code."""

from __future__ import annotations

from typing import Any

import xarray as xr


def cold_cloud(data: xr.Dataset, config: dict[str, Any]) -> xr.DataArray:
    """Pixels colder than the deep-convection threshold (B13 < 220 K)."""
    return data["B13"] < config["himawari"]["convective_thresholds_k"]["deep"]


def deep_convection(data: xr.Dataset, config: dict[str, Any], max_swd: float | None = None) -> xr.DataArray:
    """Cold cloud that is also optically thick (B13 < 220 K and SWD < 2 K)."""
    limit = config["himawari"]["cirrus_min_swd_k"] if max_swd is None else max_swd
    return cold_cloud(data, config) & (data["SWD"] < limit)
