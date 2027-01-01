"""Read parts of a large remote file over HTTP, without downloading all of it."""

from __future__ import annotations

import io
import time
from typing import Any

import requests

from src.utils.retry import TIMEOUT_S, DownloadError, make_retrying

BLOCK = 1 << 20  # small reads (file metadata) are fetched and cached in 1 MiB blocks


class RemoteFileNotFound(DownloadError):
    """The server has no such file."""


class RangeFile(io.RawIOBase):
    """Seekable, read-only view of a remote file, for h5py and xarray.

    Requests are spaced out and retried, because the CHIRPS server rejects
    bursts with HTTP 429. Large reads, such as one compressed HDF5 chunk, are
    sent as a single request.
    """

    def __init__(self, url: str, retry_config: dict[str, Any], min_interval_s: float = 0.0) -> None:
        super().__init__()
        self.url = url
        self.bytes_read = 0
        self._retry = retry_config
        self._interval = min_interval_s
        self._session = requests.Session()
        self._blocks: dict[int, bytes] = {}
        self._position = 0
        self._last_request = 0.0
        self._size: int | None = None
        self._block(0)

    def _request(self, start: int, stop: int) -> bytes:
        """Bytes start (inclusive) to stop (exclusive)."""

        def _get() -> requests.Response:
            time.sleep(max(0.0, self._last_request + self._interval - time.monotonic()))
            try:
                response = self._session.get(self.url, headers={"Range": f"bytes={start}-{stop - 1}"}, timeout=TIMEOUT_S, stream=True)
                response.raise_for_status()
                if response.status_code != 206:  # never pull a whole multi-gigabyte file
                    response.close()
                    raise DownloadError(f"Server ignored the byte range for {self.url}")
                response.content  # noqa: B018  (read the body inside the retry)
                return response
            finally:
                self._last_request = time.monotonic()

        try:
            response = make_retrying(self._retry)(_get)
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                raise RemoteFileNotFound(f"Not found: {self.url}") from exc
            raise DownloadError(f"Could not read {self.url}: {exc}") from exc
        except requests.RequestException as exc:
            raise DownloadError(f"Could not read {self.url}: {exc}") from exc

        size = int(response.headers["Content-Range"].rsplit("/", 1)[1])
        if self._size is None:
            self._size = size
        expected = min(stop, size) - start
        if size != self._size or len(response.content) != expected:
            raise DownloadError(f"{self.url} changed or was cut short while being read; run again")
        self.bytes_read += expected
        return response.content

    def _block(self, number: int) -> bytes:
        if number not in self._blocks:
            self._blocks[number] = self._request(number * BLOCK, (number + 1) * BLOCK)
        return self._blocks[number]

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._position, io.SEEK_END: self._size}[whence]
        self._position = base + offset
        return self._position

    def readinto(self, buffer: Any) -> int:
        view = memoryview(buffer).cast("B")
        wanted = max(0, min(len(view), self._size - self._position))
        if wanted >= BLOCK:
            view[:wanted] = self._request(self._position, self._position + wanted)
            self._position += wanted
            return wanted
        done = 0
        while done < wanted:
            number, offset = divmod(self._position, BLOCK)
            piece = self._block(number)[offset : offset + wanted - done]
            view[done : done + len(piece)] = piece
            done += len(piece)
            self._position += len(piece)
        return wanted

    def close(self) -> None:
        if not self.closed:
            self._session.close()
            self._blocks.clear()
        super().close()
