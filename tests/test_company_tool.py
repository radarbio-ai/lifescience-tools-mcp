"""get_company_reported_results (company reported results, Part 4), through the SDK's in-memory
client. Offline: SEC answers come from tests/fixtures/sec (company_fakes.sec_fake).

Spec: the Part 4 report, sections 2-3 and decisions 1-12 (accepted 2026-12-08). The wording
lives in company_fakes. Not here: the golden file (test_company_golden.py), the unset all-tools
golden (test_all_tools_golden.py), the live test (test_live.py).
"""

from __future__ import annotations

import json
import logging
import re

import httpx
import pytest
from mcp import Client

from adoption_mcp import tools
from adoption_mcp.server import REGISTRY_TEXTS, build_server
from company_results import edgar
from company_results.extract import NOTE_NO_FIGURES, PAGE_SPLIT_WARNING, extract_figures
from company_results.settings import ENV_COMPANIES_CSV, ENV_SEC_RATE_LIMIT, ENV_SEC_USER_AGENT
from lstools_common.cache import Cache

from .company_fakes import (
    C, CHECKED, COMPANY_RULES, COMPANY_TEXT_PUBLIC, COMPANY_TEXT_UNSET, CONTACT_RULE_NEW,
    DESCRIPTION_PUBLIC, DESCRIPTION_UNSET, EMPTY, FETCHED_KEYS, FIELD_PUBLIC, FIELD_UNSET,
    LIST_NOT_FOUND, LIST_UNSET, METHOD, NEXT_STEP_MEMORY, NOT_FETCHED_KEYS, PUBLIC_LIST_SETUP,
    PUBLIC_SEC_SETUP, R, READY_KEYS_PUBLIC, READY_KEYS_UNSET, ROW, SEC_RATE_20, SEC_UA_UNSET,
    SERVER_TITLE, TELL_USER_RULE, TIME_FIELD, TITLE, TOOL, TOP_NOTES, WATERS_CO, WATERS_FILINGS,
    WATERS_PARENT, AdvancingSEC, before_note, call, company_deps, company_rows, error_text,
    figures_of, filer_mismatch, filer_no_name, html, parent_note, part_note, public_not_in_list,
    public_no_sec_filer, public_not_yet_checked, public_several, sec_fake, text, time_limit_note,
    unset_no_sec_filer, unset_not_in_list, unset_not_yet_checked, unset_several,
    write_companies, covers_date_warning,
)
from .conftest import FakeClock
from .sec_fakes import (
    CYTEK_CIK10, CYTEK_EX991_URL, CYTEK_FOUR, FIXTURES, SUBMISSIONS, UA, counting,
    fixture_exhibit, index_url, made_up_ex991_url,
)
from .test_companies import COL_NOTES, row
from .test_publisher import PUBLIC_SERVER_TEXT
from .test_publisher_hide import CAPITAL_READY, REGISTRY_WORD, ROW_WORD

SAMPLE = FIXTURES.parent.parent.parent / "data" / "companies_sample.csv"
CYTEK_DATES = [("2026-11-04", "2026-11-04"), ("2026-08-05", "2026-08-05"),
               ("2026-05-07", "2026-05-07"), ("2026-02-26", "2026-02-26")]

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def companies(tmp_path):
    return write_companies(tmp_path / "companies.csv")


def deps_for(tmp_path, companies, fake=None, **kw):
    return company_deps(tmp_path / "srv", companies, fake if fake is not None else sec_fake(),
                        **kw)


async def ok(deps, company, **args) -> dict:
    r = await call(deps, company, **args)
    assert not r.is_error, text(r)
    return r.structured_content


def quoted_removed(out: dict) -> str:
    """The result as JSON with every quoted exhibit text taken out: figure sentences, and the
    two 60-character excerpts of each page-split warning (decision 3: they count as quoted)."""
    out = json.loads(json.dumps(out))
    for f in out.get("filings") or []:
        for fig in f.get("figures") or []:
            fig["sentence"] = ""
        f["warnings"] = [PAGE_SPLIT_WARNING if w.startswith(PAGE_SPLIT_WARNING) else w
                         for w in f.get("warnings") or []]
    return json.dumps(out, ensure_ascii=False)


