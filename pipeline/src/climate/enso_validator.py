"""Module 1: classify each wet season by its observed ENSO and IOD state.

    python -m src.climate.enso_validator

Writes to data/processed/climate/:
    climate_indices.csv   monthly ONI, RONI and DMI since 1950
    wet_seasons.csv       one classified row per wet season
    enso_summary.md       observed state of every season and the chosen comparison
    enso_iod_timeline.png 300-DPI figure

Method
    ENSO  Largest-magnitude ONI over OND, NDJ, DJF and JFM, rounded to one
          decimal. It counts as an event only if the threshold is met in at least
          five consecutive 3-month seasons (NOAA's rule).
    IOD   Mean DMI over September-November, the season in which the IOD peaks.
    Neutral baseline  The complete ONI-neutral season with the smallest |ONI| + |DMI|.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import typer

from src.utils.config import DEFAULT_CONFIG, ConfigError, load_config, resolve_path
from src.utils.logger import setup_logging
from src.utils.retry import DownloadError, fetch_text

log = logging.getLogger(__name__)

# Each 3-month season is indexed by its centre month: DJF 2026 -> January 2026.
SEASONS = ("DJF", "JFM", "FMA", "MAM", "AMJ", "MJJ", "JJA", "JAS", "ASO", "SON", "OND", "NDJ")
FIRST_MONTH = pd.Timestamp("1950-01-01")
MISSING_BELOW = -90.0  # these files mark gaps with -99.9 or -9999
BORDERLINE_MARGIN = 0.05


class IndexFormatError(ValueError):
    """A downloaded index file does not have the expected layout."""


# --------------------------------------------------------------------- Parsing
def _to_series(records: dict[pd.Timestamp, float], name: str) -> pd.Series:
    if not records:
        raise IndexFormatError(f"{name}: no data rows found; the file layout may have changed")
    series = pd.Series(records, name=name, dtype="float64").sort_index()
    return series.where(series > MISSING_BELOW).dropna()


def parse_seasonal_index(text: str, name: str) -> pd.Series:
    """Parse the CPC ONI or RONI file (`SEAS YR [TOTAL] ANOM`)."""
    lines = [line.split() for line in text.splitlines() if line.strip()]
    if not lines or lines[0][:2] != ["SEAS", "YR"] or lines[0][-1] != "ANOM":
        raise IndexFormatError(f"{name}: expected a 'SEAS YR ... ANOM' header")
    width = len(lines[0])
    records = {}
    for number, fields in enumerate(lines[1:], start=2):
        try:
            if len(fields) != width:
                raise ValueError(f"expected {width} columns")
            month = SEASONS.index(fields[0]) + 1
            records[pd.Timestamp(int(fields[1]), month, 1)] = float(fields[-1])
        except ValueError as exc:
            raise IndexFormatError(f"{name}: bad row {number}: {' '.join(fields)!r} ({exc})") from exc
    return _to_series(records, name)


def parse_dmi_cpc(text: str, name: str = "dmi_cpc") -> pd.Series:
    """Parse the CPC DMI file (`Year Month WTIO SETIO DMI` after a preamble)."""
    lines = [line.split() for line in text.splitlines()]
    try:
        start = lines.index(["Year", "Month", "WTIO", "SETIO", "DMI"]) + 1
    except ValueError as exc:
        raise IndexFormatError(f"{name}: column header 'Year Month WTIO SETIO DMI' not found") from exc
    records = {}
    for number, fields in enumerate(lines[start:], start=start + 1):
        if not fields:
            continue
        try:
            year, month, _, _, dmi = fields
            records[pd.Timestamp(int(year), int(month), 1)] = float(dmi)
        except ValueError as exc:
            raise IndexFormatError(f"{name}: bad row {number}: {' '.join(fields)!r} ({exc})") from exc
    return _to_series(records, name)


def parse_dmi_hadisst(text: str, name: str = "dmi_hadisst") -> pd.Series:
    """Parse the PSL DMI file: a `first last` year line, then year + 12 months."""
    lines = [line.split() for line in text.splitlines() if line.strip()]
    try:
        first, last = (int(value) for value in lines[0])
    except (IndexError, ValueError) as exc:
        raise IndexFormatError(f"{name}: expected a 'first-year last-year' line") from exc
    rows = lines[1 : last - first + 2]
    records = {}
    for expected_year, fields in zip(range(first, last + 1), rows):
        try:
            if int(fields[0]) != expected_year or len(fields) != 13:
                raise ValueError(f"expected {expected_year} and 12 values")
            for month, value in enumerate(fields[1:], start=1):
                records[pd.Timestamp(expected_year, month, 1)] = float(value)
        except ValueError as exc:
            raise IndexFormatError(f"{name}: bad row {' '.join(fields)!r} ({exc})") from exc
    if len(rows) != last - first + 1:
        raise IndexFormatError(f"{name}: file ends before {last}")
    return _to_series(records, name)


def merge_indices(series: list[pd.Series]) -> pd.DataFrame:
    """Join the indices on a gap-free monthly axis starting in 1950."""
    table = pd.concat(series, axis=1, sort=True)
    months = pd.date_range(FIRST_MONTH, table.index.max(), freq="MS", name="month")
    return table.reindex(months)


# -------------------------------------------------------------- Classification
def round_half_up(values: pd.Series) -> pd.Series:
    """Round to one decimal with halves away from zero (1.45 -> 1.5)."""
    tenths = np.floor((values.abs() * 10).round(6) + 0.5) / 10
    return tenths * np.sign(values)


def event_mask(index: pd.Series, thresholds: dict[str, float], min_consecutive: int) -> pd.Series:
    """True where the index is part of a long enough El Nino or La Nina run."""
    rounded = round_half_up(index)
    sign = pd.Series(0, index=index.index)
    sign[rounded >= thresholds["el_nino_weak"]] = 1
    sign[rounded <= thresholds["la_nina"]] = -1
    run_id = (sign != sign.shift()).cumsum()
    run_length = sign.groupby(run_id).transform("size")
    return (sign != 0) & (run_length >= min_consecutive)


def enso_class(value: float, thresholds: dict[str, float]) -> str:
    """Name the class of one rounded ONI value."""
    if value >= thresholds["el_nino_strong"]:
        return "Strong El Nino"
    if value >= thresholds["el_nino_moderate"]:
        return "Moderate El Nino"
    if value >= thresholds["el_nino_weak"]:
        return "Weak El Nino"
    if value <= thresholds["la_nina"]:
        return "La Nina"
    return "Neutral"


def iod_class(value: float, thresholds: dict[str, float]) -> str:
    if value >= thresholds["positive"]:
        return "Positive"
    if value <= thresholds["negative"]:
        return "Negative"
    return "Neutral"


def _season_enso(index: pd.Series, start_year: int, climate: dict[str, Any]) -> dict[str, Any]:
    """ENSO state of one wet season from a seasonal index (ONI or RONI)."""
    window = pd.date_range(f"{start_year}-11-01", periods=4, freq="MS")  # OND, NDJ, DJF, JFM
    available = index.reindex(window).dropna()
    complete = len(available) == len(window)
    basis = "OND-JFM"
    if available.empty:
        # Season still ahead of the data: use the latest value since JAS.
        available = index.loc[f"{start_year}-08-01" : f"{start_year}-10-01"].dropna().tail(1)
    if available.empty:
        return {"peak": np.nan, "class": "No data", "basis": "", "complete": False, "short_run": False}
    if not complete:
        basis = "to " + SEASONS[available.index[-1].month - 1]

    thresholds = climate["enso_thresholds"]
    in_event = event_mask(index, thresholds, climate["enso_min_consecutive"]).reindex(available.index)
    considered = available[in_event]
    peak = available[available.abs().idxmax()]
    if considered.empty:
        label = "Neutral"
    else:
        label = enso_class(round_half_up(considered)[considered.abs().idxmax()], thresholds)
    short_run = considered.empty and enso_class(round_half_up(available)[available.abs().idxmax()], thresholds) != "Neutral"
    return {"peak": peak, "class": label, "basis": basis, "complete": complete, "short_run": short_run}


def classify_seasons(table: pd.DataFrame, climate: dict[str, Any]) -> pd.DataFrame:
    """One row per wet season, indexed by start year (2026 = Oct 2026 - Mar 2027)."""
    iod_thresholds = climate["iod_thresholds"]
    rows = []
    for year in range(climate["first_season"], climate["last_season"] + 1):
        oni = _season_enso(table["oni"], year, climate)
        roni = _season_enso(table["roni"], year, climate)
        son = table["dmi_cpc"].reindex(pd.date_range(f"{year}-09-01", periods=3, freq="MS")).dropna()
        dmi = son.mean() if len(son) else np.nan

        notes = []
        if not oni["complete"]:
            notes.append("ENSO provisional")
        if oni["short_run"]:
            notes.append(f"ONI threshold met for < {climate['enso_min_consecutive']} seasons")
        if 0 < len(son) < 3:
            notes.append("IOD provisional")
        if len(son) and min(abs(dmi - limit) for limit in iod_thresholds.values()) < BORDERLINE_MARGIN:
            notes.append("IOD borderline")
        rows.append(
            {
                "start_year": year,
                "season": f"{year}/{(year + 1) % 100:02d}",
                "oni_basis": oni["basis"],
                "oni_peak": oni["peak"],
                "enso": oni["class"],
                "roni_peak": roni["peak"],
                "enso_by_roni": roni["class"],
                "dmi_son": round(dmi, 2),
                "iod": iod_class(dmi, iod_thresholds) if len(son) else "No data",
                "provisional": not oni["complete"] or len(son) < 3,
                "notes": "; ".join(notes),
            }
        )
    return pd.DataFrame(rows).set_index("start_year")


def choose_neutral(seasons: pd.DataFrame) -> int | None:
    """Cleanest neutral season: ONI-neutral, complete, smallest |ONI| + |DMI|."""
    neutral = seasons[(seasons["enso"] == "Neutral") & ~seasons["provisional"]]
    if neutral.empty:
        return None
    return int((neutral["oni_peak"].abs() + neutral["dmi_son"].abs()).idxmin())


def assign_roles(seasons: pd.DataFrame, comparison: dict[str, Any]) -> pd.DataFrame:
    """Mark the study, strong El Nino and neutral seasons, checking the config."""
    seasons = seasons.assign(role="")
    for year in comparison["strong_el_nino"]:
        if seasons.loc[year, "enso"] != "Strong El Nino":
            log.warning("%s is configured as a strong El Nino but is %s", seasons.loc[year, "season"], seasons.loc[year, "enso"])
        seasons.loc[year, "role"] = "El Nino reference"
    neutral = choose_neutral(seasons)
    if neutral is None:
        log.warning("No complete ONI-neutral season found; no neutral baseline assigned")
    else:
        seasons.loc[neutral, "role"] = "Neutral baseline"
    seasons.loc[comparison["study"], "role"] = "Study"
    return seasons


# --------------------------------------------------------------------- Outputs
def describe_study(seasons: pd.DataFrame, study: int) -> str:
    row = seasons.loc[study]
    if row["enso"] == "No data":
        return f"{row['season']}: no ONI data yet."
    status = "provisional" if row["provisional"] else "final"
    return (
        f"{row['season']} ({status}): {row['enso']}, ONI {row['oni_peak']:+.2f} ({row['oni_basis']}); "
        f"RONI {row['roni_peak']:+.2f} = {row['enso_by_roni']}; IOD {row['iod']}, DMI {row['dmi_son']:+.2f}."
    )


def write_summary(table: pd.DataFrame, seasons: pd.DataFrame, climate: dict[str, Any], path: Path) -> None:
    """Plain-language verdict with the evidence behind it."""
    study = seasons.loc[climate["comparison_seasons"]["study"]]
    latest = {name: table[name].dropna().index[-1] for name in ("oni", "dmi_cpc", "dmi_hadisst")}
    oni_season = f"{SEASONS[latest['oni'].month - 1]} {latest['oni'].year}"
    lines = [
        "# ENSO and IOD summary", "",
        f"Created by `enso_validator.py` on {pd.Timestamp.now(tz='UTC'):%Y-%m-%d %H:%M} UTC.", "",
        f"## Observed state of {study['season']}", "", describe_study(seasons, study.name), "",
        f"- Latest ONI: {table['oni'].dropna().iloc[-1]:+.2f} °C ({oni_season}).",
        f"- Latest DMI: {table['dmi_cpc'].dropna().iloc[-1]:+.2f} °C ({latest['dmi_cpc']:%B %Y}).",
    ]
    if study["provisional"]:
        lines.append("- This season is not complete. Run the validator again each month until the JFM value is published.")
    lines += ["", "## Comparison seasons", "", "| Role | Season | ENSO (ONI) | ONI | IOD | DMI |", "| :--- | :--- | :--- | ---: | :--- | ---: |"]
    chosen = seasons[seasons["role"] != ""]
    for role in ("Study", "El Nino reference", "Neutral baseline"):
        for _, row in chosen[chosen["role"] == role].iterrows():
            lines.append(f"| {role} | {row['season']} | {row['enso']} | {row['oni_peak']:+.2f} | {row['iod']} | {row['dmi_son']:+.2f} |")
    neutral = chosen[chosen["role"] == "Neutral baseline"]
    if neutral.empty:
        lines += ["", "**No complete ONI-neutral season was found.**"]
    elif neutral["enso_by_roni"].iloc[0] != "Neutral":
        row = neutral.iloc[0]
        lines += ["", f"**Caution:** {row['season']} is neutral by ONI but {row['enso_by_roni']} by NOAA's relative ONI "
                      f"(RONI {row['roni_peak']:+.2f}). Report it as the least active season available, not as a pure normal year."]
    lines += ["", "## Every wet season", "",
              "| Season | ONI | ENSO (ONI) | RONI | ENSO (RONI) | DMI | IOD | \\|ONI\\| + \\|DMI\\| | Notes |",
              "| :--- | ---: | :--- | ---: | :--- | ---: | :--- | ---: | :--- |"]
    for _, row in seasons.iterrows():
        score = abs(row["oni_peak"]) + abs(row["dmi_son"])
        lines.append(f"| {row['season']} | {row['oni_peak']:+.2f} | {row['enso']} | {row['roni_peak']:+.2f} | {row['enso_by_roni']} "
                     f"| {row['dmi_son']:+.2f} | {row['iod']} | {score:.2f} | {row['notes']} |")
    lines += [
        "", "## Method", "",
        f"- **ENSO:** largest-magnitude ONI over OND, NDJ, DJF and JFM, rounded to one decimal. An event needs at least "
        f"{climate['enso_min_consecutive']} consecutive 3-month seasons at or beyond ±0.5 °C.",
        "- **IOD:** mean DMI over September–November; ±0.4 °C marks an event.",
        "- **Neutral baseline:** the complete ONI-neutral season with the smallest |ONI| + |DMI|.",
        f"- **DMI source:** NOAA CPC (ERSSTv6). The PSL HadISST series ends in {latest['dmi_hadisst']:%B %Y}, "
        f"{'before the September–November peak, so it serves only as a cross-check' if latest['dmi_hadisst'] < pd.Timestamp(study.name, 11, 1) else 'and serves as a cross-check'} "
        f"(r = {table.loc[str(climate['first_season']):, ['dmi_cpc', 'dmi_hadisst']].corr().iloc[0, 1]:.2f}).",
        "", "## Sources", "", f"- ONI: {climate['oni_url']}", f"- RONI: {climate['roni_url']}",
        f"- DMI (CPC): {climate['dmi_cpc_url']}", f"- DMI (HadISST): {climate['dmi_hadisst_url']}", "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def plot_indices(table: pd.DataFrame, seasons: pd.DataFrame, climate: dict[str, Any], path: Path) -> None:
    """ONI and DMI panels with shaded thresholds; bars mark the chosen seasons."""
    ink, muted = "#191919", "#666666"
    start, end = pd.Timestamp(climate["first_season"], 1, 1), pd.Timestamp(climate["last_season"] + 1, 4, 1)
    enso, iod = climate["enso_thresholds"], climate["iod_thresholds"]
    weak, strong = enso["el_nino_weak"], enso["el_nino_strong"]
    warm, hot, cool, cold = "#fbe0d6", "#f3b49f", "#dbe8f8", "#aecbee"
    panels = [
        ("oni", "Oceanic Niño Index (3-month mean)", (-2.1, 3.2),
         [(strong, 9, hot, "Strong El Niño", strong), (weak, strong, warm, "El Niño", weak),
          (-strong, enso["la_nina"], cool, "La Niña", enso["la_nina"]), (-9, -strong, cold, "Strong La Niña", -strong)]),
        ("dmi_cpc", "Dipole Mode Index (monthly)", None,
         [(iod["positive"], 9, warm, "Positive IOD", iod["positive"]), (-9, iod["negative"], cool, "Negative IOD", iod["negative"])]),
    ]
    style = {"font.family": "DejaVu Sans", "font.size": 8, "text.color": ink, "axes.labelcolor": muted,
             "xtick.color": muted, "ytick.color": muted}
    with plt.rc_context(style):
        fig, axes = plt.subplots(2, 1, figsize=(7.2, 5.4), sharex=True, layout="constrained")
        for ax, (column, title, limits, bands) in zip(axes, panels):
            data = table.loc[start:end, column].dropna()
            low, high = limits or (min(data.min(), iod["negative"]) - 0.35, max(data.max(), iod["positive"]) + 0.35)
            ax.set_ylim(min(low, data.min() - 0.3), max(high, data.max() + 0.3))
            for bottom, top, colour, name, limit in bands:
                ax.axhspan(bottom, top, color=colour, linewidth=0, zorder=0)
                ax.axhline(limit, color=muted, linewidth=0.7, dashes=(6, 4), zorder=1)
                ax.annotate(f"{name} {limit:+.1f}".replace("-", "\u2212"), (1, limit), xycoords=("axes fraction", "data"),
                            xytext=(4, 0), textcoords="offset points", va="center", fontsize=7, color=muted)
            ax.axhline(0, color="#9a9a9a", linewidth=0.8, zorder=1)
            for year, row in seasons[seasons["role"] != ""].iterrows():
                left, right = pd.Timestamp(year, 10, 1), pd.Timestamp(year + 1, 4, 1)
                for edge in (left, right):
                    ax.axvline(edge, color="#9a9a9a", linewidth=0.6, linestyle=":", zorder=1)
                ax.plot([left, right], [1, 1], transform=ax.get_xaxis_transform(), color=ink, linewidth=3, solid_capstyle="butt", clip_on=False, zorder=5)
                if ax is axes[0]:
                    role = {"El Nino reference": "El Niño", "Neutral baseline": "Neutral"}.get(row["role"], row["role"])
                    ax.annotate(f"{row['season']}\n{role}", (left + (right - left) / 2, 1), xycoords=("data", "axes fraction"),
                                xytext=(0, 4), textcoords="offset points", ha="center", va="bottom", fontsize=7)
            ax.plot(data.index, data, color=ink, linewidth=1.5, solid_joinstyle="round", zorder=3)
            ax.plot(data.index[-1], data.iloc[-1], "o", color=ink, markersize=6, markeredgecolor="white", markeredgewidth=1.2, zorder=4)
            when = f"{SEASONS[data.index[-1].month - 1]} {data.index[-1].year}" if column == "oni" else f"{data.index[-1]:%b %Y}"
            ax.annotate(f"{data.iloc[-1]:+.2f}\n{when}", (data.index[-1], data.iloc[-1]), xytext=(-7, 0),
                        textcoords="offset points", ha="right", va="center", fontsize=7)
            ax.set_title(title, loc="left", fontsize=9, fontweight="bold", pad=28 if ax is axes[0] else 8)
            ax.set_ylabel("Anomaly (°C)")
            ax.spines[:].set_visible(False)
            ax.tick_params(length=0)
        fig.align_ylabels(axes)
        axes[1].set_xlim(start, end)
        axes[1].xaxis.set_major_locator(mdates.YearLocator())
        axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
        fig.supxlabel("Data: NOAA CPC (ONI, ERSSTv6 DMI). Black bars mark the October–March seasons compared.", fontsize=7, color=muted, x=0.01, ha="left")
        fig.savefig(path, dpi=300, facecolor="white")
        plt.close(fig)


def run(config: dict[str, Any]) -> pd.DataFrame:
    """Download, classify, write the outputs and return the season table."""
    climate, retry = config["climate"], config["retry"]
    series = [
        parse_seasonal_index(fetch_text(climate["oni_url"], retry), "oni"),
        parse_seasonal_index(fetch_text(climate["roni_url"], retry), "roni"),
        parse_dmi_cpc(fetch_text(climate["dmi_cpc_url"], retry)),
        parse_dmi_hadisst(fetch_text(climate["dmi_hadisst_url"], retry)),
    ]
    for item in series:
        log.info("%s: %d months, latest %s", item.name, len(item), f"{item.index[-1]:%Y-%m}")
    table = merge_indices(series)
    seasons = assign_roles(classify_seasons(table, climate), climate["comparison_seasons"])

    recent = table.loc[str(climate["first_season"]) :, ["dmi_cpc", "dmi_hadisst"]]
    log.info("DMI cross-check, CPC against HadISST: r = %.2f", recent.corr().iloc[0, 1])

    out = resolve_path(config, "climate")
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / "climate_indices.csv", date_format="%Y-%m-%d", float_format="%.3f")
    seasons.to_csv(out / "wet_seasons.csv")
    write_summary(table, seasons, climate, out / "enso_summary.md")
    plot_indices(table, seasons, climate, out / "enso_iod_timeline.png")
    log.info("Wrote climate_indices.csv, wet_seasons.csv, enso_summary.md and enso_iod_timeline.png to %s", out)
    return seasons


def main(config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file.")) -> None:
    """Classify the wet seasons and report the observed state of the study season."""
    setup_logging()
    try:
        config = load_config(config_path)
        seasons = run(config)
    except (ConfigError, DownloadError, IndexFormatError, OSError) as exc:
        log.error("%s", exc)
        raise typer.Exit(code=1) from exc
    print()
    print(seasons.drop(columns="provisional").to_string(index=False, na_rep="-", float_format=lambda v: f"{v:+.2f}"))
    print()
    print(describe_study(seasons, config["climate"]["comparison_seasons"]["study"]))


if __name__ == "__main__":
    typer.run(main)
