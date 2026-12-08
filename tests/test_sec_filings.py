"""Choice of earnings filings and exhibit (company reported results, Part 2).

Rules (decided 2026-12-08): Form 8-K (never 8-K/A) whose submissions "items" lists 2.02; the 4
most recent by acceptanceDateTime, kept as filed (no skip rule); filings.recent only. Exhibit
EX-99.1 from the filing index, linked under this filing's own folder. SEC "name" compared
exactly with the row's "SEC filer name" ("" and None: no check); a mismatch is a warning.
"Filer covers this business from" is carried on the result, nothing more.
Company outcome: "found" | "nothing_found" | "unavailable" | "rejected".
"""

from __future__ import annotations

import json

import httpx
import pytest

from company_results.filings import (
    earnings_filings, fetch_company_filings, filer_name_warning, find_ex991,
)
from company_results.settings import FILINGS_PER_COMPANY

from .company_fakes import WATERS_FILINGS, filer_mismatch, filer_no_name, waters_submissions
from .sec_fakes import (
    BIORAD_LATEST, CYTEK_EX991_URL, CYTEK_FOUR, CYTEK_JAN, CYTEK_LATEST, DANAHER_FOUR,
    DANAHER_JAN, DANAHER_LATEST, EXHIBIT_BODY, FIXTURES, SUBMISSIONS, FakeSEC, beckman, cytek,
    eight_k, index_url, made_up_ex991_url, make_edgar, submissions_json, synthetic_index,
)


def fixture_json(cik10: str) -> dict:
    return json.loads((FIXTURES / f"submissions_CIK{cik10}.json").read_text("utf-8"))


def fixture_index(accession: str) -> str:
    return (FIXTURES / f"index_{accession}.htm").read_text("utf-8")


# ---- choice of filings (pure, from saved submissions) ---------------------------------------

def test_filings_per_company_is_4():
    assert FILINGS_PER_COMPANY == 4


def test_item_202_8k_four_most_recent_cytek():
    fs = earnings_filings(fixture_json("0001831915"))
    assert [f.accession for f in fs] == CYTEK_FOUR
    assert CYTEK_JAN not in [f.accession for f in fs]  # 5th, kept out only by the count


def test_item_202_8k_four_most_recent_danaher():
    fs = earnings_filings(fixture_json("0000313616"))
    assert [f.accession for f in fs] == DANAHER_FOUR
    assert DANAHER_JAN not in [f.accession for f in fs]


def test_filing_fields_include_filing_and_report_date():
    first = earnings_filings(fixture_json("0001831915"))[0]
    assert (first.accession, first.form, first.filing_date, first.report_date, first.accepted,
            first.items, first.primary_document) == (
        CYTEK_LATEST, "8-K", "2026-11-04", "2026-11-04", "2026-11-04T21:15:28.000Z",
        ("2.02", "9.01"), "d186499d8k.htm")
    # Danaher files results after 17:30 ET: accepted the evening before the filing date
    last = earnings_filings(fixture_json("0000313616"))[-1]
    assert (last.filing_date, last.report_date, last.accepted) == (
        "2026-01-28", "2026-01-28", "2026-01-27T22:37:52.000Z")


def test_january_filing_kept_as_filed_when_among_the_four():
    # no skip rule in Part 2: a January Item 2.02 8-K counts like any other
    data = submissions_json("ACME INC", [
        eight_k("0000000042-26-000004", "2026-02-26T21:00:00.000Z"),
        eight_k("0000000042-26-000001", "2026-01-13T21:00:00.000Z", report_date="2026-01-12"),
        eight_k("0000000042-25-000009", "2025-11-05T21:00:00.000Z"),
    ])
    fs = earnings_filings(data)
    assert [f.accession for f in fs] == ["0000000042-26-000004", "0000000042-26-000001",
                                         "0000000042-25-000009"]
    assert (fs[1].filing_date, fs[1].report_date) == ("2026-01-13", "2026-01-12")


