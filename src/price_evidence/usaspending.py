"""USAspending.gov fetcher: counts, paged award search and award detail.

Every list has one of four outcomes (ListOutcome.status):
  found         - records (the API returned at least one award)
  nothing_found - the API answered and returned none
  unavailable   - the call failed (timeout, http 503 after retries, ...): records None
  rejected      - USAspending refused the request (4xx with its message): records None
A list is complete only when every page was fetched, its length equals the count, and
every row has a generated_internal_id. A page cap or a failed page never gives a partial
list: records is None and the reason says why. A list that disagrees with the count, or has
rows without an ID, is returned with those facts in the reason (retry_helps False: the same
request gives the same answer) and is never cached. Rows without an ID are counted and
their Award IDs listed, not dropped silently. Only complete, successful answers are cached,
keyed by the exact request body; a cached list whose length differs from the current count
is not used.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from urllib.parse import quote

from lstools_common.cache import Cache
from lstools_common.http import HttpClient, Result

from . import settings

log = logging.getLogger(__name__)

# Called with a short label just before a request is sent; returns None to go ahead,
# or the reason the request is not made (e.g. "not attempted: time limit ...").
BeforeCall = Callable[[str], "str | None"]


def cache_key(kind: str, body: dict) -> str:
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return f"usaspending:{kind}:v1:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class RequestLog:
    endpoint: str
    method: str
    body: dict | None
    fetched_at: str | None
    from_cache: bool
    http_status: int | None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GroupCounts:
    status: str                     # "counted" | "unavailable" | "rejected"
    counts: dict[str, int] | None   # award group -> count, when counted
    reason: str | None
    request: RequestLog | None


@dataclass
class ListOutcome:
    group: str
    term: str
    status: str                       # found | nothing_found | unavailable | rejected
    records: list[dict] | None
    api_total: int | None
    complete: bool
    reason: str | None = None
    requests: list[RequestLog] = field(default_factory=list)
    rows_without_id: int = 0                 # rows with no generated_internal_id, not listed
    rows_without_id_award_ids: list = field(default_factory=list)
    retry_helps: bool = True                 # False: calling again gives the same answer


@dataclass
class DetailOutcome:
    status: str                       # "fetched" | "unavailable" | "rejected"
    total_obligation: float | None
    date_signed: str | None
    reason: str | None
    request: RequestLog | None


def _attempts(n: int) -> str:
    return f"{n} attempt{'' if n == 1 else 's'}"


def _message(body: str | None) -> str | None:
    """USAspending's error text: "message" (422) or "detail" (400, pydantic 422)."""
    if not body:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return body.strip()[:300] or None
    if isinstance(data, dict):
        for k in ("message", "detail"):
            if isinstance(data.get(k), str):
                return data[k]
    return None


def failure(r: Result) -> tuple[str, str]:
    """(status, reason) for a failed Result: 4xx other than 429 is a rejection."""
    code = r.status_code
    if code is not None and 400 <= code < 500 and code != 429:
        msg = _message(r.error_body) or "no message"
        return "rejected", f"rejected by USAspending ({code}): {msg}"
    reason = f"{r.reason} after {_attempts(r.attempts)}"
    if code is not None and not (r.error_body or "").strip():
        reason += " (body empty)"
    return "unavailable", reason