def keys_of(value) -> list[str]:
    if isinstance(value, dict):
        return [*value, *(k for v in value.values() for k in keys_of(v))]
    if isinstance(value, list):
        return [k for v in value for k in keys_of(v)]
    return []


# ---- tools/list, title, instructions -------------------------------------------------------------

@pytest.mark.parametrize("public", [False, True])
async def test_listed_read_only_open_world(tmp_path, companies, public):
    async with Client(build_server(deps_for(tmp_path, companies, public=public))) as c:
        t = {t.name: t for t in (await c.list_tools()).tools}[TOOL]
    assert t.title == TITLE
    assert t.description == (DESCRIPTION_PUBLIC if public else DESCRIPTION_UNSET)
    assert t.annotations.read_only_hint is True and t.annotations.open_world_hint is True
    props = t.input_schema["properties"]
    assert set(props) == {"company", "time_limit_seconds"}
    assert t.input_schema["required"] == ["company"]
    assert props["company"]["description"] == (FIELD_PUBLIC if public else FIELD_UNSET)
    assert (props["company"]["minLength"], props["company"]["maxLength"]) == (1, 200)
    limit = props["time_limit_seconds"]
    assert limit["description"] == TIME_FIELD
    assert (limit["default"], limit["minimum"], limit["maximum"]) == (45, 5, 600)


def test_server_title_names_company_results(tmp_path, companies):
    assert build_server(deps_for(tmp_path, companies)).title == SERVER_TITLE


def test_instructions_unset_insert_the_company_text_after_the_server_sentence(tmp_path,
                                                                              companies):
    got = build_server(deps_for(tmp_path, companies)).instructions
    assert got == (f"{REGISTRY_TEXTS.server} {COMPANY_TEXT_UNSET} {tools.REPORTING_RULES}")
    assert got.count(COMPANY_RULES) == 1


def test_instructions_publisher_set(tmp_path, companies):
    got = build_server(deps_for(tmp_path, companies, public=True)).instructions
    assert got == (f"{PUBLIC_SERVER_TEXT} {COMPANY_TEXT_PUBLIC} {CONTACT_RULE_NEW} "
                   f"{tools.REPORTING_RULES} {TELL_USER_RULE}")
    assert got.count(COMPANY_RULES) == 1 and got.count(TELL_USER_RULE) == 1


def test_contact_rule_names_products_and_companies():
    assert tools.CONTACT_RULE == CONTACT_RULE_NEW


# ---- ready: Cytek ------------------------------------------------------------------------------

async def test_cytek_ready_unset(tmp_path, companies):
    fake = sec_fake()
    out = await ok(deps_for(tmp_path, companies, fake), "Cytek")
    assert list(out) == READY_KEYS_UNSET
    assert {k: out[k] for k in READY_KEYS_UNSET if k not in ("filings", "reporting_rules")} == {
        "query": "Cytek", "status": "ready", "company": "Cytek Biosciences",
        "matched_on": "variant 'Cytek'", "parent": None,
        "company_list": {"file": "companies.csv", "row": 3, "checked_by": "SMP",
                         "as_of_date": "2026-12-08"},
        "sec_filer": {"cik": CYTEK_CIK10, "name_at_sec": "Cytek Biosciences, Inc."},
        "method_version": METHOD, "filings_status": "found", "complete": True,
        "notes": TOP_NOTES, "warnings": [], "time_limit_seconds": 45}
    assert out["reporting_rules"] == COMPANY_RULES
    filings = out["filings"]
    assert [(f["filing_date"], f["report_date"]) for f in filings] == CYTEK_DATES
    first = filings[0]
    assert list(first) == FETCHED_KEYS
    assert (first["link"], first["exhibit"]) == (CYTEK_EX991_URL, "fetched")
    ex = extract_figures(fixture_exhibit("cytek"), "Cytek Biosciences, Inc.")
    assert first["figures"] == figures_of(fixture_exhibit("cytek"), "Cytek Biosciences, Inc.")
    assert len(first["figures"]) == 2
    assert first["notes"] == ["Segment revenue was not found in sentences."]
    assert first["warnings"] == ex.warnings
    for f, acc in zip(filings[1:], CYTEK_FOUR[1:]):
        assert list(f) == FETCHED_KEYS
        assert f["link"] == made_up_ex991_url("1831915", acc)
        assert (f["figures"], f["notes"], f["warnings"]) == ([], [NOTE_NO_FIGURES], [])
    assert len(fake.requests) == 9