def test_sorted_by_acceptance_not_array_order():
    data = submissions_json("ACME INC", [
        eight_k("0000000042-26-000001", "2026-02-01T10:00:00.000Z"),
        eight_k("0000000042-26-000003", "2026-05-01T21:00:00.000Z", filing_date="2026-05-02"),
        eight_k("0000000042-26-000002", "2026-05-02T09:00:00.000Z"),
        eight_k("0000000042-25-000001", "2025-11-01T10:00:00.000Z"),
        eight_k("0000000042-26-000004", "2026-08-01T10:00:00.000Z"),
    ])
    assert [f.accession for f in earnings_filings(data)] == [
        "0000000042-26-000004", "0000000042-26-000002", "0000000042-26-000003",
        "0000000042-26-000001"]


def test_items_field_split_exactly():
    data = submissions_json("ACME INC", [
        eight_k("0000000042-26-000001", "2026-04-01T10:00:00.000Z", items="12.02,9.01"),
        eight_k("0000000042-26-000002", "2026-03-01T10:00:00.000Z", items="2.021"),
        eight_k("0000000042-26-000003", "2026-02-01T10:00:00.000Z", items="9.01,2.02"),
        eight_k("0000000042-26-000004", "2026-01-01T10:00:00.000Z", items="2.02,7.01,9.01"),
        eight_k("0000000042-25-000005", "2025-12-01T10:00:00.000Z", items="7.01,9.01"),
        eight_k("0000000042-25-000006", "2025-11-01T10:00:00.000Z", items=""),
    ])
    assert [f.accession for f in earnings_filings(data)] == ["0000000042-26-000003",
                                                              "0000000042-26-000004"]


def test_8k_a_and_other_forms_excluded():
    data = submissions_json("ACME INC", [
        eight_k("0000000042-26-000009", "2026-09-01T10:00:00.000Z", form="8-K/A"),
        eight_k("0000000042-26-000008", "2026-08-01T10:00:00.000Z", form="10-Q"),
        eight_k("0000000042-26-000007", "2026-07-01T10:00:00.000Z", form="6-K"),
        eight_k("0000000042-26-000001", "2026-02-01T10:00:00.000Z"),
    ])
    assert [f.accession for f in earnings_filings(data)] == ["0000000042-26-000001"]


def test_no_item_202_gives_empty_list():
    data = submissions_json("ACME INC", [
        eight_k("0000000042-26-000001", "2026-02-01T10:00:00.000Z", items="5.02,9.01")])
    assert earnings_filings(data) == []
    assert earnings_filings(submissions_json("ACME INC", [])) == []


# ---- EX-99.1 from the filing index (pure, from saved indexes) --------------------------------

@pytest.mark.parametrize("cik,accession,filename", [
    ("1831915", CYTEK_LATEST, "d186499dex991.htm"),
    ("313616", DANAHER_LATEST, "dhr-20261021xex991.htm"),
    ("12208", BIORAD_LATEST, "bio-8k1142026xex991.htm"),  # EX-99.2 also listed: not chosen
])
def test_ex991_from_saved_index(cik, accession, filename):
    ex = find_ex991(fixture_index(accession), cik, accession)
    nodash = accession.replace("-", "")
    assert ex is not None and ex.filename == filename
    assert ex.url == f"https://www.sec.gov/Archives/edgar/data/{cik}/{nodash}/{filename}"


def test_ex991_accepts_padded_cik():
    assert find_ex991(fixture_index(CYTEK_LATEST), "0001831915", CYTEK_LATEST).url == \
        CYTEK_EX991_URL


@pytest.mark.parametrize("ex_type", ["EX-99.2", "EX-99", "EX-99.10", "EX-99.11", "ex-99.1x"])
def test_index_without_ex991_gives_none(ex_type):
    html = synthetic_index("1831915", CYTEK_LATEST, ex_type=ex_type)
    assert find_ex991(html, "1831915", CYTEK_LATEST) is None


