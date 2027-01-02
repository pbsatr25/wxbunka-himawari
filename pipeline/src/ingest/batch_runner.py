"""Batch ingestion of Himawari scenes, with a plan shown before any download.

    python -m src.ingest.batch_runner --mode macro --dry-run
    python -m src.ingest.batch_runner --mode macro
    python -m src.ingest.batch_runner --mode macro --season 2015 --workers 2
    python -m src.ingest.batch_runner --mode event --event-id TEMPLATE-1 --dry-run

macro  00, 06, 12 and 18 UTC, October to March, for the seasons in the config.
event  every 10 minutes, for the enabled events in config/events.yaml.

--dry-run prints the scene counts and estimated sizes and downloads nothing.
Finished scenes are never fetched again, so an interrupted run (Ctrl+C) is
continued by the same command. Run one instance at a time.
"""

from __future__ import annotations

import logging
import re
import shutil
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import pandas as pd
import s3fs
import typer
import yaml

from src.ingest import himawari_pipeline as himawari
from src.utils.config import DEFAULT_CONFIG, PIPELINE_ROOT, ConfigError, load_config, resolve_path
from src.utils.logger import setup_logging

log = logging.getLogger(__name__)

PROVINCES = {"DKI Jakarta", "Jawa Barat", "Jawa Tengah", "Daerah Istimewa Yogyakarta", "Jawa Timur", "Banten"}
EVENT_FIELDS = ("event_id", "name", "province", "start_utc", "end_utc", "source_reference", "notes")
MAX_EVENT_HOURS = 72
FULL_DISK_UNTIL = datetime(2019, 12, 10)  # the archive has no segments before this
PUBLICATION_DELAY = timedelta(hours=1)
_worker: dict[str, Any] = {}


# ---------------------------------------------------------------------- Scenes
@dataclass(frozen=True)
class Group:
    """Scenes reported together: one season or one event."""

    name: str
    times: list[datetime]


def season_groups(seasons: list[int], config: dict[str, Any]) -> list[Group]:
    """6-hourly times from 1 October to 31 March; 2026 means 2026/27."""
    sampling = config["himawari"]["sampling"]
    return [
        Group(f"{year}/{(year + 1) % 100:02d}", himawari.scene_times("macro", datetime(year, 10, 1), datetime(year + 1, 3, 31, 23, 59), sampling))
        for year in dict.fromkeys(seasons)
    ]


def load_events(path: Path) -> list[dict[str, Any]]:
    """Read and check the event registry."""
    try:
        events = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("events") or []
    except (OSError, yaml.YAMLError, AttributeError) as exc:
        raise ConfigError(f"Cannot read {path}: {exc}") from exc
    seen = set()
    for number, event in enumerate(events, start=1):
        label = event.get("event_id") or f"event number {number}"
        if missing := [name for name in EVENT_FIELDS if not event.get(name)]:
            raise ConfigError(f"{label}: missing {', '.join(missing)}")
        if not re.fullmatch(r"[A-Za-z0-9-]+", str(label)) or label in seen:
            raise ConfigError(f"{label}: event_id must be unique and use letters, digits and hyphens")
        seen.add(label)
        event["province"] = [event["province"]] if isinstance(event["province"], str) else event["province"]
        if unknown := set(event["province"]) - PROVINCES:
            raise ConfigError(f"{label}: unknown province {', '.join(sorted(unknown))}")
        try:
            event["start"], event["end"] = (himawari.parse_bound(str(event[key]), key == "end_utc") for key in ("start_utc", "end_utc"))
        except ValueError as exc:
            raise ConfigError(f"{label}: {exc}") from exc
        if not timedelta(0) <= event["end"] - event["start"] <= timedelta(hours=MAX_EVENT_HOURS):
            raise ConfigError(f"{label}: end_utc must be 0 to {MAX_EVENT_HOURS} hours after start_utc")
        if event.get("enabled") and "TODO" in str(event["source_reference"]):
            raise ConfigError(f"{label}: add a source_reference before enabling the event")
    return events