async def test_cytek_ready_publisher_set(tmp_path, companies):
    out = await ok(deps_for(tmp_path, companies, public=True), "Cytek")
    assert list(out) == READY_KEYS_PUBLIC            # no company_list, no tell_user
    assert out["reporting_rules"] == f"{COMPANY_RULES} {TELL_USER_RULE}"
    assert out["filings"][0]["figures"] == figures_of(fixture_exhibit("cytek"),
                                                       "Cytek Biosciences, Inc.")


async def test_matched_on_company_name_and_parent(tmp_path, companies):
    deps = deps_for(tmp_path, companies)
    assert (await ok(deps, "cytek biosciences"))["matched_on"] == "company"
    waters = await ok(deps, WATERS_PARENT)
    assert (waters["company"], waters["matched_on"]) == (WATERS_CO,
                                                         f"parent {WATERS_PARENT!r}")


async def test_no_period_labels_in_the_tools_own_text(tmp_path, companies):
    """Each period is labelled only by the filing's own text: no Q1-Q4, quarter or fiscal year
    outside the quoted sentences (the reporting rules, which forbid relabelling, aside)."""
    for name in ("Cytek", "Beckman Coulter", WATERS_CO):
        out = await ok(deps_for(tmp_path, companies), name)
        out.pop("reporting_rules")
        blob = quoted_removed(out)
        assert not re.search(r"(?i)\bQ[1-4]\b|quarter|fiscal|\bFY\b", blob), name
        assert not any(re.search(r"(?i)period|quarter", k) for k in keys_of(out)), name


# ---- parent note and tell_user (decisions 1 and 10) ---------------------------------------------

async def test_beckman_parent_note_unset(tmp_path, companies):
    out = await ok(deps_for(tmp_path, companies), "Beckman Coulter")
    keys = list(out)
    assert keys == [*READY_KEYS_UNSET[:5], "parent_note", *READY_KEYS_UNSET[5:]]
    assert out["parent"] == "Danaher"
    assert out["parent_note"] == parent_note("Beckman Coulter", "Danaher")
    assert out["filings"][0]["figures"] == figures_of(fixture_exhibit("danaher"),
                                                      "DANAHER CORP /DE/")
    assert "tell_user" not in out


async def test_beckman_publisher_set_tell_user_is_the_parent_note_last(tmp_path, companies):
    out = await ok(deps_for(tmp_path, companies, public=True), "Beckman Coulter")
    assert list(out) == [*READY_KEYS_PUBLIC[:5], "parent_note", *READY_KEYS_PUBLIC[5:],
                         "tell_user"]
    assert out["tell_user"] == out["parent_note"] == parent_note("Beckman Coulter", "Danaher")


NO_EARNINGS = httpx.Response(200, json={"name": "DANAHER CORP /DE/", "filings": {"recent": {
    k: [] for k in ("accessionNumber", "filingDate", "reportDate", "acceptanceDateTime", "form",
                    "items", "primaryDocument")}, "files": []}})


@pytest.mark.parametrize("answer,status", [
    (None, "found"), (NO_EARNINGS, "nothing_found"),
    (httpx.Response(500, text="made-up 500"), "unavailable")])
@pytest.mark.parametrize("public", [False, True])
async def test_parent_note_on_every_result_with_parent(tmp_path, companies, answer, status,
                                                       public):
    extra = {} if answer is None else {SUBMISSIONS.format("0000313616"): answer}
    out = await ok(deps_for(tmp_path, companies, sec_fake(extra), public=public), "Beckman")
    assert out["filings_status"] == status
    assert out["parent_note"] == parent_note("Beckman Coulter", "Danaher")
    assert ("tell_user" in out) is public
    if status != "found":
        assert out["reason"] and out["filings"] == []
        assert list(out).index("reason") == list(out).index("filings_status") + 1