@pytest.mark.parametrize("href", [
    "/Archives/edgar/data/999/000119312526447300/x.htm",                 # other filer
    "/Archives/edgar/data/1831915/000119312526335212/x.htm",             # other filing
    "/ix?doc=/Archives/edgar/data/1831915/000119312526447300/x.htm",     # viewer link
    "https://elsewhere.example.invalid/Archives/edgar/data/1831915/000119312526447300/x.htm",
    "/Archives/edgar/data/1831915/000119312526447300/../../x.htm",
    "/Archives/edgar/data/1831915/000119312526447300/sub/x.htm",
])
def test_ex991_href_must_be_under_this_filing(href):
    html = synthetic_index("1831915", CYTEK_LATEST, href=href)
    assert find_ex991(html, "1831915", CYTEK_LATEST) is None


# ---- filer name check -----------------------------------------------------------------------

def test_filer_name_exact_match_no_warning():
    assert filer_name_warning("Cytek Biosciences, Inc.", "Cytek Biosciences, Inc.") is None
    assert filer_name_warning("DANAHER CORP /DE/", "DANAHER CORP /DE/") is None


@pytest.mark.parametrize("row_value", ["CYTEK BIOSCIENCES, INC.", "Cytek Biosciences, Inc",
                                       "Cytek Biosciences"])
def test_filer_name_mismatch_warns(row_value):
    w = filer_name_warning("Cytek Biosciences, Inc.", row_value)
    assert w is not None and "Cytek Biosciences, Inc." in w and row_value in w


@pytest.mark.parametrize("row_value", ["", None])
def test_filer_name_empty_or_none_no_check(row_value):
    assert filer_name_warning("Cytek Biosciences, Inc.", row_value) is None


# ---- one company, end to end on the fake SEC ---------------------------------------------------

def test_company_filings_cytek_found(clock):
    fake = FakeSEC()
    r = fetch_company_filings(make_edgar(fake, clock), cytek())
    assert (r.company, r.cik10, r.status, r.reason) == (
        "Cytek Biosciences", "0001831915", "found", None)
    assert r.sec_name == "Cytek Biosciences, Inc." and r.warnings == []
    assert [f.filing.accession for f in r.filings] == CYTEK_FOUR
    assert all(f.exhibit_status == "fetched" and f.exhibit_text == EXHIBIT_BODY
               for f in r.filings)
    assert r.filings[0].exhibit_url == CYTEK_EX991_URL
    assert r.filings[1].exhibit_url == made_up_ex991_url("1831915", CYTEK_FOUR[1])
    assert [(f.filing.filing_date, f.filing.report_date) for f in r.filings] == [
        ("2026-11-04", "2026-11-04"), ("2026-08-05", "2026-08-05"),
        ("2026-05-07", "2026-05-07"), ("2026-02-26", "2026-02-26")]
    assert len(fake.requests) == 9  # 1 submissions + 4 indexes + 4 exhibits


@pytest.mark.parametrize("covers", ["2025-08-29", "", None])
def test_result_carries_filer_covers_from_only(clock, covers):
    r = fetch_company_filings(make_edgar(FakeSEC(), clock), cytek(filer_covers_from=covers))
    assert r.filer_covers_from == covers
    assert len(r.filings) == 4 and r.warnings == []  # no note, no skipping in Part 2


def test_filer_mismatch_warns_but_still_fetches(clock):
    r = fetch_company_filings(make_edgar(FakeSEC(), clock),
                              cytek(sec_filer_name="Cytek Biosciences"))
    assert r.status == "found" and len(r.filings) == 4
    assert len(r.warnings) == 1 and "Cytek Biosciences, Inc." in r.warnings[0]


@pytest.mark.parametrize("row_value", ["", None])
def test_filer_empty_or_none_no_check_end_to_end(clock, row_value):
    r = fetch_company_filings(make_edgar(FakeSEC(), clock), cytek(sec_filer_name=row_value))
    assert r.status == "found" and r.warnings == []


