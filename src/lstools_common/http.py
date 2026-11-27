"""Polite JSON-over-HTTP client (GET and POST): rate limit + retry with backoff.

A request that ultimately fails returns None ("unavailable"), never a
fake empty value. Callers must treat None as unknown, not as zero.
"""

from __future__ import annotations

import logging
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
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
        self, url: str, params: dict[str, Any] | None, accept: str,
        max_retries: int | None = None,
    ) -> Fetched:
        return self._request("GET", url, params=params, accept=accept, max_retries=max_retries)

    def _request(
        self, method: str, url: str, *, params: dict[str, Any] | None = None,
        json_body: Any | None = None, accept: str = "application/json",
        max_retries: int | None = None,
    ) -> Fetched:
        """One request (GET or POST) with rate limit and retries. Returns the 200
        response, or the reason the last attempt failed."""
        retries = self.max_retries if max_retries is None else max_retries
        attempts = retries + 1
        reason = "no attempt made"
        for attempt in range(attempts):
            last = attempt == attempts - 1
            self.limiter.wait()
            try:
                resp = self._client.request(method, url, params=params, json=json_body,
                                            headers={"Accept": accept})
            except httpx.TransportError as exc:  # includes timeouts
                reason = failure_reason(exc)
                log.warning("HTTP error on attempt %d/%d: %s", attempt + 1, attempts, exc)
                if last:
                    return Fetched(None, reason, attempt + 1)
                self._sleep(self._backoff(attempt, None))
                continue

            if resp.status_code == 200:
                return Fetched(resp, None, attempt + 1, status_code=200)

            reason = f"http {resp.status_code}"
            if resp.status_code in RETRYABLE_STATUS and not last:
                log.warning(
                    "HTTP %d on attempt %d/%d; retrying.",
                    resp.status_code, attempt + 1, attempts,
                )
                self._sleep(self._backoff(attempt, resp.headers.get("Retry-After")))
                continue

            log.warning("HTTP %d; giving up.", resp.status_code)
            return Fetched(None, reason, attempt + 1, resp.text[:2000], resp.status_code)
        return Fetched(None, reason, attempts)

    def get_json_result(
        self, url: str, params: dict[str, Any] | None = None, *, max_retries: int | None = None
    ) -> Result:
        """GET and decode JSON; on failure value is None and reason says why."""
        return self._json(self._get(url, params, "application/json", max_retries))

    def post_json_result(
        self, url: str, body: Any, *, max_retries: int | None = None
    ) -> Result:
        """POST a JSON body and decode the JSON answer, with the same rate limit and
        retries as GET; on failure value is None and reason says why."""
        return self._json(self._request("POST", url, json_body=body, max_retries=max_retries))

    @staticmethod
    def _json(f: Fetched) -> Result:
        if f.response is None:
            return Result(None, f.reason, f.attempts, f.error_body, f.status_code)
        try:
            return Result(f.response.json(), None, f.attempts, status_code=f.status_code)
        except ValueError:
            log.warning("Response was not valid JSON (status 200).")
            return Result(None, "invalid JSON in 200 response", f.attempts,
                          status_code=f.status_code)

    def get_text_result(
        self, url: str, params: dict[str, Any] | None = None, *,
        accept: str = "application/xml", max_retries: int | None = None,
    ) -> Result:
        """GET the body as text; on failure value is None and reason says why."""
        f = self._get(url, params, accept, max_retries)
        if f.response is None:
            return Result(None, f.reason, f.attempts, f.error_body, f.status_code)
        return Result(f.response.text, None, f.attempts, status_code=f.status_code)

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any | None:
        """GET and decode JSON. Returns None if the call ultimately fails."""
        return self.get_json_result(url, params).value

    def get_text(
        self, url: str, params: dict[str, Any] | None = None, *, accept: str = "application/xml"
    ) -> str | None:
        """GET and return the body as text. Returns None if the call ultimately fails."""
        return self.get_text_result(url, params, accept=accept).value


@dataclass
class Fetched:
    response: httpx.Response | None
    reason: str | None
    attempts: int
    error_body: str | None = None  # body of the last non-200 response
    status_code: int | None = None  # HTTP status of the last response (None: no response)


@dataclass
class Result:
    """value is None exactly when the call failed; reason then says why
    ("timeout", "ssl", "connect", "http 500", ...)."""

    value: Any | None
    reason: str | None
    attempts: int
    error_body: str | None = None  # body of the last non-200 response, if any
    status_code: int | None = None  # HTTP status of the last response (None: no response)


def failure_reason(exc: BaseException) -> str:
    """Short, stable label for a transport failure."""
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    chain: list[BaseException] = []
    cur: BaseException | None = exc
    while cur is not None and cur not in chain:
        chain.append(cur)
        cur = cur.__cause__ or cur.__context__
    if any(isinstance(e, ssl.SSLError) for e in chain) or "ssl" in str(exc).lower():
        return "ssl"
    if isinstance(exc, httpx.ConnectError):
        return "connect"
    return f"transport error ({type(exc).__name__})"