# ---- refusals ------------------------------------------------------------------------------------

DANAHER_ROWS = [(ROW["Beckman Coulter"], "Beckman Coulter", "parent 'Danaher'"),
                (ROW["Leica Biosystems"], "Leica Biosystems", "parent 'Danaher'")]
UNSET_REFUSALS = [
    ("Zorblax", unset_not_in_list("Zorblax", "companies.csv")),
    ("Danaher", unset_several("Danaher", DANAHER_ROWS)),
    ("Miltenyi Biotec", unset_no_sec_filer("Miltenyi Biotec", ROW["Miltenyi Biotec"])),
    ("Bio-Rad", unset_not_yet_checked("Bio-Rad", ROW["Bio-Rad Laboratories"])),
    (" ", EMPTY),
]
PUBLIC_REFUSALS = [
    ("Zorblax", public_not_in_list("Zorblax")),
    ("Danaher", public_several("Danaher", ["Beckman Coulter", "Leica Biosystems"])),
    ("Miltenyi Biotec", public_no_sec_filer("Miltenyi Biotec")),
    ("Bio-Rad", public_not_yet_checked("Bio-Rad")),
    (" ", EMPTY),
]


@pytest.mark.parametrize("query,message", UNSET_REFUSALS)
async def test_refusals_unset_wording_and_no_sec_request(tmp_path, companies, query, message):
    fake = sec_fake()
    r = await call(deps_for(tmp_path, companies, fake), query)
    assert r.is_error and r.structured_content is None
    assert text(r) == error_text(message)
    assert fake.requests == []


@pytest.mark.parametrize("query,message", PUBLIC_REFUSALS)
async def test_refusals_publisher_set_wording_contact_and_relay(tmp_path, companies, query,
                                                                message):
    fake = sec_fake()
    r = await call(deps_for(tmp_path, companies, fake, public=True), query)
    assert r.is_error and text(r) == error_text(message)
    gives_contact = query in ("Zorblax", "Miltenyi Biotec", "Bio-Rad")
    assert text(r).endswith(f"{C} {R}") is gives_contact
    assert ("contact" in text(r)) is gives_contact
    assert not ROW_WORD.search(text(r)) and not CAPITAL_READY.search(text(r))
    assert fake.requests == []


# ---- Waters: "Filer covers this business from" (decisions 4-6) ---------------------------------

def waters_notes(out: dict) -> list[list[str]]:
    """Each filing's notes without the extraction notes (no figures / no segment)."""
    return [[n for n in f["notes"] if n.startswith(("Filed before", "May cover"))]
            for f in out["filings"]]


async def test_waters_coverage_notes(tmp_path, companies):
    out = await ok(deps_for(tmp_path, companies), WATERS_CO)
    assert [f["filing_date"] for f in out["filings"]] == [d for _, d in WATERS_FILINGS[:4]]
    before, part = before_note(WATERS_CO, WATERS_PARENT), part_note(WATERS_CO)
    # 2026-02-09 is the cover date itself: "before" (decision 6); 2026-05-05 is the first
    # Item 2.02 8-K after it.
    assert waters_notes(out) == [[], [], [part], [before]]
    assert out["filings"][2]["notes"] == [part, NOTE_NO_FIGURES]          # coverage note first
    assert out["filings"][3]["notes"] == [before, NOTE_NO_FIGURES]
    assert out["parent_note"] == parent_note(WATERS_CO, WATERS_PARENT)
    assert out["warnings"] == []


