"""Europe PMC search: return the hitCount for a query, or None if unavailable."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from lstools_common.cache import Cache
from lstools_common.http import HttpClient

log = logging.getLogger(__name__)

REST_BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"
SEARCH_URL = f"{REST_BASE}/search"
ARTICLE_URL = "https://europepmc.org/article/{source}/{id}"
DOI_URL = "https://doi.org/{doi}"


class EuropePMC:
    def __init__(self, http: HttpClient, cache: Cache | None = None) -> None:
        self.http = http
        self.cache = cache

    @staticmethod
    def cache_key(query: str) -> str:
        return f"europepmc:hitCount:{query}"

    def hit_count(self, query: str, *, ttl_seconds: float) -> int | None:
        key = self.cache_key(query)
        if self.cache is not None:
            cached = self.cache.get(key)
            if cached is not None:
                return int(cached)

        data = self.http.get_json(
            SEARCH_URL,
            params={"query": query, "format": "json", "pageSize": 1, "resultType": "idlist"},
        )
        count = _parse_hit_count(data)
        if count is None:
            log.warning("Europe PMC count unavailable for query: %s", query)
            return None
        if self.cache is not None:
            self.cache.set(key, count, ttl_seconds)
        return count

    def fetch_ids(
        self, query: str, *, page_size: int = 1000, max_results: int = 20000
    ) -> IdList | None:
        """All (source, id, pmcid) for a query via cursorMark + resultType=idlist.

        Returns None if any page fails (a partial list is never returned).
        """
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
        data = self.http.get_json(
            SEARCH_URL,
            params={"query": f"EXT_ID:{ext_id} AND SRC:{source}", "format": "json",
                    "resultType": "lite", "pageSize": 1},
        )
        if not isinstance(data, dict):
            return None
        results = (data.get("resultList") or {}).get("result") or []
        return results[0] if results else None

    def full_text_xml(self, pmcid: str) -> str | None:
        return self.http.get_text(f"{REST_BASE}/{pmcid}/fullTextXML")


class PopulationTooLarge(RuntimeError):
    def __init__(self, hit_count: int, limit: int) -> None:
        super().__init__(f"{hit_count} results exceeds the sampling limit of {limit}")
        self.hit_count = hit_count
        self.limit = limit


@dataclass
class IdList:
    hit_count: int
    records: dict[tuple[str, str], str | None]  # (source, id) -> pmcid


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
