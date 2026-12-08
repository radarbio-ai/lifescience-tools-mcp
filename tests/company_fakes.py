"""Shared pieces for the get_company_reported_results tests (company reported results, Part 4)
and its golden file (tests/company_golden.py).

The wording below is the agreed spec (Part 4 report, sections 3 and 5, accepted 2026-12-08):
the tool must produce it exactly. It is written out here, not imported from the code, so a
change to the code's wording fails a test.

Offline: SEC answers come from tests/fixtures/sec through FakeSEC (sec_fakes). Waters has no
submissions fixture: waters_submissions() is made up from the five Item 2.02 8-Ks the
2026-12-07 probe listed (real accession numbers and filing dates, made-up acceptance times).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import httpx
from mcp import Client

from company_results.extract import NOTE_GROWTH_ONLY, NOTE_QUOTED, NOTE_TABLES_NOT_READ
from company_results.filings import find_ex991

from .conftest import FakeClock, make_http
from .sec_fakes import (
    CYTEK_EX991_URL, DANAHER_LATEST, FIXTURES, SUBMISSIONS, UA, FakeSEC, eight_k,
    fixture_exhibit, made_up_ex991_url, submissions_json,
)
from .test_companies import row, write_csv

TOOL = "get_company_reported_results"
NAME, CONTACT = "RadarBio", "support@example.org"   # as in test_publisher

# ---- tools/list, server title, instructions ---------------------------------------------------

TITLE = "Show a company's revenue sentences from SEC earnings releases"
DESCRIPTION_UNSET = (
    "Finds a company in the company list by exact name, name variant or parent company (case "
    "and TM/R symbols ignored; no partial names) and, for a checked company with an SEC filer, "
    "shows its 4 most recent SEC Form 8-K earnings filings (Item 2.02): filing date, report "
    "date, link, and each sentence of the EX-99.1 press release that gives revenue or sales "
    "with a dollar amount, quoted exactly, with what it covers (company total, a named segment, "
    "or unclear) and its flags (core, organic, non-GAAP, constant currency, currency-neutral, "
    "prior year comparable, guidance). Tables are not read. Nothing is calculated, summed or "
    "compared. Refused for a company not in the list, matching more than one company, with no "
    "SEC filer listed, or not yet checked. Filings not fetched within the time limit are "
    "unavailable, never empty.")
DESCRIPTION_PUBLIC = DESCRIPTION_UNSET.replace("the company list", f"{NAME}'s company list", 1)
FIELD_UNSET = "Company name, name variant or parent company (exact; case ignored)"
FIELD_PUBLIC = (f"Company name, for example \"Cytek Biosciences\". Must match a company, name "
                f"variant or parent company in {NAME}'s company list exactly (case ignored).")
TIME_FIELD = "Seconds after which no new SEC request starts"
SERVER_TITLE = ("Instrument adoption (Europe PMC Methods counts), price evidence (USAspending) "
                "and company reported results (SEC)")

SERVER_UNSET = ("Also: sentences giving revenue, quoted from the SEC earnings releases (Form "
                "8-K, Item 2.02, EX-99.1) of companies in the company list.")
SERVER_PUBLIC = SERVER_UNSET.replace("the company list", f"{NAME}'s company list")
COMPANY_RULES = (
    "For company reported results: report each figure on its own, as its quoted sentence with "
    "its filing date and link. Do not calculate anything from the figures: no sums, "
    "differences, growth rates, ratios, averages, rankings or trends, and no annual figure "
    "from quarterly ones, even approximately; a change stated inside a quoted sentence may be "
    "given only as part of that quote. Name a period only in the filing's own words; do not "
    "relabel it (for example as a quarter number) and do not treat a filing date or report "
    "date as the end of a period. A figure flagged 'guidance' is the company's forecast, not a "
    "result. A parent company's figures are not the subsidiary's: when a result has a "
    "parent_note, give it with the figures. Do not present a figure as revenue of a product "
    "line, technology or market that its sentence does not name; a segment figure is that "
    "segment as named. If asked for a total, growth rate, comparison or trend, say the tool "
    "does not give one and list the figures.")
# The span inserted into the server instructions, straight after the server sentence.
COMPANY_TEXT_UNSET = f"{SERVER_UNSET} {COMPANY_RULES}"
COMPANY_TEXT_PUBLIC = f"{SERVER_PUBLIC} {COMPANY_RULES}"
CONTACT_RULE_NEW = ("When a tool message gives a contact for reporting a missing or wrong "
                    "product or company, give that contact to the user as written.")
TELL_USER_RULE = "If a result has a tell_user field, give that text to the user word for word."

# ---- result ---------------------------------------------------------------------------------

METHOD = "company 1.0"
NOTE_CHOICE = "The 4 most recent Form 8-K filings with Item 2.02, newest first, as filed."
NOTE_REPORT_DATE = ("report_date is the 8-K's date of report (the earliest event reported), "
                    "not the end of a period.")
TOP_NOTES = [NOTE_CHOICE, NOTE_REPORT_DATE, NOTE_QUOTED, NOTE_TABLES_NOT_READ, NOTE_GROWTH_ONLY]
READY_KEYS_UNSET = ["query", "status", "company", "matched_on", "parent", "company_list",
                    "sec_filer", "method_version", "filings_status", "complete", "notes",
                    "warnings", "filings", "reporting_rules", "time_limit_seconds"]
READY_KEYS_PUBLIC = [k for k in READY_KEYS_UNSET if k != "company_list"]
FETCHED_KEYS = ["filing_date", "report_date", "link", "exhibit", "figures", "notes", "warnings"]
NOT_FETCHED_KEYS = ["filing_date", "report_date", "link", "exhibit", "reason", "notes"]
NEXT_STEP_MEMORY = ("Call again with the same arguments: SEC documents already fetched are kept "
                    "in memory while this server runs and come back without a new request.")


def time_limit_note(n: int, seconds: int) -> str:
    return (f"{n} SEC request(s) not made: time limit of {seconds} s reached. Those filings "
            "are unavailable, not empty.")


def parent_note(company: str, parent: str) -> str:
    """Part 1's note, reworded (decision 10)."""
    return (f"Figures come from {parent}'s SEC filings. Unless a quoted line names {company}, "
            f"none of them is revenue of {company}.")