def test_parent_row_uses_parent_filer(clock):
    fake = FakeSEC()
    r = fetch_company_filings(make_edgar(fake, clock), beckman())
    assert fake.urls[0] == SUBMISSIONS.format("0000313616")
    assert (r.company, r.cik10, r.sec_name, r.warnings) == (
        "Beckman Coulter", "0000313616", "DANAHER CORP /DE/", [])
    assert [f.filing.accession for f in r.filings] == DANAHER_FOUR
    # filings.recent only: the overflow files listed in the answer are never fetched
    assert not any("submissions-0" in u for u in fake.urls)


def test_403_stops_all_further_sec_calls(clock):
    fake = FakeSEC({SUBMISSIONS.format("0001831915"): httpx.Response(403, text="made-up")})
    e = make_edgar(fake, clock)
    first = fetch_company_filings(e, cytek())
    assert first.status == "unavailable" and "SEC refused" in first.reason
    assert first.filings == [] and len(fake.requests) == 1
    second = fetch_company_filings(e, beckman())
    assert second.status == "unavailable" and "SEC refused" in second.reason
    assert len(fake.requests) == 1


def test_403_mid_company_rest_unavailable_without_calls(clock):
    fake = FakeSEC({index_url("1831915", CYTEK_FOUR[1]): httpx.Response(403, text="made-up")})
    r = fetch_company_filings(make_edgar(fake, clock), cytek())
    assert [f.exhibit_status for f in r.filings] == ["fetched"] + ["unavailable"] * 3
    assert all("SEC refused" in f.reason for f in r.filings[1:])
    assert len(fake.requests) == 4  # submissions, index 1, exhibit 1, index 2


def test_403_mid_company_found_but_not_complete(clock):
    # decided 2026-12-08: status stays "found"; complete False and the reason says where
    fake = FakeSEC({index_url("1831915", CYTEK_FOUR[1]): httpx.Response(403, text="made-up")})
    r = fetch_company_filings(make_edgar(fake, clock), cytek())
    assert (r.status, r.complete) == ("found", False)
    assert r.reason == "SEC refused after 1 of 4 filings; the rest are unavailable"


def test_403_on_first_exhibit_counts_zero_filings(clock):
    fake = FakeSEC({CYTEK_EX991_URL: httpx.Response(403, text="made-up")})
    r = fetch_company_filings(make_edgar(fake, clock), cytek())
    assert (r.status, r.complete) == ("found", False)
    assert r.reason == "SEC refused after 0 of 4 filings; the rest are unavailable"
    assert [f.exhibit_status for f in r.filings] == ["unavailable"] * 4


def test_all_filings_attempted_is_complete(clock):
    r = fetch_company_filings(make_edgar(FakeSEC(), clock), cytek())
    assert (r.status, r.complete, r.reason) == ("found", True, None)
    # a 404 on one exhibit is still a complete run: every filing was attempted
    fake = FakeSEC({CYTEK_EX991_URL: httpx.Response(404, text="made-up")})
    r404 = fetch_company_filings(make_edgar(fake, clock), cytek())
    assert (r404.status, r404.complete, r404.reason) == ("found", True, None)


def test_404_on_one_exhibit_only_that_filing_unavailable(clock):
    fake = FakeSEC({CYTEK_EX991_URL: httpx.Response(404, text="made-up")})
    e = make_edgar(fake, clock)
    r = fetch_company_filings(e, cytek())
    assert r.status == "found" and e.refused is False
    assert [f.exhibit_status for f in r.filings] == ["unavailable"] + ["fetched"] * 3
    assert "http 404" in r.filings[0].reason and r.filings[0].exhibit_text is None
    assert len(fake.requests) == 9


