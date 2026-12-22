"""HTTP access with retries, plus a block-cached range reader for .om files."""
import time
from collections import OrderedDict

import requests

RETRY_STATUS = {429, 500, 502, 503, 504}


class NotAvailable(Exception):
    """The remote object does not exist (as opposed to a transient failure)."""


def request(session, method, url, attempts=4, timeout=30, **kwargs):
    """Issue a request; retry transient failures with exponential backoff."""
    for attempt in range(attempts):
        try:
            response = session.request(method, url, timeout=timeout, **kwargs)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == attempts - 1:
                raise
        else:
            if response.status_code == 404:
                raise NotAvailable(url)
            if response.status_code not in RETRY_STATUS or attempt == attempts - 1:
                response.raise_for_status()
                return response
        time.sleep(2**attempt)


class RangeFile:
    """The fsspec subset omfiles needs (`size`, `cat_file`) over HTTP ranges.

    omfiles issues one tiny read per chunk. Regional subsets touch hundreds of
    neighbouring chunks, so reads are widened to blocks and cached.
    """

    def __init__(self, session, url, block=262_144, max_blocks=256):
        self.session, self.url, self.block, self.max_blocks = session, url, block, max_blocks
        head = request(session, "HEAD", url)
        self.length = int(head.headers["Content-Length"])
        self.etag = head.headers.get("ETag", "").strip('"')
        self._blocks = OrderedDict()

    def size(self, path=None):
        return self.length

    def _fetch(self, first, last):
        start, stop = first * self.block, min((last + 1) * self.block, self.length)
        headers = {"Range": f"bytes={start}-{stop - 1}"}
        if self.etag:  # fail rather than mix bytes of two object versions
            headers["If-Match"] = f'"{self.etag}"'
        body = request(self.session, "GET", self.url, headers=headers).content
        if len(body) != stop - start:
            raise IOError(f"short read from {self.url}: {len(body)} of {stop - start} bytes")
        for i in range(first, last + 1):
            offset = (i - first) * self.block
            self._blocks[i] = body[offset:offset + self.block]

    def cat_file(self, path=None, start=0, end=None, **_):
        end = self.length if end is None else end
        if end <= start:
            return b""
        first, last = start // self.block, (end - 1) // self.block
        missing = [i for i in range(first, last + 1) if i not in self._blocks]
        if missing:
            self._fetch(missing[0], missing[-1])
        data = b"".join(self._blocks[i] for i in range(first, last + 1))
        while len(self._blocks) > self.max_blocks:
            self._blocks.popitem(last=False)
        return data[start - first * self.block:end - first * self.block]
