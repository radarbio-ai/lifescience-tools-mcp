"""Single live smoke test. Skipped unless LSTOOLS_LIVE_TESTS=1."""

import os

import pytest

from instrument_adoption.europepmc import EuropePMC
from instrument_adoption.queries import baseline_clause, for_year
from lstools_common.http import HttpClient


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("LSTOOLS_LIVE_TESTS") != "1",
                    reason="set LSTOOLS_LIVE_TESTS=1 to hit Europe PMC")
def test_live_baseline_count_positive():
    with HttpClient() as http:
        count = EuropePMC(http).hit_count(
            for_year(baseline_clause("flow cytometry"), 2023), ttl_seconds=1
        )
    assert count is not None and count > 0


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("LSTOOLS_LIVE_TESTS") != "1",
                    reason="set LSTOOLS_LIVE_TESTS=1 to hit USAspending")
def test_live_usaspending_cytek_aurora_contracts_found():
    import datetime as dt

    from price_evidence.usaspending import USAspending

    calls = []
    with HttpClient(rate_per_sec=1.0) as http:
        out = USAspending(http).search(
            "Cytek Aurora", "contracts", start="2018-10-01", end=dt.date.today().isoformat(),
            before_call=lambda what: calls.append(what) or None)
    assert out.status == "found" and out.complete
    assert len(out.records) >= 80
    assert all(r.get("generated_internal_id") for r in out.records)
    assert len(calls) <= 2