@pytest.mark.parametrize("covers,expected", [
    # the first filing after the date is found by date, not by its place in the list
    ("2026-08-01", [[], ["P"], ["B"], ["B"]]),
    ("2026-05-05", [[], ["P"], ["B"], ["B"]]),
    # the first filing after 2025-11-01 is 2025-11-04, not among the four: no "part" note
    ("2025-11-01", [[], [], [], []]),
    ("2026-12-01", [["B"], ["B"], ["B"], ["B"]]),
    ("", [[], [], [], []]),
])
async def test_waters_first_filing_after_is_by_date(tmp_path, covers, expected):
    companies = write_companies(tmp_path / "companies.csv", company_rows(waters_covers=covers))
    out = await ok(deps_for(tmp_path, companies), WATERS_CO)
    words = {"B": before_note(WATERS_CO, WATERS_PARENT), "P": part_note(WATERS_CO)}
    assert waters_notes(out) == [[words[x] for x in f] for f in expected]


@pytest.mark.parametrize("covers", ["9 Feb 2026", "2026-02-30", "2026-2-9", "02/09/2026"])
@pytest.mark.parametrize("public", [False, True])
async def test_waters_cover_date_not_a_date_no_notes_and_a_warning(tmp_path, covers, public):
    companies = write_companies(tmp_path / "companies.csv", company_rows(waters_covers=covers))
    out = await ok(deps_for(tmp_path, companies, public=public), WATERS_CO)
    assert waters_notes(out) == [[], [], [], []]
    assert out["warnings"] == [covers_date_warning(covers)]
    assert out["filings_status"] == "found" and len(out["filings"]) == 4


# ---- filer-name warning --------------------------------------------------------------------------

async def test_filer_name_mismatch_warning(tmp_path):
    companies = write_companies(tmp_path / "companies.csv",
                                company_rows(cytek_filer="Cytek Biosciences"))
    out = await ok(deps_for(tmp_path, companies), "Cytek")
    assert out["warnings"] == [filer_mismatch("Cytek Biosciences, Inc.", "Cytek Biosciences")]
    assert out["filings_status"] == "found"


async def test_filer_name_missing_at_sec_warning(tmp_path, companies):
    data = json.loads((FIXTURES / f"submissions_CIK{CYTEK_CIK10}.json").read_text("utf-8"))
    del data["name"]
    fake = sec_fake({SUBMISSIONS.format(CYTEK_CIK10): httpx.Response(200, json=data)})
    out = await ok(deps_for(tmp_path, companies, fake), "Cytek")
    assert out["warnings"] == [filer_no_name("Cytek Biosciences, Inc.")]
    assert "None" not in json.dumps(out["warnings"])
    assert out["sec_filer"] == {"cik": CYTEK_CIK10, "name_at_sec": None}
    figures = out["filings"][0]["figures"]
    assert figures == figures_of(fixture_exhibit("cytek"), None)
    assert "company total (SEC filer name not known)" in {f["covers"] for f in figures}


# ---- time limit, cache, SEC refusal ----------------------------------------------------------

@pytest.mark.parametrize("public", [False, True])
async def test_time_limit_cut_short_incomplete_with_next_step(tmp_path, companies, public):
    clock = FakeClock()
    fake = AdvancingSEC(clock)      # 2 s per request: submissions, index 1, exhibit 1, then 5 s
    out = await ok(deps_for(tmp_path, companies, fake, clock=clock, public=public), "Cytek",
                   time_limit_seconds=5)
    assert len(fake.requests) == 3
    assert out["complete"] is False and out["filings_status"] == "found"
    assert out["notes"] == [time_limit_note(3, 5), *TOP_NOTES]
    assert out["time_limit_seconds"] == 5
    assert out["next_step"] == NEXT_STEP_MEMORY
    assert list(out)[-1] == "next_step"
    assert out["filings"][0]["exhibit"] == "fetched"
    for f, acc in zip(out["filings"][1:], CYTEK_FOUR[1:]):
        assert list(f) == NOT_FETCHED_KEYS
        assert (f["exhibit"], f["reason"]) == ("unavailable",
                                               "not attempted: time limit of 5 s reached")
        assert f["link"] == index_url("1831915", acc)
        assert f["notes"] == []


async def test_complete_result_has_no_next_step(tmp_path, companies):
    out = await ok(deps_for(tmp_path, companies), "Cytek")
    assert out["complete"] is True and "next_step" not in out