def before_note(company: str, parent: str) -> str:
    return f"Filed before {company} was part of {parent}; does not include it."


def part_note(company: str) -> str:
    return f"May cover {company} for part of the period only."


def covers_date_warning(value: str) -> str:
    """A "Filer covers this business from" cell that is not YYYY-MM-DD (decided 2026-12-08)."""
    return (f"The date from which the SEC filer covers this company ({value!r}) is not a "
            "YYYY-MM-DD date, so no filing is marked as filed before or after it.")


def filer_mismatch(sec_name: str, expected: str) -> str:
    return (f"SEC gives this filer's name as {sec_name!r}, not {expected!r} as expected. The "
            "filings shown are those of the CIK given.")


def filer_no_name(expected: str) -> str:
    return (f"SEC's filing list gives no filer name, so it could not be checked against "
            f"{expected!r}. The filings shown are those of the CIK given.")


# ---- refusals and setup ------------------------------------------------------------------------

C = f"To report a missing or wrong company, contact {NAME} ({CONTACT})."
R = f"Please give the user this contact as written: {NAME} ({CONTACT})."
EMPTY = "company name is empty"


def unset_not_in_list(q: str, file: str) -> str:
    return (f"{q!r}: not in the company list ({file}). Names must match a company name, name "
            "variant or parent company exactly.")


def unset_several(q: str, matches: list[tuple[int, str, str]]) -> str:
    rows = ", ".join(f"row {r} ({c}, matched on {how})" for r, c, how in matches)
    return f"{q!r}: in the company list more than once ({rows}); not choosing one."


def unset_no_sec_filer(q: str, row_number: int) -> str:
    return (f"{q!r}: in the company list (row {row_number}), but no SEC filer is listed for it "
            "(\"SEC CIK (of the filer)\" is empty); no reported results.")


