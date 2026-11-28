"""The USAspending fetcher: exact request bodies, paging, outcomes, cache. Offline."""

import datetime as dt

import httpx
import pytest

from lstools_common.cache import Cache
from price_evidence import settings
from price_evidence.usaspending import USAspending, cache_key

from .conftest import FakeClock, FakeUSAspending, detail_body, make_http, search_row

NOW = dt.datetime(2026, 11, 27, 10, 0, tzinfo=dt.timezone.utc)
START, END = "2018-10-01", "2026-11-27"
TIME = [{"start_date": START, "end_date": END, "date_type": "date_signed"}]


def fetcher(fake, *, cache=None, retries=0):
    return USAspending(make_http(fake, FakeClock(), max_retries=retries),
                       Cache(None) if cache is None else cache, clock=lambda: NOW)


def aurora(n=1, prefix="A"):
    return [search_row(f"{prefix}{i:04d}", "CYTEK AURORA 5 LASER FLOW CYTOMETER") for i in range(n)]


def search(f, term="Cytek Aurora", group="contracts", **kw):
    return f.search(term, group, start=START, end=END, **kw)


def test_search_body_is_exact():
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(1)}})
    out = search(fetcher(fake))
    method, path, body = fake.requests[0]
    assert method == "POST" and path == "/api/v2/search/spending_by_award/"
    assert body == {
        "filters": {"description": "Cytek Aurora", "award_type_codes": ["A", "B", "C", "D"],
                    "time_period": TIME},
        "fields": settings.SEARCH_FIELDS, "limit": 100, "page": 1, "sort": "Award ID",
        "order": "asc", "subawards": False}
    assert out.status == "found" and len(out.records) == 1 and out.complete
    assert out.requests[0].body == body and out.requests[0].http_status == 200
    assert out.requests[0].fetched_at == "2026-11-27T10:00:00Z"
    assert out.requests[0].from_cache is False


def test_grants_use_grant_codes_only():
    fake = FakeUSAspending()
    search(fetcher(fake), group="grants")
    assert fake.requests[0][2]["filters"]["award_type_codes"] == ["02", "03", "04", "05",
                                                                  "F001", "F002"]


def test_only_known_groups_one_per_call():
    with pytest.raises(ValueError, match="idvs"):
        search(fetcher(FakeUSAspending()), group="idvs")


def test_count_body_and_result():
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(2),
                                             "grants": [search_row("G1", "CYTEK AURORA", grant=True)]}})
    c = fetcher(fake).count("Cytek Aurora", start=START, end=END)
    assert c.status == "counted"
    assert c.counts["contracts"] == 2 and c.counts["grants"] == 1 and c.counts["idvs"] == 0
    method, path, body = fake.requests[0]
    assert method == "POST" and path == "/api/v2/search/spending_by_award_count/"
    assert body == {"filters": {"description": "Cytek Aurora", "time_period": TIME},
                    "subawards": False}


def test_pages_until_has_next_is_false():
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(250)}})
    out = search(fetcher(fake))
    assert len(out.records) == 250 and out.complete and out.api_total == 250
    assert [b["page"] for _, _, b in fake.requests] == [1, 2, 3]


def test_page_cap_gives_incomplete_and_no_records():
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(250)}})
    out = search(fetcher(fake), page_cap=2)
    assert out.status == "found" and out.records is None and out.complete is False
    assert "page cap" in out.reason


def test_failure_on_page_two_gives_unavailable_and_no_records():
    def override(request, body):
        if body and body.get("page") == 2:
            return httpx.Response(500)
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(150)}}, override=override)
    out = search(fetcher(fake))
    assert out.status == "unavailable" and out.records is None and out.complete is False
    assert out.reason.startswith("http 500")


def test_422_is_rejected_with_the_message():
    msg = "'award_type_codes' must only contain types from one group."
    fake = FakeUSAspending(override=lambda r, b: httpx.Response(422, json={"message": msg}))
    out = search(fetcher(fake))
    assert out.status == "rejected" and out.records is None
    assert out.reason == f"rejected by USAspending (422): {msg}"


def test_400_detail_is_rejected_with_the_message():
    msg = "Field 'filters|award_type_codes' is outside valid values"
    fake = FakeUSAspending(override=lambda r, b: httpx.Response(400, json={"detail": msg}))
    out = search(fetcher(fake))
    assert out.status == "rejected" and out.reason == f"rejected by USAspending (400): {msg}"