def event_groups(events: list[dict[str, Any]], wanted: list[str], config: dict[str, Any]) -> list[Group]:
    """Enabled events, or exactly the ones named."""
    if unknown := set(wanted) - {event["event_id"] for event in events}:
        raise ConfigError(f"No such event: {', '.join(sorted(unknown))}")
    chosen = [event for event in events if (event["event_id"] in wanted if wanted else event.get("enabled"))]
    return [Group(event["event_id"], himawari.scene_times("event", event["start"], event["end"], config["himawari"]["sampling"])) for event in chosen]


# ------------------------------------------------------------------------ Plan
def scene_sizes(catalog: pd.DataFrame, config: dict[str, Any]) -> dict[str, dict[str, float]]:
    """Average MB downloaded and kept per scene, measured where possible."""
    sizes = {layout: dict(values) for layout, values in config["batch"]["typical_mb"].items()}
    done = catalog[catalog["status"].isin(himawari.DONE)]
    for layout in sizes:
        rows = done[done["source_layout"] == layout]
        if rows.empty:
            continue
        sizes[layout]["download"] = float(rows["download_mb"].mean())
        files = [PIPELINE_ROOT / path for path in rows["output_path"]]
        if kept := [path.stat().st_size / 1e6 for path in files if path.exists()]:
            sizes[layout]["output"] = sum(kept) / len(kept)
    return sizes


def make_plan(groups: list[Group], catalog: pd.DataFrame, config: dict[str, Any], need_cog: bool, now: datetime) -> tuple[pd.DataFrame, list[datetime]]:
    """Table of counts and sizes per group, and the scenes left to fetch."""
    sizes = scene_sizes(catalog, config)
    rows, todo = [], []
    claimed: set[datetime] = set()
    for group in groups:
        times = [when for when in group.times if when not in claimed]  # overlapping events
        claimed.update(times)
        available = [when for when in times if when <= now - PUBLICATION_DELAY]
        remaining = [when for when in available if not himawari.is_done(when, catalog, config, need_cog)]
        layouts = ["full_disk" if when < FULL_DISK_UNTIL else "segmented" for when in remaining]
        rows.append({
            "group": group.name, "expected": len(times), "completed": len(available) - len(remaining),
            "not_yet_available": len(times) - len(available), "remaining": len(remaining),
            "download_gb": sum(sizes[layout]["download"] for layout in layouts) / 1e3,
            "disk_gb": sum(sizes[layout]["output"] for layout in layouts) / 1e3,
        })
        todo += remaining
    return pd.DataFrame(rows), todo


def print_plan(plan: pd.DataFrame, config: dict[str, Any]) -> None:
    total = plan.drop(columns="group").sum()
    table = pd.concat([plan, pd.DataFrame([{"group": "TOTAL", **total}])], ignore_index=True)
    counts = ["expected", "completed", "not_yet_available", "remaining"]
    table[counts] = table[counts].astype(int)
    free = shutil.disk_usage(PIPELINE_ROOT).free / 1e9
    typer.echo("\n" + table.to_string(index=False, float_format=lambda value: f"{value:.2f}"))
    typer.echo(f"\nInternet traffic: about {total['download_gb']:.1f} GB. Kept on disk: about {total['disk_gb']:.1f} GB ({free:.0f} GB free).")
    typer.echo("Raw files are deleted scene by scene, so the traffic is never stored.")


# ------------------------------------------------------------------------- Run
def _start_worker(config: dict[str, Any], make_cog: bool) -> None:
    setup_logging()
    _worker.update(config=config, make_cog=make_cog, fs=s3fs.S3FileSystem(anon=True))


def _process(when: datetime) -> himawari.SceneResult:
    return himawari.process_scene(when, _worker["fs"], _worker["config"], _worker["make_cog"])


