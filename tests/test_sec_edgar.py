"""SEC fetcher (company reported results, Part 2): settings, URLs, failures, cache.

Offline: every SEC answer comes from tests/fixtures/sec or a made-up body (sec_fakes).
Fetch outcomes: "fetched" | "unavailable" | "rejected" (local check; no request made).
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from company_results import edgar
from company_results.settings import (
    DEFAULT_SEC_RATE_LIMIT, ENV_SEC_RATE_LIMIT, ENV_SEC_USER_AGENT, MAX_SEC_RATE_LIMIT,
    SEC_MAX_RETRIES,
)
from lstools_common.config import ConfigError
from lstools_common.http import HttpClient

from .sec_fakes import (
    CYTEK_CIK10, CYTEK_EX991_URL, CYTEK_LATEST, DANAHER_CIK10, DANAHER_LATEST, EXHIBIT_BODY,
    SUBMISSIONS, UA, FakeSEC, counting, index_url, make_edgar,
)

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"


def from_env(fake, clock, cache=None):
    return edgar.from_env(cache, transport=httpx.MockTransport(fake), clock=clock,
                          sleep=clock.sleep)


# ---- settings / environment ---------------------------------------------------------------

def test_env_names_and_defaults():
    assert ENV_SEC_USER_AGENT == "SEC_USER_AGENT"
    assert ENV_SEC_RATE_LIMIT == "SEC_RATE_LIMIT"
    assert (DEFAULT_SEC_RATE_LIMIT, MAX_SEC_RATE_LIMIT, SEC_MAX_RETRIES) == (2.0, 10.0, 2)


def test_env_example_lists_sec_vars():
    env_example = (ROOT / ".env.example").read_text("utf-8")
    for var in ("SEC_USER_AGENT", "SEC_RATE_LIMIT"):
        assert f"\n{var}=\n" in env_example, var


@pytest.mark.parametrize("value", [None, "", "   "])
def test_no_user_agent_refuses_with_zero_transport_calls(monkeypatch, clock, value):
    if value is not None:
        monkeypatch.setenv("SEC_USER_AGENT", value)
    # the shared client would fall back to this; it must never reach SEC
    monkeypatch.setenv("LSTOOLS_CONTACT_EMAIL", "fallback.example.invalid")
    built = []
    monkeypatch.setattr(edgar, "HttpClient", lambda *a, **k: built.append(k))
    fake = FakeSEC()
    with pytest.raises(ConfigError, match="SEC_USER_AGENT"):
        from_env(fake, clock)
    assert fake.requests == [] and built == []


def test_user_agent_sent_to_sec(monkeypatch, clock):
    monkeypatch.setenv("SEC_USER_AGENT", UA)
    monkeypatch.setenv("LSTOOLS_CONTACT_EMAIL", "fallback.example.invalid")
    fake = FakeSEC()
    e = from_env(fake, clock)
    e.submissions(CYTEK_CIK10)
    e.index("1831915", CYTEK_LATEST)
    e.document("1831915", CYTEK_LATEST, "d186499dex991.htm")
    assert len(fake.requests) == 3
    assert {r.headers["User-Agent"] for r in fake.requests} == {UA}


def test_rate_default_2_and_retries_2(monkeypatch, clock):
    monkeypatch.setenv("SEC_USER_AGENT", UA)
    e = from_env(FakeSEC(), clock)
    assert e.http.limiter.interval == pytest.approx(0.5)
    assert e.http.max_retries == 2


@pytest.mark.parametrize("value,interval", [("10", 0.1), ("1", 1.0), ("0.5", 2.0)])
def test_rate_up_to_10_accepted(monkeypatch, clock, value, interval):
    monkeypatch.setenv("SEC_USER_AGENT", UA)
    monkeypatch.setenv("SEC_RATE_LIMIT", value)
    assert from_env(FakeSEC(), clock).http.limiter.interval == pytest.approx(interval)


@pytest.mark.parametrize("value", ["10.01", "11", "100"])
def test_rate_above_10_refused(monkeypatch, clock, value):
    monkeypatch.setenv("SEC_USER_AGENT", UA)
    monkeypatch.setenv("SEC_RATE_LIMIT", value)
    fake = FakeSEC()
    with pytest.raises(ConfigError, match="SEC_RATE_LIMIT"):
        from_env(fake, clock)
    assert fake.requests == []


@pytest.mark.parametrize("value", ["fast", "0", "-1"])
def test_rate_non_numeric_or_not_positive_refused(monkeypatch, clock, value):
    monkeypatch.setenv("SEC_USER_AGENT", UA)
    monkeypatch.setenv("SEC_RATE_LIMIT", value)
    with pytest.raises(ConfigError, match="SEC_RATE_LIMIT"):
        from_env(FakeSEC(), clock)


def test_sec_user_agent_not_used_by_other_clients(monkeypatch, clock):
    monkeypatch.setenv("SEC_USER_AGENT", UA)
    seen: list[str] = []

    def answer(request):
        seen.append(request.headers["User-Agent"])
        return httpx.Response(200, json={})

    for client in (HttpClient(transport=httpx.MockTransport(answer), clock=clock,
                              sleep=clock.sleep),
                   HttpClient(rate_per_sec=1.0, transport=httpx.MockTransport(answer),
                              clock=clock, sleep=clock.sleep)):
        client.get_json("https://example.invalid/x")
    assert len(seen) == 2 and all(UA not in s for s in seen)
    # only the company_results package reads the variable
    readers = sorted(str(p.relative_to(SRC)) for p in SRC.rglob("*.py")
                     if "SEC_USER_AGENT" in p.read_text("utf-8"))
    assert readers and all(r.startswith("company_results/") for r in readers), readers


# ---- URLs ---------------------------------------------------------------------------------

def test_submissions_url():
    assert edgar.submissions_url("1831915") == SUBMISSIONS.format(CYTEK_CIK10)
    assert edgar.submissions_url(CYTEK_CIK10) == SUBMISSIONS.format(CYTEK_CIK10)


def test_index_and_document_urls():
    base = "https://www.sec.gov/Archives/edgar/data/1831915/000119312526447300/"
    for cik in ("1831915", CYTEK_CIK10):
        assert edgar.index_url(cik, CYTEK_LATEST) == base + "0001193125-26-447300-index.htm"
        assert edgar.document_url(cik, CYTEK_LATEST, "d186499dex991.htm") == CYTEK_EX991_URL


def test_fetches_and_accept_headers(clock):
    fake = FakeSEC()
    e = make_edgar(fake, clock)
    sub = e.submissions("1831915")
    idx = e.index("1831915", CYTEK_LATEST)
    doc = e.document("1831915", CYTEK_LATEST, "d186499dex991.htm")
    assert fake.urls == [SUBMISSIONS.format(CYTEK_CIK10), index_url("1831915", CYTEK_LATEST),
                         CYTEK_EX991_URL]
    assert (sub.status, idx.status, doc.status) == ("fetched", "fetched", "fetched")
    assert sub.value["name"] == "Cytek Biosciences, Inc."
    assert 'class="tableFile"' in idx.value and doc.value == EXHIBIT_BODY
    assert fake.requests[0].headers["Accept"] == "application/json"
    assert {r.headers["Accept"] for r in fake.requests[1:]} == {"text/html"}


# ---- failures -----------------------------------------------------------------------------

def test_403_stops_all_further_sec_calls(clock):
    fake = FakeSEC({SUBMISSIONS.format(CYTEK_CIK10): httpx.Response(403, text="made-up")})
    e = make_edgar(fake, clock)
    first = e.submissions(CYTEK_CIK10)
    assert first.status == "unavailable" and "SEC refused" in first.reason
    assert e.refused is True and len(fake.requests) == 1  # 403 is never retried
    later = [e.submissions(DANAHER_CIK10), e.index("313616", DANAHER_LATEST),
             e.document("313616", DANAHER_LATEST, "x.htm")]
    assert all(r.status == "unavailable" and "SEC refused" in r.reason for r in later)
    assert len(fake.requests) == 1


def test_404_on_one_document_unavailable_for_it_only(clock):
    fake = FakeSEC({CYTEK_EX991_URL: httpx.Response(404, text="made-up")})
    e = make_edgar(fake, clock)
    missing = e.document("1831915", CYTEK_LATEST, "d186499dex991.htm")
    assert missing.status == "unavailable" and "http 404" in missing.reason
    assert e.refused is False and len(fake.requests) == 1  # not retried
    other = e.document("1831915", CYTEK_LATEST, "other.htm")
    assert other.status == "fetched" and other.value == EXHIBIT_BODY


def test_5xx_retried_twice_unavailable_and_not_cached(clock, memory_cache):
    url = SUBMISSIONS.format(CYTEK_CIK10)
    ok = httpx.Response(200, json={"name": "Cytek Biosciences, Inc.", "filings": {}})
    fake = FakeSEC({url: counting(503, ok, times=3)})
    e = make_edgar(fake, clock, memory_cache)
    first = e.submissions(CYTEK_CIK10)
    assert first.status == "unavailable" and "http 503" in first.reason
    assert len(fake.requests) == 3  # 1 + SEC_MAX_RETRIES
    second = e.submissions(CYTEK_CIK10)  # the failure was not cached: a new request
    assert second.status == "fetched" and len(fake.requests) == 4


def test_success_cached_second_call_no_request(clock, memory_cache):
    fake = FakeSEC()
    e = make_edgar(fake, clock, memory_cache)
    calls = [lambda: e.submissions(CYTEK_CIK10), lambda: e.index("1831915", CYTEK_LATEST),
             lambda: e.document("1831915", CYTEK_LATEST, "d186499dex991.htm")]
    first = [c() for c in calls]
    second = [c() for c in calls]
    assert len(fake.requests) == 3
    assert [r.value for r in second] == [r.value for r in first]
    assert all(r.status == "fetched" for r in second)


@pytest.mark.parametrize("cik", ["", "12-208", "CIK123", "12345678901"])
def test_bad_cik_rejected_without_request(clock, cik):
    fake = FakeSEC()
    e = make_edgar(fake, clock)
    for r in (e.submissions(cik), e.index(cik, CYTEK_LATEST),
              e.document(cik, CYTEK_LATEST, "x.htm")):
        assert r.status == "rejected" and "local check" in r.reason and r.value is None
    assert fake.requests == []


@pytest.mark.parametrize("accession,filename", [
    ("000119312526447300", "x.htm"),          # accession without dashes
    ("0001193125-26-44730", "x.htm"),         # wrong length
    (CYTEK_LATEST, "../x.htm"), (CYTEK_LATEST, "sub/x.htm"), (CYTEK_LATEST, ""),
])
def test_bad_accession_or_filename_rejected_without_request(clock, accession, filename):
    fake = FakeSEC()
    e = make_edgar(fake, clock)
    r = e.document("1831915", accession, filename)
    assert r.status == "rejected" and "local check" in r.reason
    if filename == "x.htm":
        assert e.index("1831915", accession).status == "rejected"
    assert fake.requests == []


# ---- time-limit hook (Part 4): before_call, asked before each SEC request ----------------------

def _edgar_with(fake, clock, before_call, cache=None):
    from .conftest import make_http
    http = make_http(fake, clock, rate_per_sec=2.0, max_retries=2, user_agent=UA)
    return edgar.Edgar(http, cache, before_call=before_call)


def test_before_call_reason_means_unavailable_and_no_request(clock):
    fake = FakeSEC()
    asked = []
    e = _edgar_with(fake, clock, lambda what: asked.append(what) or "not attempted: test stop")
    r = e.submissions(CYTEK_CIK10)
    assert (r.status, r.value, r.reason) == ("unavailable", None, "not attempted: test stop")
    assert fake.requests == [] and asked == [SUBMISSIONS.format(CYTEK_CIK10)]
    assert e.refused is False


def test_before_call_none_goes_ahead_once_per_request(clock):
    fake = FakeSEC()
    asked = []
    e = _edgar_with(fake, clock, lambda what: asked.append(what) or None)
    assert e.submissions(CYTEK_CIK10).status == "fetched"
    assert e.index("1831915", CYTEK_LATEST).status == "fetched"
    assert asked == fake.urls and len(asked) == 2


def test_before_call_not_asked_for_a_cache_hit(clock, memory_cache):
    make_edgar(FakeSEC(), clock, memory_cache).submissions(CYTEK_CIK10)
    asked = []
    fake = FakeSEC()
    e = _edgar_with(fake, clock, lambda what: asked.append(what) or "stop", memory_cache)
    r = e.submissions(CYTEK_CIK10)
    assert r.status == "fetched" and r.from_cache and asked == [] and fake.requests == []


def test_before_call_not_asked_after_sec_refused(clock):
    fake = FakeSEC({SUBMISSIONS.format(CYTEK_CIK10): httpx.Response(403, text="made-up")})
    asked = []
    e = _edgar_with(fake, clock, lambda what: asked.append(what) or None)
    e.submissions(CYTEK_CIK10)
    r = e.index("1831915", CYTEK_LATEST)
    assert r.reason == edgar.REFUSED_EARLIER and len(asked) == 1


def test_before_call_not_asked_for_a_rejected_request(clock):
    asked = []
    e = _edgar_with(FakeSEC(), clock, lambda what: asked.append(what) or None)
    assert e.submissions("CIK123").status == "rejected" and asked == []


def test_edgar_without_before_call_unchanged(clock):
    fake = FakeSEC()
    e = edgar.Edgar(make_edgar(fake, clock).http)
    assert e.submissions(CYTEK_CIK10).status == "fetched"