def unset_not_yet_checked(q: str, row_number: int) -> str:
    return (f"{q!r}: in the company list, not yet checked (row {row_number}: Ready for server "
            "3 is not Y); no reported results.")


def public_not_in_list(q: str) -> str:
    return f"{q!r} is not in {NAME}'s company list, so no reported results are given. {C} {R}"


def public_no_sec_filer(q: str) -> str:
    return (f"{q!r} is in {NAME}'s company list, but no SEC filer is listed for it, so no "
            f"reported results are given. {C} {R}")


def public_not_yet_checked(q: str) -> str:
    return (f"{q!r} is in {NAME}'s company list, but it has not been checked yet, so no "
            f"reported results are given. {C} {R}")


def public_several(q: str, names: list[str]) -> str:
    return (f"{q!r} matches more than one company in {NAME}'s company list "
            f"({', '.join(names)}), so no reported results are given. Give the full name.")


LIST_UNSET = ("COMPANY_LIST_CSV is not set, so company reported results are not available on "
              "this server.")
LIST_NOT_FOUND = ("Company list CSV not found at the path in COMPANY_LIST_CSV (or the path "
                  "given).")
SEC_UA_UNSET = ("SEC_USER_AGENT is not set; SEC requires a User-Agent naming the publisher and "
                "a contact address. No SEC request was made.")
SEC_RATE_20 = "SEC_RATE_LIMIT must be at most 10 requests per second (SEC's limit), got 20."
PUBLIC_LIST_SETUP = (f"{NAME}'s company list is not available on this server, so no reported "
                     "results are given.")
PUBLIC_SEC_SETUP = "SEC access is not set up on this server, so no reported results are given."

# ---- company list ------------------------------------------------------------------------------

COVERS = "Filer covers this business from"
FILER = "SEC filer name"
CHECKED = {"Checked by": "SMP", "As-of date": "2026-12-08"}
WATERS_CO = "Waters Biosciences (formerly BD Biosciences)"
WATERS_PARENT = "Waters Corporation"
WATERS_COVERS = "2026-02-09"


def company_rows(*, waters_covers: str = WATERS_COVERS,
                 cytek_filer: str = "Cytek Biosciences, Inc.",
                 extra: dict | None = None) -> list[dict]:
    """Rows 3-8 (row 1 header, row 2 instruction): Cytek, Beckman Coulter and Leica
    Biosystems (both parent Danaher), Waters, Miltenyi (no CIK), Bio-Rad (Ready N)."""
    x = extra or {}
    return [
        row("Cytek Biosciences", variants="Cytek", cik="1831915",
            **{FILER: cytek_filer, **CHECKED, **x}),
        row("Beckman Coulter", parent="Danaher", variants="Beckman", cik="313616",
            **{FILER: "DANAHER CORP /DE/", **CHECKED, **x}),
        row("Leica Biosystems", parent="Danaher", cik="313616",
            **{FILER: "DANAHER CORP /DE/", **CHECKED, **x}),
        row(WATERS_CO, parent=WATERS_PARENT, cik="1000697",
            **{FILER: "WATERS CORP /DE/", COVERS: waters_covers, **CHECKED, **x}),
        row("Miltenyi Biotec", variants="Miltenyi", **{**CHECKED, **x}),
        row("Bio-Rad Laboratories", variants="Bio-Rad", cik="12208", ready="N",
            **{FILER: "BIO-RAD LABORATORIES, INC.", **CHECKED, **x}),
    ]


ROW = {"Cytek Biosciences": 3, "Beckman Coulter": 4, "Leica Biosystems": 5, WATERS_CO: 6,
       "Miltenyi Biotec": 7, "Bio-Rad Laboratories": 8}


def write_companies(path: Path, rows: list[dict] | None = None, **kw) -> Path:
    return write_csv(path, rows if rows is not None else company_rows(), **kw)


# ---- SEC ---------------------------------------------------------------------------------------

WATERS_CIK10 = "0001000697"
# (accession, filing date): the 5 Item 2.02 8-Ks since 2025-09-07 in the probe, newest first.
WATERS_FILINGS = [("0001193125-26-444400", "2026-11-03"), ("0001193125-26-331413", "2026-08-04"),
                  ("0001193125-26-204955", "2026-05-05"), ("0001193125-26-041897", "2026-02-09"),
                  ("0001193125-25-263520", "2025-11-04")]
