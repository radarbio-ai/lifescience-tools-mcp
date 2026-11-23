"""Polite JSON-over-HTTP client: rate limit + retry with backoff.

A request that ultimately fails returns None ("unavailable"), never a
fake empty value. Callers must treat None as unknown, not as zero.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx

from . import config

log = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
BASE_USER_AGENT = "lifescience-tools-mcp/0.1"


class RateLimiter:
    """Spaces calls at least 1/rate seconds apart (thread-safe)."""

    def __init__(
        self,
        rate_per_sec: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if rate_per_sec <= 0:
            raise ValueError("rate_per_sec must be > 0")
        self.interval = 1.0 / rate_per_sec
        self._clock = clock
        self._sleep = sleep
        self._next_allowed: float | None = None
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            if self._next_allowed is not None and now < self._next_allowed:
                self._sleep(self._next_allowed - now)
                now = self._next_allowed
            self._next_allowed = now + self.interval


def build_user_agent(contact_email: str | None) -> str:
    if contact_email:
        return f"{BASE_USER_AGENT} (mailto:{contact_email})"
    return BASE_USER_AGENT


class HttpClient:
    def __init__(
        self,
        *,
        rate_per_sec: float | None = None,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        backoff_max: float = 30.0,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        user_agent: str | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        rate = rate_per_sec if rate_per_sec is not None else config.rate_limit_from_env()
        self.limiter = RateLimiter(rate, clock=clock, sleep=sleep)
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self._sleep = sleep
        ua = user_agent or build_user_agent(config.env(config.ENV_CONTACT_EMAIL))
        self._client = httpx.Client(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": ua},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(max(float(retry_after), 0.0), self.backoff_max)
            except ValueError:
                pass  # HTTP-date form: fall back to exponential backoff
        return min(self.backoff_base * (2**attempt), self.backoff_max)

    def _get(
        self, url: str, params: dict[str, Any] | None, accept: str
    ) -> httpx.Response | None:
        """GET with rate limit and retries. Returns the 200 response or None."""
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            last = attempt == attempts - 1
            self.limiter.wait()
            try:
                resp = self._client.get(url, params=params, headers={"Accept": accept})
            except httpx.TransportError as exc:  # includes timeouts
                log.warning("HTTP error on attempt %d/%d: %s", attempt + 1, attempts, exc)
                if last:
                    return None
                self._sleep(self._backoff(attempt, None))
                continue

            if resp.status_code == 200:
                return resp

            if resp.status_code in RETRYABLE_STATUS and not last:
                log.warning(
                    "HTTP %d on attempt %d/%d; retrying.",
                    resp.status_code, attempt + 1, attempts,
                )
                self._sleep(self._backoff(attempt, resp.headers.get("Retry-After")))
                continue

            log.warning("HTTP %d; giving up.", resp.status_code)
            return None
        return None

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any | None:
        """GET and decode JSON. Returns None if the call ultimately fails."""
        resp = self._get(url, params, "application/json")
        if resp is None:
            return None
        try:
            return resp.json()
        except ValueError:
            log.warning("Response was not valid JSON (status 200).")
            return None

    def get_text(
        self, url: str, params: dict[str, Any] | None = None, *, accept: str = "application/xml"
    ) -> str | None:
        """GET and return the body as text. Returns None if the call ultimately fails."""
        resp = self._get(url, params, accept)
        return None if resp is None else resp.text
