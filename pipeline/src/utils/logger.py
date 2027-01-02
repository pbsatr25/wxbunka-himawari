"""Console logging with UTC timestamps."""

from __future__ import annotations

import logging
import time


def setup_logging(level: int = logging.INFO) -> None:
    """Configure the root logger. Call once, from a command-line entry point."""
    formatter = logging.Formatter("%(asctime)sZ %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%dT%H:%M:%S")
    formatter.converter = time.gmtime
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    logging.basicConfig(level=level, handlers=[handler], force=True)
