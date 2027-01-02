"""Exponential-backoff retries and a text download built on them."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import requests
from tenacity import Retrying, before_sleep_log, retry_if_exception, stop_after_attempt, wait_random_exponential

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
TIMEOUT_S = (10, 60)  # connect, read


class DownloadError(RuntimeError):
    """A download failed for good."""


def is_transient(exc: BaseException) -> bool:
    """True for errors that may succeed on a later attempt."""
    if isinstance(exc, requests.HTTPError):
        return exc.response is not None and exc.response.status_code in RETRYABLE_STATUS
    return isinstance(
        exc,
        (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError, ConnectionError, TimeoutError),
    )


def make_retrying(retry_config: dict[str, Any], transient: Callable[[BaseException], bool] = is_transient) -> Retrying:
    """Retry transient errors, waiting a random, exponentially growing time."""
    return Retrying(
        retry=retry_if_exception(transient),
        stop=stop_after_attempt(retry_config["max_attempts"]),
        wait=wait_random_exponential(multiplier=retry_config["initial_wait_s"], max=retry_config["max_wait_s"]),
        before_sleep=before_sleep_log(log, logging.WARNING),
        reraise=True,
    )


def fetch_text(url: str, retry_config: dict[str, Any]) -> str:
    """Download a text file, retrying transient failures."""

    def _get() -> str:
        response = requests.get(url, timeout=TIMEOUT_S)
        response.raise_for_status()
        return response.content.decode("utf-8", errors="replace")

    try:
        return make_retrying(retry_config)(_get)
    except requests.RequestException as exc:
        raise DownloadError(f"Could not download {url}: {exc}") from exc