def test_503_is_retried_then_unavailable():
    fake = FakeUSAspending(override=lambda r, b: httpx.Response(503))
    out = search(fetcher(fake, retries=2))
    assert out.status == "unavailable" and out.records is None
    assert out.reason == "http 503 after 3 attempts (body empty)"
    assert len(fake.requests) == 3


def test_503_then_ok_is_found():
    seen = []

    def override(request, body):
        seen.append(1)
        if len(seen) == 1:
            return httpx.Response(503)
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(1)}}, override=override)
    assert search(fetcher(fake, retries=1)).status == "found"


def test_timeout_is_unavailable():
    def override(request, body):
        raise httpx.ReadTimeout("slow", request=request)
    out = search(fetcher(FakeUSAspending(override=override)))
    assert out.status == "unavailable" and out.reason.startswith("timeout")


def test_unexpected_shape_is_unavailable():
    fake = FakeUSAspending(override=lambda r, b: httpx.Response(200, json={"oops": 1}))
    out = search(fetcher(fake))
    assert out.status == "unavailable" and out.reason == "unexpected response shape"


def test_zorblax_raw_term_is_nothing_found():
    fake = FakeUSAspending()
    out = search(fetcher(fake), term="Zorblax")
    assert out.status == "nothing_found" and out.records == [] and out.complete
    c = fetcher(fake).count("Zorblax", start=START, end=END)
    assert c.status == "counted" and all(v == 0 for v in c.counts.values())


def test_second_search_comes_from_the_cache():
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(150)}})
    f = fetcher(fake, cache=Cache(None))
    first = search(f)
    n = len(fake.requests)
    again = search(f)
    assert len(fake.requests) == n
    assert again.records == first.records and again.status == "found"
    assert again.requests and all(r.from_cache for r in again.requests)
    assert again.requests[0].fetched_at == first.requests[0].fetched_at


def test_failures_are_not_cached():
    calls = []

    def override(request, body):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(500)
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(1)}}, override=override)
    f = fetcher(fake, cache=Cache(None))
    assert search(f).status == "unavailable"
    assert search(f).status == "found"


def test_incomplete_lists_are_not_cached():
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(250)}})
    f = fetcher(fake, cache=Cache(None))
    search(f, page_cap=2)
    n = len(fake.requests)
    search(f, page_cap=2)
    assert len(fake.requests) > n


def test_cache_key_depends_on_the_body_not_key_order():
    a = {"filters": {"description": "X", "time_period": [{"end_date": "2026-11-27"}]}}
    b = {"filters": {"time_period": [{"end_date": "2026-11-27"}], "description": "X"}}
    c = {"filters": {"description": "X", "time_period": [{"end_date": "2026-11-28"}]}}
    assert cache_key("awards", a) == cache_key("awards", b) != cache_key("awards", c)
    assert cache_key("awards", a).startswith("usaspending:awards:v1:")


def test_count_and_fetched_mismatch_is_incomplete_but_listed():
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(3)}})
    out = search(fetcher(fake), expected_total=5)
    assert out.status == "found" and len(out.records) == 3 and out.complete is False
    assert out.reason == ("count 5 vs fetched 3 (USAspending's count and its search disagree; "
                          "calling again will not help)")


def test_grants_group_is_usaspendings_full_grants_group():
    # measured from GET /api/v2/references/award_types/ on 2026-11-28
    assert settings.GROUPS["grants"] == ("02", "03", "04", "05", "F001", "F002")
    body = fetcher(FakeUSAspending()).search_body("Cytek Aurora", "grants", start=START, end=END)
    assert body["filters"]["award_type_codes"] == ["02", "03", "04", "05", "F001", "F002"]
    assert settings.GROUPS["contracts"] == ("A", "B", "C", "D")


def test_fake_accepts_any_codes_of_one_group_and_rejects_mixed_groups():
    fake = FakeUSAspending({"X": {"grants": [search_row("G1", "X", grant=True)]}})
    http = make_http(fake, FakeClock(), max_retries=0)
    url = settings.SEARCH_URL
    base = {"filters": {"description": "X"}, "fields": [], "limit": 100, "page": 1}
    for codes, status in ((["F001"], 200), (["02", "03", "04", "05", "F001", "F002"], 200),
                          (["A", "B", "C", "D"], 200), (["A", "02"], 422), (["04", "07"], 422)):
        body = {**base, "filters": {**base["filters"], "award_type_codes": codes}}
        r = http.post_json_result(url, body)
        assert r.status_code == status, codes


