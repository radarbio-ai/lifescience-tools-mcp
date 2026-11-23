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
