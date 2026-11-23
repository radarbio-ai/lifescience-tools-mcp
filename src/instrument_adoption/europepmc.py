"""Europe PMC search: return the hitCount for a query, or None if unavailable."""

from __future__ import annotations

import logging

from lstools_common.cache import Cache
from lstools_common.http import HttpClient

log = logging.getLogger(__name__)

SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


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
