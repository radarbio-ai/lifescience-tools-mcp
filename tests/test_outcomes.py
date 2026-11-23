"""Three outcomes for a count, local query check, provenance on counts."""

import datetime as dt
import json

import httpx
import pytest

from instrument_adoption.counts import count_adoption
from instrument_adoption.europepmc import (
    METHOD_VERSION, QUERY_CHAR_LIMIT, SEARCH_URL, EuropePMC, check_query,
)
from instrument_adoption.registry import Product

from .conftest import FakeEuropePMC, make_http

T0 = dt.datetime(2026, 11, 23, 10, 15, 0, tzinfo=dt.timezone.utc)


def epmc_for(count_for, cache=None, clock=lambda: T0, **kw):
    fake = FakeEuropePMC(count_for)
    return EuropePMC(make_http(fake, **kw), cache, clock=clock), fake


# ---- controls asked for --------------------------------------------------------

def test_control_unclosed_quote_is_rejected_locally_and_not_sent():
    epmc, fake = epmc_for(lambda q: 5683)
    o = epmc.count('METHODS:"Cytek Aurora AND NOT SRC:PPR', ttl_seconds=1)
    assert o.status == "rejected" and o.count is None
    assert o.reason == "rejected (local check): unclosed double quote"
    assert fake.queries == []  # never sent
    assert o.fetched_at is None


def test_control_errcode_inside_200_is_rejected_with_its_message():
    body = {"errCode": 404, "errMsg": "No search criteria provided."}
    epmc, _ = epmc_for(lambda q: httpx.Response(200, json=body))
    o = epmc.count("Q", ttl_seconds=1)
    assert o.status == "rejected" and o.count is None
    assert o.reason == "rejected by Europe PMC: No search criteria provided. (errCode 404)"
    assert epmc.hit_count("Q", ttl_seconds=1) is None


def test_control_timeout_is_unavailable_with_reason_never_zero():
    def handler(request):
        raise httpx.ReadTimeout("slow")
    epmc = EuropePMC(make_http(handler, max_retries=1), clock=lambda: T0)
    o = epmc.count("Q", ttl_seconds=1)
    assert o.status == "unavailable" and o.count is None and o.count != 0
    assert o.reason == "timeout"
    assert not o.nothing_found


# ---- the three outcomes ---------------------------------------------------------

def test_zero_is_counted_nothing_found():
    epmc, _ = epmc_for(lambda q: 0)
    o = epmc.count("Q", ttl_seconds=1)
    assert (o.status, o.count, o.nothing_found, o.reason) == ("counted", 0, True, None)


def test_http_500_is_unavailable():
    epmc, _ = epmc_for(lambda q: httpx.Response(500), max_retries=0)
    o = epmc.count("Q", ttl_seconds=1)
    assert (o.status, o.reason) == ("unavailable", "http 500")


def test_5xx_with_errcode_body_is_still_unavailable():
    epmc, _ = epmc_for(lambda q: httpx.Response(503, json={"errCode": 503, "errMsg": "down"}),
                       max_retries=0)
    assert epmc.count("Q", ttl_seconds=1).status == "unavailable"


def test_4xx_with_errmsg_is_rejected():
    epmc, _ = epmc_for(lambda q: httpx.Response(400, json={"errCode": 400, "errMsg": "bad"}))
    o = epmc.count("Q", ttl_seconds=1)
    assert o.status == "rejected" and "bad" in o.reason


def test_4xx_without_errmsg_is_unavailable():
    epmc, _ = epmc_for(lambda q: httpx.Response(404, text="not found"))
    assert epmc.count("Q", ttl_seconds=1).status == "unavailable"


def test_missing_hitcount_is_unavailable():
    epmc, _ = epmc_for(lambda q: httpx.Response(200, json={"resultList": {}}))
    o = epmc.count("Q", ttl_seconds=1)
    assert (o.status, o.reason) == ("unavailable", "no hitCount in response")


def test_rejected_and_unavailable_are_not_cached(memory_cache):
    state = {"resp": httpx.Response(200, json={"errCode": 1, "errMsg": "x"})}
    epmc, fake = epmc_for(lambda q: state["resp"], cache=memory_cache)
    assert epmc.count("Q", ttl_seconds=100).status == "rejected"
    state["resp"] = 4
    assert epmc.count("Q", ttl_seconds=100).count == 4
    assert len(fake.queries) == 2


# ---- local check ------------------------------------------------------------------

