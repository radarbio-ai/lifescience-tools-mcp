"""SEC EDGAR fetcher (company reported results, Part 2). No mcp import.

Endpoints (agreed 2026-12-07):
  filing list   https://data.sec.gov/submissions/CIK##########.json
  filing index  https://www.sec.gov/Archives/edgar/data/<CIK>/<accession-no-dashes>/<accession>-index.htm
  documents     https://www.sec.gov/Archives/edgar/data/<CIK>/<accession-no-dashes>/<file>

- SEC_USER_AGENT (publisher name + contact address) is required: unset or blank, from_env()
  refuses before a client exists, so no SEC call is made. It is sent to SEC only: this module
  builds its own HttpClient; the Europe PMC and USAspending clients never read the variable
  (and the shared client's fallback User-Agent never reaches SEC).
- SEC_RATE_LIMIT: requests per second, default 2; above 10 (SEC's limit) refused at start-up.
- Retries: SEC_MAX_RETRIES (2), only for 429 / 5xx / transport errors (the shared client).
- 403: "unavailable (SEC refused)" and no further SEC request from this Edgar (one run).
- 404 on one document: unavailable for that document only.
- Failures are never cached; successes are (submissions 6 h, archive documents 30 days).
- before_call (Part 4, the tool's time limit): asked before each SEC request, never for a cache
  hit, a local-check rejection or after a refusal; a reason means "unavailable" with that reason
  and no request.

Fetch outcome status: "fetched" | "unavailable" (the call failed) | "rejected" (a local check
failed: no request made).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from lstools_common.cache import Cache
from lstools_common.config import ConfigError, env, rate_limit_from_env
from lstools_common.http import HttpClient, Result

from . import settings
from .companies import cik10

log = logging.getLogger(__name__)

FETCHED = "fetched"
UNAVAILABLE = "unavailable"
REJECTED = "rejected"

SEC_REFUSED = "unavailable (SEC refused)"
REFUSED_NOW = f"{SEC_REFUSED}: http 403; no further SEC request is made in this run"
REFUSED_EARLIER = f"{SEC_REFUSED} earlier in this run; no request made"

_ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")  # one name: no slash, no leading dot


@dataclass
class Fetch:
    status: str               # fetched | unavailable | rejected
    value: Any | None         # parsed JSON (submissions) or text (index, document)
    reason: str | None
    status_code: int | None = None
    from_cache: bool = False


# ---- settings -----------------------------------------------------------------------------

def sec_user_agent() -> str:
    ua = env(settings.ENV_SEC_USER_AGENT)
    if ua is None:
        raise ConfigError(f"{settings.ENV_SEC_USER_AGENT} is not set; SEC requires a "
                          "User-Agent naming the publisher and a contact address. No SEC "
                          "request was made.")
    return ua


def sec_rate_limit() -> float:
    rate = rate_limit_from_env(settings.ENV_SEC_RATE_LIMIT, settings.DEFAULT_SEC_RATE_LIMIT)
    if rate > settings.MAX_SEC_RATE_LIMIT:
        raise ConfigError(f"{settings.ENV_SEC_RATE_LIMIT} must be at most "
                          f"{settings.MAX_SEC_RATE_LIMIT:g} requests per second (SEC's limit), "
                          f"got {rate:g}.")
    return rate


def from_env(cache: Cache | None = None, *, transport: httpx.BaseTransport | None = None,
             clock: Callable[[], float] | None = None,
             sleep: Callable[[float], None] | None = None) -> Edgar:
    """Edgar with its own client. Checks SEC_USER_AGENT and SEC_RATE_LIMIT first; raises
    ConfigError before any client is built."""
    ua = sec_user_agent()
    rate = sec_rate_limit()
    timing: dict[str, Any] = {}
    if clock is not None:
        timing["clock"] = clock
    if sleep is not None:
        timing["sleep"] = sleep
    http = HttpClient(rate_per_sec=rate, max_retries=settings.SEC_MAX_RETRIES,
                      transport=transport, user_agent=ua, **timing)
    return Edgar(http, cache)


# ---- local checks and URLs ----------------------------------------------------------------

def _check(cik: str, accession: str | None = None, filename: str | None = None) -> str | None:
    """Reason a request must not be made, or None."""
    if cik10(cik) is None:
        return f"rejected (local check): CIK {cik!r} is not 1-10 digits"
    if accession is not None and not _ACCESSION.fullmatch(accession):
        return f"rejected (local check): accession {accession!r} is not ##########-##-######"
    if filename is not None and not _FILENAME.fullmatch(filename):
        return f"rejected (local check): document name {filename!r} is not a plain file name"
    return None


def _folder(cik: str, accession: str) -> str:
    return f"{settings.ARCHIVES_URL}/{int(cik10(cik))}/{accession.replace('-', '')}"


def submissions_url(cik: str) -> str:
    if (bad := _check(cik)) is not None:
        raise ValueError(bad)
    return settings.SUBMISSIONS_URL.format(cik10=cik10(cik))


def index_url(cik: str, accession: str) -> str:
    if (bad := _check(cik, accession)) is not None:
        raise ValueError(bad)
    return f"{_folder(cik, accession)}/{accession}-index.htm"


def document_url(cik: str, accession: str, filename: str) -> str:
    if (bad := _check(cik, accession, filename)) is not None:
        raise ValueError(bad)
    return f"{_folder(cik, accession)}/{filename}"


# ---- fetcher ------------------------------------------------------------------------------

class Edgar:
    """One run. A 403 stops every later request of this Edgar, so the MCP tool builds one per
    call (sharing the client, so the rate limit holds across calls, and the cache)."""

    def __init__(self, http: HttpClient, cache: Cache | None = None,
                 before_call: Callable[[str], str | None] | None = None) -> None:
        self.http = http
        self.cache = cache
        self.before_call = before_call  # url -> None (go ahead) or why the request is skipped
        self.refused = False  # set by the first 403; no SEC request after it

    def submissions(self, cik: str) -> Fetch:
        if (bad := _check(cik)) is not None:
            return Fetch(REJECTED, None, bad)
        return self._get(submissions_url(cik), json=True, ttl=settings.TTL_SUBMISSIONS)

    def index(self, cik: str, accession: str) -> Fetch:
        if (bad := _check(cik, accession)) is not None:
            return Fetch(REJECTED, None, bad)
        return self._get(index_url(cik, accession), json=False, ttl=settings.TTL_ARCHIVE)

    def document(self, cik: str, accession: str, filename: str) -> Fetch:
        if (bad := _check(cik, accession, filename)) is not None:
            return Fetch(REJECTED, None, bad)
        return self._get(document_url(cik, accession, filename), json=False,
                         ttl=settings.TTL_ARCHIVE)

    def _get(self, url: str, *, json: bool, ttl: float) -> Fetch:
        key = f"sec:{url}"
        if self.cache is not None:
            hit = self.cache.get(key)
            if hit is not None:  # not an SEC request, so allowed after a refusal
                return Fetch(FETCHED, hit, None, None, from_cache=True)
        if self.refused:
            return Fetch(UNAVAILABLE, None, REFUSED_EARLIER)
        if self.before_call is not None:
            skipped = self.before_call(url)
            if skipped is not None:
                return Fetch(UNAVAILABLE, None, skipped)
        if json:
            r = self.http.get_json_result(url, max_retries=settings.SEC_MAX_RETRIES)
        else:
            r = self.http.get_text_result(url, accept="text/html",
                                          max_retries=settings.SEC_MAX_RETRIES)
        if r.value is None:
            return self._failure(r)
        if self.cache is not None:
            self.cache.set(key, r.value, ttl)
        return Fetch(FETCHED, r.value, None, r.status_code)

    def _failure(self, r: Result) -> Fetch:
        if r.status_code == 403:
            self.refused = True
            log.warning("SEC answered 403; no further SEC request in this run.")
            return Fetch(UNAVAILABLE, None, REFUSED_NOW, 403)
        n = r.attempts
        return Fetch(UNAVAILABLE, None, f"{r.reason} after {n} attempt{'s' if n != 1 else ''}",
                     r.status_code)
