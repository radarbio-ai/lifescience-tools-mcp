"""Europe PMC search.

A count has exactly one of three outcomes (see CountOutcome):
  counted     - a number; 0 means nothing was found
  unavailable - None + the reason the call failed (timeout, http 500, ...)
  rejected    - the query was refused: by the local check before sending,
                or by Europe PMC (errCode/errMsg, even inside a 200)
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass

from lstools_common.cache import Cache
from lstools_common.http import HttpClient, Result

log = logging.getLogger(__name__)

REST_BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"
SEARCH_URL = f"{REST_BASE}/search"
ARTICLE_URL = "https://europepmc.org/article/{source}/{id}"
DOI_URL = "https://doi.org/{doi}"

METHOD_VERSION = "1.1"  # 1.1: ™/® forms in STRICT (queries.symbol_forms)
SOURCE_NAME = "Europe PMC"
# Local limit, agreed for safety. Europe PMC's own errMsg mentions 1,500
# characters, but live it accepted 6,000-character queries (slowly).
QUERY_CHAR_LIMIT = 1500

# Called with the query just before a request is sent; returns None to go
# ahead, or the reason the call is not made (e.g. "not attempted: time limit").
BeforeCall = Callable[[str], "str | None"]


def source_info() -> dict:
    """Provenance block carried by every count result."""
    return {"method_version": METHOD_VERSION, "source": SOURCE_NAME, "endpoint": SEARCH_URL}


@dataclass
class CountOutcome:
    status: str          # "counted" | "unavailable" | "rejected"
    count: int | None    # set only when counted; 0 = nothing found
    query: str           # exact query sent (or refused)
    reason: str | None = None       # why unavailable / the rejection message
    fetched_at: str | None = None   # UTC time Europe PMC answered (None if never sent)
    from_cache: bool = False

    @property
    def nothing_found(self) -> bool:
        return self.status == "counted" and self.count == 0

    def to_dict(self) -> dict:
        return asdict(self)


def check_query(query: str) -> str | None:
    """Why a query must not be sent, or None if it looks well formed.

    Europe PMC silently "repairs" malformed queries and returns a plausible
    but wrong count (an unclosed quote gave 5,683 instead of ~3,600), so
    these are refused before sending.
    """
    if not query.strip():
        return "query is empty"
    if len(query) > QUERY_CHAR_LIMIT:
        return f"query is {len(query)} characters; the limit is {QUERY_CHAR_LIMIT}"
    in_quote = False
    depth = 0
    i = 0
    while i < len(query):
        ch = query[i]
        if ch == "\\":
            i += 2  # escaped character
            continue
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote and ch == "(":
            depth += 1
        elif not in_quote and ch == ")":
            depth -= 1
            if depth < 0:
                return "unbalanced brackets: ')' without a matching '('"
        i += 1
    if in_quote:
        return "unclosed double quote"
    if depth:
        return f"unbalanced brackets: {depth} '(' not closed"
    return None


class EuropePMC:
    def __init__(
        self, http: HttpClient, cache: Cache | None = None, *,
        clock: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.http = http
        self.cache = cache
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))

    def now(self) -> str:
        """Current UTC time, ISO 8601 to the second (e.g. 2026-11-23T10:15:00Z)."""
        return self._clock().astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @staticmethod
    def cache_key(query: str) -> str:
        return f"europepmc:hitCount:{query}"

    def hit_count(self, query: str, *, ttl_seconds: float) -> int | None:
        """The count, or None when it is unavailable or rejected."""
        return self.count(query, ttl_seconds=ttl_seconds).count

    def count(self, query: str, *, ttl_seconds: float,
              before_call: BeforeCall | None = None) -> CountOutcome:
        """hitCount for a query as a CountOutcome. Only counted results are
        cached, together with the UTC time Europe PMC answered.

        before_call(query) runs only when a request is about to be sent
        (after the local check and a cache miss). If it returns a reason,
        nothing is sent and the outcome is "unavailable" with that reason
        (e.g. a time limit); it is never 0 and never cached."""
        problem = check_query(query)
        if problem is not None:
            return CountOutcome("rejected", None, query, f"rejected (local check): {problem}")

        key = self.cache_key(query)
        if self.cache is not None:
            cached = self.cache.get(key)
            # Entries cached before fetched_at was recorded (bare ints) are refetched.
            if isinstance(cached, dict) and isinstance(cached.get("count"), int):
                return CountOutcome("counted", cached["count"], query,
                                    fetched_at=cached.get("fetched_at"), from_cache=True)

        if before_call is not None:
            stop = before_call(query)
            if stop is not None:
                return CountOutcome("unavailable", None, query, stop)

        r = self.http.get_json_result(
            SEARCH_URL,
            params={"query": query, "format": "json", "pageSize": 1, "resultType": "idlist"},
        )
        fetched_at = self.now()
        client_error = (r.reason or "").startswith("http 4") and r.reason != "http 429"
        if r.value is not None:
            rejected = _rejection(r.value)
        else:  # a 4xx with errMsg is a rejection; a 5xx is always "unavailable"
            rejected = _rejection_body(r.error_body) if client_error else None
        if rejected is not None:
            log.warning("Europe PMC rejected query %s: %s", query, rejected)
            return CountOutcome("rejected", None, query, f"rejected by Europe PMC: {rejected}",
                                fetched_at=fetched_at)
        if r.value is None:
            log.warning("Europe PMC count unavailable (%s) for query: %s", r.reason, query)
            return CountOutcome("unavailable", None, query, r.reason, fetched_at=fetched_at)
        n = _parse_hit_count(r.value)
        if n is None:
            return CountOutcome("unavailable", None, query, "no hitCount in response",
                                fetched_at=fetched_at)
        if self.cache is not None:
            self.cache.set(key, {"count": n, "fetched_at": fetched_at}, ttl_seconds)
        return CountOutcome("counted", n, query, fetched_at=fetched_at)

    def fetch_ids(
        self, query: str, *, page_size: int = 1000, max_results: int = 20000
    ) -> IdList | None:
        """All (source, id, pmcid) for a query via cursorMark + resultType=idlist.

        Returns None if any page fails (a partial list is never returned).
        Raises QueryRejected, before sending anything, for a query check_query refuses.
        """
        problem = check_query(query)
        if problem is not None:
            raise QueryRejected(f"rejected (local check): {problem}")
        cursor = "*"
        records: dict[tuple[str, str], str | None] = {}
        hit_count: int | None = None
        while True:
            data = self.http.get_json(
                SEARCH_URL,
                params={"query": query, "format": "json", "resultType": "idlist",
                        "pageSize": page_size, "cursorMark": cursor},
            )
            if not isinstance(data, dict):
                log.warning("Europe PMC id page unavailable for query: %s", query)
                return None
            if hit_count is None:
                hit_count = _parse_hit_count(data)
                if hit_count is None:
                    return None
                if hit_count > max_results:
                    raise PopulationTooLarge(hit_count, max_results)
            results = (data.get("resultList") or {}).get("result") or []
            for r in results:
                if r.get("id") and r.get("source"):
                    records[(r["source"], r["id"])] = r.get("pmcid")
            next_cursor = data.get("nextCursorMark")
            if not results or not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
        return IdList(hit_count=hit_count, records=records)

    def article_meta(self, source: str, ext_id: str) -> dict | None:
        """Title, journal, year, DOI, PMCID for one record (resultType=lite)."""
        return self.article_meta_result(source, ext_id).value

    def article_meta_result(self, source: str, ext_id: str) -> Result:
        """Like article_meta, but a failure carries its reason."""
        r = self.http.get_json_result(
            SEARCH_URL,
            params={"query": f"EXT_ID:{ext_id} AND SRC:{source}", "format": "json",
                    "resultType": "lite", "pageSize": 1},
        )
        if r.value is None:
            return r
        if not isinstance(r.value, dict):
            return Result(None, "unexpected response shape", r.attempts)
        if "errCode" in r.value:
            return Result(None, f"rejected: {r.value.get('errMsg')}", r.attempts)
        results = (r.value.get("resultList") or {}).get("result") or []
        if not results:
            return Result(None, "record not found", r.attempts)
        return Result(results[0], None, r.attempts)

    def full_text_xml(self, pmcid: str) -> str | None:
        return self.full_text_xml_result(pmcid).value

    def full_text_xml_result(self, pmcid: str, *, max_retries: int | None = None) -> Result:
        """Full-text JATS XML; a failure carries its reason. Europe PMC times
        out or returns 500 for many articles that are not open access, so
        callers pass max_retries=0 for those."""
        return self.http.get_text_result(
            f"{REST_BASE}/{pmcid}/fullTextXML", max_retries=max_retries
        )


class QueryRejected(ValueError):
    """The query was refused by the local check; nothing was sent."""


class PopulationTooLarge(RuntimeError):
    def __init__(self, hit_count: int, limit: int) -> None:
        super().__init__(f"{hit_count} results exceeds the sampling limit of {limit}")
        self.hit_count = hit_count
        self.limit = limit


@dataclass
class IdList:
    hit_count: int
    records: dict[tuple[str, str], str | None]  # (source, id) -> pmcid


def _rejection(data: object) -> str | None:
    """Europe PMC's error message when a (200) JSON body carries errCode."""
    if isinstance(data, dict) and "errCode" in data:
        return f"{data.get('errMsg') or 'no message'} (errCode {data.get('errCode')})"
    return None


def _rejection_body(body: str | None) -> str | None:
    """errMsg from a non-200 JSON error body, if there is one."""
    if not body:
        return None
    try:
        return _rejection(json.loads(body))
    except ValueError:
        return None


def _parse_hit_count(data: object) -> int | None:
    if not isinstance(data, dict):
        return None
    raw = data.get("hitCount")
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    return None