async def test_cached_documents_come_back_after_the_time_limit(tmp_path, companies):
    cache = Cache(None)
    first = await ok(deps_for(tmp_path, companies, sec_fake(), cache=cache), "Cytek")
    clock = FakeClock()
    fake = AdvancingSEC(clock, step=100.0)          # would end the limit at the first request
    again = await ok(deps_for(tmp_path, companies, fake, clock=clock, cache=cache), "Cytek",
                     time_limit_seconds=5)
    assert fake.requests == []
    assert again["complete"] is True
    assert again["filings"] == first["filings"]


async def test_sec_403_stops_this_call_only(tmp_path, companies):
    body = (FIXTURES / f"submissions_CIK{CYTEK_CIK10}.json").read_bytes()
    fake = sec_fake({SUBMISSIONS.format(CYTEK_CIK10): counting(
        403, httpx.Response(200, content=body, headers={"content-type": "application/json"}),
        times=1)})
    deps = deps_for(tmp_path, companies, fake)
    first = await ok(deps, "Cytek")
    assert (first["filings_status"], first["reason"]) == ("unavailable", edgar.REFUSED_NOW)
    assert first["complete"] is False and first["filings"] == []
    second = await ok(deps, "Cytek")                 # a new Edgar per call: SEC asked again
    assert second["filings_status"] == "found" and second["complete"] is True


# ---- setup (decision 9) --------------------------------------------------------------------------

@pytest.mark.parametrize("public", [False, True])
async def test_company_list_not_set(tmp_path, public):
    fake = sec_fake()
    r = await call(company_deps(tmp_path / "srv", None, fake, public=public), "Cytek")
    assert r.is_error
    assert text(r) == error_text(PUBLIC_LIST_SETUP if public else LIST_UNSET)
    assert "contact" not in text(r) and fake.requests == []


@pytest.mark.parametrize("public", [False, True])
async def test_company_list_missing_file(tmp_path, public):
    missing = tmp_path / "no_such_dir" / "companies.csv"
    r = await call(company_deps(tmp_path / "srv", missing, sec_fake(), public=public), "Cytek")
    assert r.is_error
    assert text(r) == error_text(PUBLIC_LIST_SETUP if public else LIST_NOT_FOUND)
    assert str(tmp_path) not in text(r) and "contact" not in text(r)


