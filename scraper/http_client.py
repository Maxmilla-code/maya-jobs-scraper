"""Polite HTTP client: one shared session, a clear User-Agent, and a per-host delay.

Every network call in the scraper goes through HttpClient, so the politeness rules live in one
place: an honest User-Agent, at least `min_interval` seconds between requests to the same host,
and a single retry on timeouts, 429 and 5xx responses (honouring Retry-After, capped at 30s).

The clock and sleep functions can be injected, so tests check the delays without waiting.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable
from urllib.parse import urlsplit

import requests

log = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "qa-job-scraper/1.0 (personal job search tool)"
MAX_RETRY_AFTER = 30.0  # never sleep longer than this, even if a server asks for more


class HttpClient:
    """requests.Session wrapper that spaces out requests per host and retries transient failures.

    Args:
        user_agent: sent on every request; the scraper appends a contact URL when one is configured.
        min_interval: minimum seconds between two requests to the same host.
        timeout: seconds before one request gives up.
        retries: extra attempts after a timeout, 429 or 5xx (1 means at most two attempts).
        sleep / clock: injectable for tests.
        session: an existing requests.Session, mainly for tests.
    """

    def __init__(
        self,
        user_agent: str = DEFAULT_USER_AGENT,
        min_interval: float = 1.0,
        timeout: float = 15.0,
        retries: int = 1,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        session: requests.Session | None = None,
    ) -> None:
        self.min_interval = min_interval
        self.timeout = timeout
        self.retries = retries
        self._sleep = sleep
        self._clock = clock
        self._last_request: dict[str, float] = {}
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept": "application/json"})

    def _wait_for_host(self, host: str) -> None:
        """Sleep until `min_interval` has passed since the last request to this host, then note the time."""
        last = self._last_request.get(host)
        if last is not None:
            remaining = self.min_interval - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request[host] = self._clock()

    def get(self, url: str, params: dict | None = None, headers: dict | None = None) -> requests.Response:
        """GET `url` and return the raw response, whatever its status.

        Waits for the per-host delay before every attempt, retries a connection error, 429 or 5xx
        up to `retries` times, and otherwise returns the response so the caller can read the status
        (the link checks need 403 and 404 as values, not exceptions). Raises after the last failed
        attempt only for connection-level errors.
        """
        host = urlsplit(url).netloc.lower()
        for attempt in range(self.retries + 1):
            self._wait_for_host(host)
            try:
                resp = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
            except requests.RequestException:
                if attempt < self.retries:
                    log.warning("Request to %s failed, retrying", url)
                    continue
                raise
            retryable = resp.status_code == 429 or resp.status_code >= 500
            if retryable and attempt < self.retries:
                delay = _retry_after(resp)
                log.warning("%s returned %s, retrying in %.0fs", url, resp.status_code, delay)
                self._sleep(delay)
                continue
            return resp
        raise RuntimeError("unreachable")

    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None) -> Any:
        """GET `url` and return the decoded JSON body. Raises requests.HTTPError for a 4xx/5xx status."""
        resp = self.get(url, params=params, headers=headers)
        resp.raise_for_status()
        return resp.json()


def _retry_after(resp: requests.Response) -> float:
    """Seconds to wait before a retry: the Retry-After header (default 5), kept between 1 and 30."""
    try:
        value = float(resp.headers.get("Retry-After", "5"))
    except ValueError:
        value = 5.0
    return max(1.0, min(value, MAX_RETRY_AFTER))
