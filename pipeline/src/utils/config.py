"""Load config/pipeline.yaml and resolve paths against the pipeline folder."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

PIPELINE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PIPELINE_ROOT / "config" / "pipeline.yaml"
REQUIRED_SECTIONS = ("aoi", "grid", "himawari", "qa", "output", "retry", "climate", "rainfall", "paths")


class ConfigError(ValueError):
    """The configuration file is missing, unreadable or incomplete."""


def load_config(path: Path | str = DEFAULT_CONFIG) -> dict[str, Any]:
    path = Path(path)
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"Config file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"Config file is not valid YAML: {path}\n{exc}") from exc

    if not isinstance(config, dict):
        raise ConfigError(f"Config file is empty or not a mapping: {path}")
    missing = [name for name in REQUIRED_SECTIONS if name not in config]
    if missing:
        raise ConfigError(f"Config file {path} lacks sections: {', '.join(missing)}")
    return config


def resolve_path(config: dict[str, Any], name: str) -> Path:
    """Absolute path for an entry of the `paths` section."""
    try:
        return PIPELINE_ROOT / config["paths"][name]
    except KeyError as exc:
        raise ConfigError(f"Config section 'paths' has no entry '{name}'") from exc