async def test_company_list_missing_columns_unset(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("Company,Ticker\nCytek Biosciences,CTKB\n", encoding="utf-8")
    r = await call(company_deps(tmp_path / "srv", bad, sec_fake()), "Cytek")
    assert r.is_error and text(r).startswith(
        error_text("Company list CSV is missing columns: "))
    assert "internal error" not in text(r)


@pytest.mark.parametrize("public", [False, True])
async def test_sec_not_set_ready_refused_with_setup_message(tmp_path, companies, public):
    deps = company_deps(tmp_path / "srv", companies, None, sec_problem=SEC_UA_UNSET,
                        public=public)
    r = await call(deps, "Cytek")
    assert r.is_error
    assert text(r) == error_text(PUBLIC_SEC_SETUP if public else SEC_UA_UNSET)
    assert "To report a missing" not in text(r) and "Please give the user" not in text(r)


async def test_sec_not_set_lookup_still_answers(tmp_path, companies):
    deps = company_deps(tmp_path / "srv", companies, None, sec_problem=SEC_UA_UNSET)
    r = await call(deps, "Zorblax")
    assert text(r) == error_text(unset_not_in_list("Zorblax", "companies.csv"))
    r = await call(deps, "Miltenyi")
    assert text(r) == error_text(unset_no_sec_filer("Miltenyi", ROW["Miltenyi Biotec"]))


def _registry_env(tmp_path, monkeypatch):
    from .test_mcp_server import registry_rows
    from .test_registry import write_csv as write_registry
    reg = write_registry(tmp_path / "registry.csv", registry_rows())
    monkeypatch.setenv("INSTRUMENT_REGISTRY_CSV", str(reg))


def test_server_starts_without_company_or_sec_settings(tmp_path, monkeypatch):
    from adoption_mcp.deps import from_env
    _registry_env(tmp_path, monkeypatch)
    deps = from_env()
    assert deps.companies_path is None and deps.sec_http is None
    assert deps.sec_problem == SEC_UA_UNSET
    assert build_server(deps) is not None


def test_from_env_with_company_list_and_user_agent(tmp_path, monkeypatch, companies):
    from adoption_mcp.deps import from_env
    _registry_env(tmp_path, monkeypatch)
    monkeypatch.setenv(ENV_COMPANIES_CSV, str(companies))
    monkeypatch.setenv(ENV_SEC_USER_AGENT, UA)
    deps = from_env()
    assert deps.companies_path == companies.resolve()
    assert deps.sec_problem is None
    assert deps.sec_http._client.headers["User-Agent"] == UA
    assert deps.sec_http.max_retries == 2
    assert deps.epmc.http._client.headers["User-Agent"] != UA


def test_bad_sec_rate_limit_does_not_stop_the_server(tmp_path, monkeypatch):
    from adoption_mcp.deps import from_env
    _registry_env(tmp_path, monkeypatch)
    monkeypatch.setenv(ENV_SEC_USER_AGENT, UA)
    monkeypatch.setenv(ENV_SEC_RATE_LIMIT, "20")
    deps = from_env()
    assert deps.sec_http is None and deps.sec_problem == SEC_RATE_20


def test_unreadable_company_list_does_not_stop_the_server(tmp_path, monkeypatch):
    from adoption_mcp.deps import from_env
    _registry_env(tmp_path, monkeypatch)
    monkeypatch.setenv(ENV_COMPANIES_CSV, str(tmp_path / "missing.csv"))
    assert from_env().companies_path == (tmp_path / "missing.csv").resolve()


# ---- "flow cytometry" (decisions 2 and 3) --------------------------------------------------------

PHRASE = "flow cytometry"
MADE_UP_EXHIBIT = ("<html><body><p>Flow cytometry revenue was $10.0 million.</p>"
                   "<p>We sell flow cytometry</p><p>instruments and reagents worldwide.</p>"
                   "</body></html>")


@pytest.mark.parametrize("public", [False, True])
async def test_flow_cytometry_never_in_the_tools_own_text(tmp_path, companies, public):
    fake = sec_fake({CYTEK_EX991_URL: html(MADE_UP_EXHIBIT)})
    deps = deps_for(tmp_path, companies, fake, public=public)
    out = await ok(deps, "Cytek")
    first = out["filings"][0]
    # the test bites: the phrase is there, but only inside quoted exhibit text
    assert any(PHRASE in f["sentence"].lower() for f in first["figures"])
    assert any(PHRASE in w.lower() for w in first["warnings"])
    assert PHRASE not in quoted_removed(out).lower()
    assert PHRASE not in out["reporting_rules"].lower()
    for query in ("Zorblax", "Danaher", "Miltenyi", "Bio-Rad"):
        assert PHRASE not in text(await call(deps, query)).lower()
    async with Client(build_server(deps)) as c:
        entry = {t.name: t for t in (await c.list_tools()).tools}[TOOL]
        instructions = c.instructions
    assert PHRASE not in json.dumps(entry.model_dump(by_alias=True)).lower()
    assert PHRASE not in instructions.lower()


# ---- canary: no company-list internals with the publisher set ----------------------------------

CANARY_FILE = "CANARYCO_list.csv"
CANARY_INITIALS, CANARY_AS_OF = "QZXV", "1888-08-08"
CANARY_NOTE = "CANARYNOTE wombat sightings"
CANARY_QUERIES = ["Cytek", "Cytek Biosciences", "Beckman Coulter", "Danaher", "Zorblax",
                  "Miltenyi Biotec", "Bio-Rad", " ", WATERS_CO]
HIDDEN_KEYS = {"company_list", "company_list_warnings", "row", "file", "checked_by",
               "as_of_date"}


@pytest.fixture
def canary(tmp_path):
    """Every row carries the canary Checked by, As-of and Notes values; no instruction row,
    so the loader warns about row 2."""
    extra = {"Checked by": CANARY_INITIALS, "As-of date": CANARY_AS_OF, COL_NOTES: CANARY_NOTE}
    rows = [{**r, **extra} for r in company_rows()]
    return write_companies(tmp_path / CANARY_FILE, rows, instruction=None)


def test_canary_fixture_really_holds_the_canaries(canary):
    body = canary.read_text(encoding="utf-8")
    assert canary.name == CANARY_FILE
    for value in (CANARY_INITIALS, CANARY_AS_OF, CANARY_NOTE):
        assert value in body, value
    from company_results.companies import load_companies
    assert any("row 2" in w for w in load_companies(canary).warnings)


def _canary_leaks(blob: str, keys: list[str], public: bool) -> list[str]:
    found = [label for label, value in (("Notes cell", "CANARYNOTE"), ("file", "CANARYCO"),
                                        ("Checked by", CANARY_INITIALS),
                                        ("As-of", CANARY_AS_OF))
             if value in blob and (public or label == "Notes cell")]
    if public:
        plain = blob.replace("lookup_registry_product", "")
        for label, rx in (("row", ROW_WORD), ("Ready", CAPITAL_READY),
                          ("Registry", REGISTRY_WORD)):
            if rx.search(plain):
                found.append(label)
        bad = sorted({k for k in keys if k in HIDDEN_KEYS or ROW_WORD.search(k)})
        if bad:
            found.append(f"keys {bad}")
    return found


@pytest.mark.parametrize("public", [False, True])
async def test_canary_no_company_list_internals(tmp_path, canary, public, caplog):
    deps = deps_for(tmp_path, canary, public=public)
    leaks = {}
    for query in CANARY_QUERIES:
        r = await call(deps, query)
        out = r.structured_content
        blob = text(r) if r.is_error else quoted_removed(out)
        if not r.is_error:
            blob += " " + json.dumps(out.get("reporting_rules", ""))
        found = _canary_leaks(blob, keys_of(out), public)
        if found:
            leaks[query] = (found, blob[:300])
    async with Client(build_server(deps)) as c:
        listed = [t.model_dump(by_alias=True) for t in (await c.list_tools()).tools]
        blob = json.dumps(listed, ensure_ascii=False) + " " + c.instructions
    found = _canary_leaks(blob, [], public)
    if found:
        leaks["tools/list + instructions"] = (found, "")
    assert not leaks, json.dumps(leaks, indent=1)


async def test_list_warnings_returned_unset_logged_when_publisher_set(tmp_path, canary, caplog):
    out = await ok(deps_for(tmp_path, canary), "Cytek")
    assert out["company_list"]["file"] == CANARY_FILE
    assert out["company_list_warnings"] == [
        "row 2 does not look like the instruction row; it was kept as data"]
    assert list(out).index("company_list_warnings") == list(out).index("company_list") + 1
    caplog.set_level(logging.WARNING)
    public = await ok(deps_for(tmp_path, canary, public=True), "Cytek")
    assert "company_list_warnings" not in public
    assert "row 2 does not look like the instruction row" in caplog.text


# ---- the field example exists -------------------------------------------------------------------

async def test_field_example_exists_in_the_sample_company_list(tmp_path, companies):
    from company_results.companies import load_companies
    async with Client(build_server(deps_for(tmp_path, companies, public=True))) as c:
        listed = json.dumps([t.model_dump(by_alias=True) for t in (await c.list_tools()).tools])
    examples = set(re.findall(r'for example \\"([^\\]+)\\"', listed))
    assert examples == {"Cytek Biosciences"}
    names = {c.name for c in load_companies(SAMPLE).companies}
    assert examples <= names


# ---- one check that the company rows are as the tests assume -------------------------------------

def test_company_rows_fixture_row_numbers(tmp_path, companies):
    from company_results.companies import load_companies
    load = load_companies(companies)
    assert {c.name: c.row_number for c in load.companies} == ROW and load.warnings == []
    assert {c.checked_by for c in load.companies} == {CHECKED["Checked by"]}
    assert row("x")["Company"] == "x"