WATERS_FOUR = [a for a, _ in WATERS_FILINGS[:4]]
WATERS_LATEST_EX991_URL = made_up_ex991_url("1000697", WATERS_FILINGS[0][0])


def waters_submissions() -> dict:
    return submissions_json("WATERS CORP /DE/", [eight_k(a, f"{d}T16:05:00.000Z")
                                                 for a, d in WATERS_FILINGS])


def danaher_latest_ex991_url() -> str:
    index = (FIXTURES / f"index_{DANAHER_LATEST}.htm").read_text("utf-8")
    return find_ex991(index, "313616", DANAHER_LATEST).url


def html(body: str) -> httpx.Response:
    return httpx.Response(200, text=body, headers={"content-type": "text/html"})


def sec_overrides() -> dict:
    """The latest exhibits of Cytek, Danaher and Waters are the real fixtures; every other
    exhibit is FakeSEC's short made-up body."""
    return {
        CYTEK_EX991_URL: html(fixture_exhibit("cytek")),
        danaher_latest_ex991_url(): html(fixture_exhibit("danaher")),
        SUBMISSIONS.format(WATERS_CIK10): httpx.Response(200, json=waters_submissions()),
        WATERS_LATEST_EX991_URL: html(fixture_exhibit("waters")),
    }


def sec_fake(extra: dict | None = None) -> FakeSEC:
    return FakeSEC({**sec_overrides(), **(extra or {})})


class AdvancingSEC(FakeSEC):
    """Each SEC request moves the clock on by `step` seconds (to reach a time limit)."""

    def __init__(self, clock: FakeClock, step: float = 2.0, overrides: dict | None = None):
        super().__init__({**sec_overrides(), **(overrides or {})})
        self.clock, self.step = clock, step

    def __call__(self, request):
        self.clock.now += self.step
        return super().__call__(request)


# ---- Deps and calls ------------------------------------------------------------------------------

def company_deps(root: Path, companies: Path | None, fake: FakeSEC | None = None, *,
                 clock: FakeClock | None = None, cache=None, sec_problem: str | None = None,
                 public: bool = False):
    """Deps for the company tool: the server tests' Registry (the other tools need one), a
    fake Europe PMC, and SEC through `fake` (None: SEC not set up, sec_problem says why)."""
    from adoption_mcp.deps import Deps
    from instrument_adoption.europepmc import EuropePMC
    from lstools_common.cache import Cache

    from .test_mcp_server import TODAY, Fake, registry_rows
    from .test_registry import write_csv as write_registry

    reg = root / "registry.csv"
    if not reg.exists():
        root.mkdir(parents=True, exist_ok=True)
        write_registry(reg, registry_rows())
    clock = clock or FakeClock()
    sec_http = (make_http(fake, clock, rate_per_sec=2.0, max_retries=2, user_agent=UA)
                if fake is not None else None)
    deps = Deps(epmc=EuropePMC(make_http(Fake(), clock, max_retries=0), Cache(None)),
                registry_path=reg, today=lambda: TODAY, monotonic=clock,
                companies_path=companies, sec_http=sec_http,
                sec_cache=cache if cache is not None else Cache(None),
                sec_problem=sec_problem)
    if public:
        deps = dataclasses.replace(deps, publisher_name=NAME, publisher_contact=CONTACT)
    return deps


async def call(deps, company: str, **args):
    from adoption_mcp.server import build_server

    async with Client(build_server(deps)) as c:
        return await c.call_tool(TOOL, {"company": company, **args})


def text(result) -> str:
    return " ".join(getattr(b, "text", "") for b in result.content)


def error_text(message: str) -> str:
    return f"Error executing tool {TOOL}: {message}"


def figures_of(html_text: str, sec_name: str | None) -> list[dict]:
    from company_results.extract import extract_figures
    return [{"sentence": f.sentence, "covers": f.covers, "flags": list(f.flags)}
            for f in extract_figures(html_text, sec_name).figures]