def run_batch(
    todo: list[datetime], config: dict[str, Any], make_cog: bool, workers: int,
    process: Callable[[datetime], himawari.SceneResult] = _process, pool_factory: Callable[..., Any] = ProcessPoolExecutor,
) -> dict[str, int]:
    """Process scenes in parallel; only this process writes the catalog."""
    catalog_path = resolve_path(config, "catalog")
    himawari.remove_stale_folders(resolve_path(config, "temp"))
    counts: dict[str, int] = {}
    waiting, failures, finished = iter(todo), 0, 0
    began = datetime.now()
    pool = pool_factory(max_workers=workers, initializer=_start_worker, initargs=(config, make_cog))
    active: set[Future] = set()
    try:
        # Keep only a few scenes queued, so stopping takes seconds, not hours.
        for when in waiting:
            active.add(pool.submit(process, when))
            if len(active) >= 2 * workers:
                break
        while active:
            complete, active = wait(active, return_when=FIRST_COMPLETED)
            for future in complete:
                result = future.result()
                himawari.update_catalog(catalog_path, result)
                finished += 1
                counts[result.status] = counts.get(result.status, 0) + 1
                failures = failures + 1 if result.status == "failed" else 0
                left = (datetime.now() - began) / finished * (len(todo) - finished)
                log.info("[%d/%d] %s %s %s%s, about %s left", finished, len(todo), f"{result.timestamp:%Y-%m-%d %H:%M}", result.satellite,
                         result.status, f" ({result.message})" if result.message else "", str(left).split(".")[0])
                if failures >= config["batch"]["stop_after_failures"]:
                    log.error("Stopping: %d scenes in a row failed. Check the connection, then run the same command again.", failures)
                    return counts
                if (when := next(waiting, None)) is not None:
                    active.add(pool.submit(process, when))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    return counts


def main(
    mode: himawari.Mode = typer.Option(..., help="macro: 6-hourly seasons. event: 10-minute events from config/events.yaml."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print the plan and stop. Downloads nothing."),
    season: list[int] = typer.Option([], help="macro only: first year of a season, 2026 for 2026/27. Repeatable. Default: all in the config."),
    event_id: list[str] = typer.Option([], "--event-id", help="event only: fetch this event even if disabled. Repeatable."),
    workers: int = typer.Option(0, min=0, max=8, help="Scenes processed at once. Default: batch.workers in the config."),
    cog: bool = typer.Option(False, "--cog", help="Also write band 13 as a Cloud Optimized GeoTIFF."),
    config_path: Path = typer.Option(DEFAULT_CONFIG, "--config", help="Pipeline configuration file."),
) -> None:
    """Plan and run a batch of Himawari scenes."""
    setup_logging()
    try:
        config = load_config(config_path)
        if (season and mode is himawari.Mode.event) or (event_id and mode is himawari.Mode.macro):
            raise ConfigError("--season belongs to macro mode and --event-id to event mode")
        if mode is himawari.Mode.macro:
            groups = season_groups(season or config["batch"]["seasons"], config)
        else:
            groups = event_groups(load_events(resolve_path(config, "events")), event_id, config)
    except (ConfigError, ValueError) as exc:
        log.error("%s", exc)
        raise typer.Exit(code=2) from exc
    if not groups:
        typer.echo("No enabled events in config/events.yaml. Enable one, or name it with --event-id.")
        return

    make_cog = cog or config["output"]["cog"]["enabled"]
    catalog = himawari.load_catalog(resolve_path(config, "catalog"))
    plan, todo = make_plan(groups, catalog, config, make_cog, datetime.now(timezone.utc).replace(tzinfo=None))
    print_plan(plan, config)
    if dry_run:
        typer.echo("Dry run: nothing was downloaded.")
        return
    if not todo:
        typer.echo("Nothing to fetch.")
        return
    free = shutil.disk_usage(PIPELINE_ROOT).free / 1e9
    if free - plan["disk_gb"].sum() < config["batch"]["min_free_disk_gb"]:
        log.error("Not enough disk space: %.1f GB free", free)
        raise typer.Exit(code=1)
    counts = run_batch(todo, config, make_cog, workers or config["batch"]["workers"])
    log.info("Finished: %s", ", ".join(f"{count} {status}" for status, count in counts.items()))
    if counts.get("failed"):
        raise typer.Exit(code=1)


if __name__ == "__main__":
    typer.run(main)
