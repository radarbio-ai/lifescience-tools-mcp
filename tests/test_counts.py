import datetime as dt

import httpx
import pytest

from instrument_adoption.counts import count_adoption, is_partial, year_range
from instrument_adoption.europepmc import SEARCH_URL, EuropePMC
from instrument_adoption.registry import Product

from .conftest import FakeEuropePMC, make_http

TODAY = dt.date(2026, 11, 22)


def fixed(day=TODAY):
    return lambda: day


def epmc_with(count_for, cache=None, **http_kwargs):
    fake = FakeEuropePMC(count_for)
    return EuropePMC(make_http(fake, **http_kwargs), cache), fake


# ---- year range ------------------------------------------------------------

@pytest.mark.parametrize("launch, expected_start", [
    (None, 2015), (2010, 2015), (2018, 2015), (2019, 2016), (2026, 2023), (2030, 2026),
])
def test_year_range(launch, expected_start):
    r = year_range(launch, 2026)
    assert (r.start, r[-1]) == (expected_start, 2026)


# ---- partial ---------------------------------------------------------------

def test_partial_current_year_always():
    assert is_partial(2026, dt.date(2026, 12, 31), (7, 1))


def test_partial_previous_year_until_cutoff():
    assert is_partial(2025, dt.date(2026, 6, 30), (7, 1))
    assert not is_partial(2025, dt.date(2026, 7, 1), (7, 1))
    assert not is_partial(2024, dt.date(2026, 1, 1), (7, 1))


def test_partial_cutoff_configurable_via_env(monkeypatch, aurora):
    monkeypatch.setenv("INSTRUMENT_PARTIAL_CUTOFF", "12-31")
    epmc, _ = epmc_with(lambda q: 1)
    res = count_adoption(aurora, epmc, today=fixed())
    partial_years = [y.year for y in res.years if y.partial]
    assert partial_years == [2025, 2026]


def test_partial_labels_in_result(aurora):
    epmc, _ = epmc_with(lambda q: 1)
    res = count_adoption(aurora, epmc, today=fixed())  # 22 Nov 2026
    assert [y.year for y in res.years if y.partial] == [2026]
    res = count_adoption(aurora, epmc, today=fixed(dt.date(2026, 3, 1)))
    assert [y.year for y in res.years if y.partial] == [2025, 2026]


# ---- counting ----------------------------------------------------------------

def test_aurora_queries_sent_and_counts_separate(aurora):
    def count_for(q):
        if q.startswith('METHODS:"flow cytometry"'):
            return 1000
        if "Cytek\" AND" in q or "AND METHODS:\"Cytek\")" in q:
            return 50   # broad
        return 30       # strict

    epmc, fake = epmc_with(count_for)
    res = count_adoption(aurora, epmc, today=fixed(), start_year=2023, end_year=2023)
    assert fake.queries == [
        '(METHODS:"Cytek Aurora" OR METHODS:"Cytek™ Aurora" OR METHODS:"Cytek® Aurora")'
        " AND PUB_YEAR:2023 AND NOT SRC:PPR",
        '(METHODS:"Cytek Aurora" OR METHODS:"Cytek™ Aurora" OR METHODS:"Cytek® Aurora"'
        ' OR (METHODS:"Aurora" AND METHODS:"Cytek")) AND PUB_YEAR:2023 AND NOT SRC:PPR',
        'METHODS:"flow cytometry" AND PUB_YEAR:2023 AND NOT SRC:PPR',
    ]
    y = res.years[0]
    assert (y.strict, y.broad, y.baseline) == (30, 50, 1000)
    assert res.strict_equals_broad is False


def test_request_params_sent_to_europe_pmc():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url).split("?")[0]
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json={"hitCount": 3})

    epmc = EuropePMC(make_http(handler))
    assert epmc.hit_count("Q", ttl_seconds=1) == 3
    assert seen["url"] == SEARCH_URL
    assert seen["params"]["format"] == "json"
    assert seen["params"]["query"] == "Q"