class USAspending:
    def __init__(self, http: HttpClient, cache: Cache | None = None, *,
                 clock: Callable[[], dt.datetime] | None = None) -> None:
        self.http = http
        self.cache = cache
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))

    def now(self) -> str:
        return self._clock().astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # ---- bodies -------------------------------------------------------------------------

    @staticmethod
    def _time_period(start: str, end: str) -> list[dict]:
        return [{"start_date": start, "end_date": end, "date_type": settings.DATE_TYPE}]

    def count_body(self, term: str, *, start: str, end: str) -> dict:
        return {"filters": {"description": term, "time_period": self._time_period(start, end)},
                "subawards": False}

    def search_body(self, term: str, group: str, *, start: str, end: str, page: int = 1) -> dict:
        if group not in settings.GROUPS:
            raise ValueError(f"unknown award group {group!r}; one of {sorted(settings.GROUPS)}")
        return {
            "filters": {"description": term,
                        "award_type_codes": list(settings.GROUPS[group]),
                        "time_period": self._time_period(start, end)},
            "fields": list(settings.SEARCH_FIELDS), "limit": settings.PAGE_SIZE, "page": page,
            "sort": settings.SORT_FIELD, "order": "asc", "subawards": False,
        }

    # ---- calls --------------------------------------------------------------------------

    def _cached(self, key: str) -> dict | None:
        if self.cache is None:
            return None
        hit = self.cache.get(key)
        return hit if isinstance(hit, dict) else None

    def count(self, term: str, *, start: str, end: str,
              before_call: BeforeCall | None = None) -> GroupCounts:
        body = self.count_body(term, start=start, end=end)
        key = cache_key("count", body)
        hit = self._cached(key)
        if hit is not None:
            return GroupCounts("counted", hit["counts"], None,
                               RequestLog(settings.COUNT_URL, "POST", body, hit["fetched_at"],
                                          True, 200))
        if before_call is not None:
            stop = before_call(f"count {term}")
            if stop is not None:
                return GroupCounts("unavailable", None, stop, None)
        r = self.http.post_json_result(settings.COUNT_URL, body)
        log_ = RequestLog(settings.COUNT_URL, "POST", body, self.now(), False, r.status_code)
        if r.value is None:
            status, reason = failure(r)
            return GroupCounts(status, None, reason, log_)
        results = r.value.get("results") if isinstance(r.value, dict) else None
        if not isinstance(results, dict) or not all(
                isinstance(v, int) and not isinstance(v, bool) and v >= 0
                for v in results.values()):
            return GroupCounts("unavailable", None, "unexpected response shape", log_)
        if self.cache is not None:
            self.cache.set(key, {"counts": results, "fetched_at": log_.fetched_at},
                           settings.TTL_COUNT)
        return GroupCounts("counted", dict(results), None, log_)

    def search(self, term: str, group: str, *, start: str, end: str,
               page_cap: int = settings.PAGE_CAP, expected_total: int | None = None,
               before_call: BeforeCall | None = None) -> ListOutcome:
        first = self.search_body(term, group, start=start, end=end)
        key = cache_key("awards", {k: v for k, v in first.items() if k != "page"})
        hit = self._cached(key)
        # A cached list that disagrees with the current count is not used (price 1.0 cached
        # such lists); it is fetched again, and cached only if it now agrees.
        if hit is not None and (expected_total is None or len(hit["records"]) == expected_total):
            logs = [RequestLog(settings.SEARCH_URL, "POST", b, hit["fetched_at"], True, 200)
                    for b in hit["bodies"]]
            return self._finish(term, group, hit["records"], expected_total, logs, [])

        records: dict[str, dict] = {}
        no_id: list = []
        logs: list[RequestLog] = []
        for page in range(1, page_cap + 1):
            body = self.search_body(term, group, start=start, end=end, page=page)
            if before_call is not None:
                stop = before_call(f"search {term} {group} page {page}")
                if stop is not None:
                    return ListOutcome(group, term, "unavailable", None, None, False, stop, logs)
            r = self.http.post_json_result(settings.SEARCH_URL, body)
            logs.append(RequestLog(settings.SEARCH_URL, "POST", body, self.now(), False,
                                   r.status_code))
            if r.value is None:
                status, reason = failure(r)
                return ListOutcome(group, term, status, None, None, False, reason, logs)
            data = r.value if isinstance(r.value, dict) else {}
            rows, meta = data.get("results"), data.get("page_metadata")
            if not isinstance(rows, list) or not isinstance(meta, dict):
                return ListOutcome(group, term, "unavailable", None, None, False,
                                   "unexpected response shape", logs)
            for row in rows:
                gid = row.get("generated_internal_id") if isinstance(row, dict) else None
                if not gid:
                    no_id.append(row.get("Award ID") if isinstance(row, dict) else None)
                elif gid not in records:
                    records[gid] = row
            if not meta.get("hasNext"):
                break
        else:
            return ListOutcome(group, term, "found", None, None, False,
                               f"more than {page_cap * settings.PAGE_SIZE:,} awards match; the "
                               f"page cap of {page_cap} pages of {settings.PAGE_SIZE} was "
                               "reached, so no records are listed", logs)

        found = list(records.values())
        agrees = expected_total is None or expected_total == len(found)
        if self.cache is not None and agrees and not no_id:
            self.cache.set(key, {"records": found, "fetched_at": logs[0].fetched_at,
                                 "bodies": [lg.body for lg in logs]}, settings.TTL_SEARCH)
        return self._finish(term, group, found, expected_total, logs, no_id)

    @staticmethod
    def _finish(term: str, group: str, records: list[dict], expected_total: int | None,
                logs: list[RequestLog], no_id: list) -> ListOutcome:
        status = "found" if records or no_id else "nothing_found"
        reasons: list[str] = []
        if expected_total is not None and expected_total != len(records):
            reasons.append(f"count {expected_total} vs fetched {len(records)} "
                           f"({settings.MISMATCH_REASON})")
        if no_id:
            reasons.append(f"{len(no_id)} row(s) without generated_internal_id not listed "
                           f"(Award IDs: {', '.join(str(a) for a in no_id)})")
        if reasons:
            total = expected_total if expected_total is not None else len(records) + len(no_id)
            return ListOutcome(group, term, status, records, total, False, "; ".join(reasons),
                               logs, len(no_id), list(no_id), retry_helps=False)
        return ListOutcome(group, term, status, records, len(records), True, None, logs)

    def award_detail(self, generated_id: str, *,
                     before_call: BeforeCall | None = None) -> DetailOutcome:
        url = settings.AWARD_URL.format(id=quote(generated_id, safe="-_"))
        key = f"usaspending:award:v1:{generated_id}"
        hit = self._cached(key)
        if hit is not None:
            return DetailOutcome("fetched", hit["total_obligation"], hit.get("date_signed"), None,
                                 RequestLog(url, "GET", None, hit["fetched_at"], True, 200))
        if before_call is not None:
            stop = before_call(f"award {generated_id}")
            if stop is not None:
                return DetailOutcome("unavailable", None, None, stop, None)
        r = self.http.get_json_result(url)
        log_ = RequestLog(url, "GET", None, self.now(), False, r.status_code)
        if r.value is None:
            status, reason = failure(r)
            return DetailOutcome(status, None, None, reason, log_)
        data = r.value if isinstance(r.value, dict) else {}
        total = data.get("total_obligation")
        if isinstance(total, bool) or not isinstance(total, (int, float)):
            return DetailOutcome("unavailable", None, data.get("date_signed"),
                                 "no total_obligation in response", log_)
        signed = data.get("date_signed") if isinstance(data.get("date_signed"), str) else None
        if self.cache is not None:
            self.cache.set(key, {"total_obligation": float(total), "date_signed": signed,
                                 "fetched_at": log_.fetched_at}, settings.TTL_DETAIL)
        return DetailOutcome("fetched", float(total), signed, None, log_)