def test_index_without_ex991_only_that_filing_unavailable(clock):
    acc = CYTEK_FOUR[2]
    fake = FakeSEC({index_url("1831915", acc): httpx.Response(
        200, text=synthetic_index("1831915", acc, ex_type="EX-99.2"))})
    r = fetch_company_filings(make_edgar(fake, clock), cytek())
    statuses = [f.exhibit_status for f in r.filings]
    assert statuses == ["fetched", "fetched", "unavailable", "fetched"]
    assert "no EX-99.1" in r.filings[2].reason and r.filings[2].exhibit_url is None
    assert len(fake.requests) == 8  # no exhibit request for that filing


def test_outcomes_kept_apart(clock):
    # nothing_found: SEC answered, no Item 2.02 8-K
    none_202 = submissions_json("Cytek Biosciences, Inc.", [
        eight_k("0000000042-26-000001", "2026-02-01T10:00:00.000Z", items="5.02,9.01")])
    fake = FakeSEC({SUBMISSIONS.format("0001831915"): httpx.Response(200, json=none_202)})
    nothing = fetch_company_filings(make_edgar(fake, clock), cytek())
    assert (nothing.status, nothing.filings) == ("nothing_found", [])
    assert len(fake.requests) == 1

    # unavailable: the call failed
    fake = FakeSEC({SUBMISSIONS.format("0001831915"): httpx.Response(503, text="made-up")})
    down = fetch_company_filings(make_edgar(fake, clock), cytek())
    assert down.status == "unavailable" and "http 503" in down.reason

    # rejected: local check, no request
    for bad in ("12-208", ""):
        fake = FakeSEC()
        rej = fetch_company_filings(make_edgar(fake, clock), cytek(cik=bad))
        assert rej.status == "rejected" and "local check" in rej.reason
        assert rej.cik10 is None and fake.requests == []

    assert len({nothing.status, down.status, rej.status}) == 3


def test_submissions_without_filings_unavailable(clock):
    fake = FakeSEC({SUBMISSIONS.format("0001831915"): httpx.Response(
        200, json={"name": "Cytek Biosciences, Inc."})})
    r = fetch_company_filings(make_edgar(fake, clock), cytek())
    assert r.status == "unavailable" and r.filings == []


# ---- Part 4: filer-name warning wording, first filing after "Filer covers this business from" --


def test_filer_name_mismatch_exact_wording():
    assert filer_name_warning("Cytek Biosciences, Inc.", "Cytek Biosciences") == filer_mismatch(
        "Cytek Biosciences, Inc.", "Cytek Biosciences")


def test_filer_name_missing_at_sec_wording_has_no_none():
    w = filer_name_warning(None, "Cytek Biosciences, Inc.")
    assert w == filer_no_name("Cytek Biosciences, Inc.") and "None" not in w


def _waters(clock, covers):
    from company_results.companies import Company
    fake = FakeSEC({SUBMISSIONS.format("0001000697"): httpx.Response(200,
                                                                    json=waters_submissions())})
    company = Company(name="Waters Biosciences (formerly BD Biosciences)",
                      parent="Waters Corporation", cik="1000697", ready=True, row_number=6,
                      sec_filer_name="WATERS CORP /DE/", filer_covers_from=covers)
    return fetch_company_filings(make_edgar(fake, clock), company)


@pytest.mark.parametrize("covers,first_after", [
    ("2026-02-09", WATERS_FILINGS[2][0]),   # filed on the date itself is not "after"
    ("2026-08-01", WATERS_FILINGS[1][0]),
    ("2026-05-05", WATERS_FILINGS[1][0]),
    ("2025-11-01", WATERS_FILINGS[4][0]),   # from the whole recent list, not only the four
    ("2026-12-01", None),
    ("9 Feb 2026", None),                   # not YYYY-MM-DD: no filing is "after" it
    ("", None),
    (None, None),
])
def test_first_filing_after_covers_from_by_date(clock, covers, first_after):
    r = _waters(clock, covers)
    assert r.first_filing_after_covers_from == first_after
    assert [f.filing.accession for f in r.filings] == [a for a, _ in WATERS_FILINGS[:4]]