def test_non_ambiguous_sends_one_product_query_per_year():
    p = Product(name="Attune NxT", company="Thermo Fisher Scientific", launch_year=2015)
    epmc, fake = epmc_with(lambda q: 5)
    res = count_adoption(p, epmc, today=fixed(), start_year=2020, end_year=2021)
    assert res.strict_equals_broad
    assert any("same query" in n for n in res.notes)
    assert len(fake.queries) == 4  # (strict + baseline) x 2 years
    assert all(y.strict == y.broad == 5 for y in res.years)


def test_baseline_term_configurable(aurora):
    epmc, fake = epmc_with(lambda q: 1)
    count_adoption(aurora, epmc, baseline_term="mass cytometry",
                   today=fixed(), start_year=2023, end_year=2023)
    assert fake.queries[-1] == 'METHODS:"mass cytometry" AND PUB_YEAR:2023 AND NOT SRC:PPR'


def test_baseline_term_from_env(monkeypatch, aurora):
    monkeypatch.setenv("INSTRUMENT_BASELINE_TERM", "imaging flow cytometry")
    epmc, fake = epmc_with(lambda q: 1)
    res = count_adoption(aurora, epmc, today=fixed(), start_year=2023, end_year=2023)
    assert res.baseline_term == "imaging flow cytometry"


def test_failure_is_none_never_zero(aurora):
    def count_for(q):
        if 'Cytek® Aurora") AND' in q:  # strict only (BROAD has more after the ® form)
            return httpx.Response(503)
        return 0

    epmc, _ = epmc_with(count_for, max_retries=1)
    y = count_adoption(aurora, epmc, today=fixed(), start_year=2023, end_year=2023).years[0]
    assert y.strict is None
    assert y.broad == 0 and y.baseline == 0


def test_missing_hitcount_is_none():
    epmc, _ = epmc_with(lambda q: httpx.Response(200, json={"resultList": {}}))
    assert epmc.hit_count("Q", ttl_seconds=1) is None


def test_failures_are_not_cached(memory_cache):
    state = {"fail": True}

    def count_for(q):
        return httpx.Response(500) if state["fail"] else 9

    epmc, fake = epmc_with(count_for, cache=memory_cache, max_retries=0)
    assert epmc.hit_count("Q", ttl_seconds=100) is None
    state["fail"] = False
    assert epmc.hit_count("Q", ttl_seconds=100) == 9
    assert epmc.hit_count("Q", ttl_seconds=100) == 9
    assert len(fake.queries) == 2  # third call served from cache


def test_baseline_shared_across_products_via_cache(memory_cache, aurora):
    other = Product(name="ID7000", company="Sony Biotechnology")
    epmc, fake = epmc_with(lambda q: 1, cache=memory_cache)
    count_adoption(aurora, epmc, today=fixed(), start_year=2023, end_year=2023)
    count_adoption(other, epmc, today=fixed(), start_year=2023, end_year=2023)
    baseline_calls = [q for q in fake.queries if "flow cytometry" in q]
    assert len(baseline_calls) == 1


# ---- pre-launch ------------------------------------------------------------

def test_pre_launch_hits_flagged(aurora):  # launch 2017 -> range starts 2015
    epmc, _ = epmc_with(lambda q: 2 if "PUB_YEAR:2015" in q else 0)
    res = count_adoption(aurora, epmc, today=fixed())
    assert res.years[0].year == 2015
    assert res.pre_launch_hits
    assert res.pre_launch_years == [2015]


def test_no_pre_launch_hits_when_zero(aurora):
    epmc, _ = epmc_with(lambda q: 0 if any(f"PUB_YEAR:{y}" in q for y in (2015, 2016)) else 4)
    res = count_adoption(aurora, epmc, today=fixed())
    assert not res.pre_launch_hits


def test_pre_launch_check_skipped_without_launch_year():
    p = Product(name="CytoFLEX", company="Beckman Coulter")
    epmc, _ = epmc_with(lambda q: 7)
    res = count_adoption(p, epmc, today=fixed())
    assert res.years[0].year == 2015
    assert not res.pre_launch_hits
    assert any("pre-launch check skipped" in n for n in res.notes)


def test_to_dict_is_json_ready(aurora):
    import json

    epmc, _ = epmc_with(lambda q: 1)
    d = count_adoption(aurora, epmc, today=fixed(), start_year=2023, end_year=2023).to_dict()
    json.dumps(d)
    assert d["years"][0]["year"] == 2023
