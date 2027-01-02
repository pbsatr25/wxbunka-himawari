"""Quality control: run one Himawari-8 and one Himawari-9 scene end to end.

    python scripts/verify_scene.py

For each scene it checks that band 13 is physically plausible and nearly free of
gaps, then saves a three-panel diagnostic figure to data/processed/qc/. The exit
code is 0 only if both scenes pass.
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import s3fs
import typer

from src.ingest.himawari_pipeline import output_paths, process_scene, update_catalog
from src.utils.config import DEFAULT_CONFIG, load_config, resolve_path
from src.utils.logger import setup_logging
from src.viz.qc_plots import diagnostic_figure

log = logging.getLogger("verify_scene")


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
            png_path = resolve_path(config, "qc") / f"diagnostic_{when:%Y%m%d_%H%M}.png"
            diagnostic_figure(output_paths(when, config)[0], png_path, config)
            print(f"      Map: {png_path}")
    raise typer.Exit(code=0 if passed else 1)


if __name__ == "__main__":
    typer.run(main)