@pytest.mark.parametrize("query, problem", [
    ('METHODS:"Cytek Aurora" AND NOT SRC:PPR', None),
    ('(METHODS:"Cytek Aurora" OR (METHODS:"Aurora" AND METHODS:"Cytek")) AND NOT SRC:PPR', None),
    ('METHODS:"a (b" AND X', None),                       # bracket inside quotes is text
    ('METHODS:"say \\"hi\\"" AND X', None),               # escaped quotes
    ('METHODS:"Cytek Aurora', "unclosed double quote"),
    ('(METHODS:"x" OR METHODS:"y"', "unbalanced brackets: 1 '(' not closed"),
    ('METHODS:"x")', "unbalanced brackets: ')' without a matching '('"),
    ("   ", "query is empty"),
])
def test_check_query(query, problem):
    assert check_query(query) == problem


def test_length_limit():
    assert check_query("a" * QUERY_CHAR_LIMIT) is None
    assert check_query("a" * (QUERY_CHAR_LIMIT + 1)) == "query is 1501 characters; the limit is 1500"


def test_existing_query_strings_pass_the_check(aurora):
    from instrument_adoption import queries
    c = queries.build_clauses(aurora)
    for q in (queries.for_year(c.strict, 2023), queries.for_year(c.broad, 2023),
              queries.with_years(queries.broad_only_clause(c), None),
              queries.with_years(c.broad, [2015, 2016])):
        assert check_query(q) is None


# ---- fetched_at and the cache ------------------------------------------------------

def test_fetched_at_is_utc_and_kept_from_cache(memory_cache):
    times = iter([T0, T0 + dt.timedelta(hours=5)])
    epmc, fake = epmc_for(lambda q: 7, cache=memory_cache, clock=lambda: next(times))
    first = epmc.count("Q", ttl_seconds=100)
    again = epmc.count("Q", ttl_seconds=100)
    assert first.fetched_at == again.fetched_at == "2026-11-23T10:15:00Z"
    assert not first.from_cache and again.from_cache
    assert len(fake.queries) == 1


def test_old_bare_int_cache_entries_are_refetched(memory_cache):
    memory_cache.set(EuropePMC.cache_key("Q"), 3, 100)  # format before fetched_at
    epmc, fake = epmc_for(lambda q: 9, cache=memory_cache)
    o = epmc.count("Q", ttl_seconds=100)
    assert o.count == 9 and o.fetched_at == "2026-11-23T10:15:00Z" and len(fake.queries) == 1


# ---- provenance on every count result ------------------------------------------------

def test_count_result_carries_provenance_and_exact_queries():
    p = Product(name="Aurora", company="Cytek Biosciences", variants=("Cytek Aurora",),
                ambiguous=True, must_appear_with=("Cytek",), launch_year=2017, row_number=3,
                checked_by="SP", as_of_date="2026-11-20")
    epmc, fake = epmc_for(lambda q: 2)
    res = count_adoption(p, epmc, today=lambda: dt.date(2026, 11, 23),
                         start_year=2023, end_year=2023)
    prov = res.provenance
    assert prov["method_version"] == METHOD_VERSION == "1.1"
    assert prov["source"] == "Europe PMC" and prov["endpoint"] == SEARCH_URL
    assert {k: prov["registry"][k] for k in ("row", "checked_by", "as_of_date")} == {
        "row": 3, "checked_by": "SP", "as_of_date": "2026-11-20"}
    # hand-built Product (not from a Registry file): says so instead of guessing a file
    assert prov["registry"]["file"] is None
    assert prov["registry"]["label"].startswith("Registry not recorded")
    assert prov["run_started_at"] == "2026-11-23T10:15:00Z"
    y = res.years[0]
    assert [y.outcomes[k]["query"] for k in ("strict", "broad", "baseline")] == fake.queries
    assert all(o["fetched_at"] == "2026-11-23T10:15:00Z" and o["status"] == "counted"
               for o in y.outcomes.values())
    json.dumps(res.to_dict())


def test_count_result_notes_say_rejected_vs_unavailable(aurora):
    def count_for(q):
        if q.startswith('METHODS:"flow'):
            return httpx.Response(200, json={"errCode": 1, "errMsg": "nope"})
        if "AND METHODS:\"Cytek\")" in q:  # BROAD only (STRICT also starts with "(" in 1.1)
            return httpx.Response(500)
        return 0
    epmc, _ = epmc_for(count_for, max_retries=0)
    res = count_adoption(aurora, epmc, today=lambda: dt.date(2026, 11, 23),
                         start_year=2023, end_year=2023)
    y = res.years[0]
    assert (y.strict, y.broad, y.baseline) == (0, None, None)
    assert y.outcomes["strict"]["status"] == "counted"
    assert y.outcomes["broad"]["status"] == "unavailable"
    assert y.outcomes["baseline"]["status"] == "rejected"
    assert "2023 broad: unavailable (http 500)" in res.notes
    assert any(n.startswith("2023 baseline: rejected (rejected by Europe PMC: nope") for n in res.notes)
