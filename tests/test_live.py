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


# SEC needs a real contact in the User-Agent, which must not be written into the repo. conftest
# clears SEC_USER_AGENT for every test, so the live test reads its own variable (decision 11).
LIVE_SEC_UA = "LSTOOLS_LIVE_SEC_USER_AGENT"


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("LSTOOLS_LIVE_TESTS") != "1"
                    or not os.environ.get(LIVE_SEC_UA, "").strip(),
                    reason=f"set LSTOOLS_LIVE_TESTS=1 and {LIVE_SEC_UA} to hit SEC")
def test_live_sec_cytek_submissions(monkeypatch):
    """One SEC request: Cytek's filing list (no index or exhibit)."""
    from company_results import edgar
    from company_results.filings import earnings_filings
    from company_results.settings import ENV_SEC_USER_AGENT

    monkeypatch.setenv(ENV_SEC_USER_AGENT, os.environ[LIVE_SEC_UA])
    e = edgar.from_env()
    r = e.submissions("1831915")
    assert r.status == "fetched", r.reason
    assert r.value["name"] == "Cytek Biosciences, Inc."
    chosen = earnings_filings(r.value)
    assert len(chosen) == 4
    assert all(f.form == "8-K" and "2.02" in f.items for f in chosen)