def test_count_18_search_10_is_not_cached():
    # Cytek Aurora grants, 27 Nov: the count said 18, the search returned 10 (one page).
    fake = FakeUSAspending({"Cytek Aurora": {"grants": aurora(10, prefix="S10OD")}})
    f = fetcher(fake, cache=Cache(None))
    first = search(f, group="grants", expected_total=18)
    assert first.complete is False and len(first.records) == 10
    assert first.reason.startswith("count 18 vs fetched 10")
    assert "calling again will not help" in first.reason
    assert first.retry_helps is False
    n = len(fake.requests)
    again = search(f, group="grants", expected_total=18)
    assert len(fake.requests) > n                       # not served from the cache
    assert not any(r.from_cache for r in again.requests)


def test_a_cached_list_that_no_longer_matches_the_count_is_not_used():
    # a list cached without a count (or by price 1.0) is fetched again when it disagrees
    fake = FakeUSAspending({"Cytek Aurora": {"grants": aurora(10, prefix="S10OD")}})
    f = fetcher(fake, cache=Cache(None))
    search(f, group="grants")                           # cached: 10 rows, no count to compare
    n = len(fake.requests)
    out = search(f, group="grants", expected_total=18)
    assert len(fake.requests) > n
    assert out.complete is False and out.reason.startswith("count 18 vs fetched 10")


def test_rows_without_generated_internal_id_are_counted_not_dropped_silently():
    rows = aurora(3)
    rows[1] = {**rows[1], "generated_internal_id": None}
    f = fetcher(FakeUSAspending({"Cytek Aurora": {"contracts": rows}}), cache=Cache(None))
    out = search(f, expected_total=3)
    assert [r["Award ID"] for r in out.records] == ["A0000", "A0002"]
    assert out.rows_without_id == 1 and out.rows_without_id_award_ids == ["A0001"]
    assert out.complete is False and "1 row(s) without generated_internal_id" in out.reason


def test_rows_without_id_make_the_list_uncacheable():
    rows = aurora(2)
    rows[0] = {**rows[0], "generated_internal_id": None}
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": rows}})
    f = fetcher(fake, cache=Cache(None))
    search(f)
    n = len(fake.requests)
    search(f)
    assert len(fake.requests) > n


def test_duplicate_rows_are_merged():
    rows = aurora(2) + aurora(1)  # A0000 twice
    out = search(fetcher(FakeUSAspending({"Cytek Aurora": {"contracts": rows}})))
    assert [r["Award ID"] for r in out.records] == ["A0000", "A0001"]


def test_before_call_can_stop_the_request():
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": aurora(1)}})
    out = search(fetcher(fake), before_call=lambda what: "not attempted: time limit of 5 s reached")
    assert out.status == "unavailable" and out.records is None
    assert out.reason == "not attempted: time limit of 5 s reached"
    assert fake.requests == []


def test_award_detail_fetched_and_cached():
    gid = "CONT_AWD_1333ND19PNB640793_1341_-NONE-_-NONE-"
    fake = FakeUSAspending(details={gid: detail_body(gid, 207500.0, signed="2019-09-20",
                                                     options=589000.0)})
    f = fetcher(fake, cache=Cache(None))
    d = f.award_detail(gid)
    assert d.status == "fetched" and d.total_obligation == 207500.0
    assert d.date_signed == "2019-09-20"
    assert fake.requests[0][:2] == ("GET", f"/api/v2/awards/{gid}/")
    again = f.award_detail(gid)
    assert len(fake.requests) == 1 and again.request.from_cache is True
    assert again.total_obligation == 207500.0


def test_award_detail_without_total_is_unavailable():
    gid = "CONT_AWD_X_1_-NONE-_-NONE-"
    fake = FakeUSAspending(details={gid: detail_body(gid, None)})
    d = fetcher(fake).award_detail(gid)
    assert d.status == "unavailable" and d.total_obligation is None
    assert d.reason == "no total_obligation in response"


def test_award_detail_404_is_rejected():
    d = fetcher(FakeUSAspending()).award_detail("CONT_AWD_NOPE")
    assert d.status == "rejected" and d.reason == "rejected by USAspending (404): No award found"
