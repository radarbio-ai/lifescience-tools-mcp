"""get_company_reported_results as a plain function (no mcp import), returning a JSON-ready dict.

Company reported results, Part 4 (method "company 1.0"; agreed 2026-12-07/08):
- The company is looked up in the company list (COMPANY_LIST_CSV) by exact name, variant or
  parent company. Only status "ready" goes to SEC; not_in_list, several_matches, no_sec_filer
  and not_yet_checked are refused (InputError) before any SEC request.
- For a ready company: its 4 most recent Item 2.02 8-Ks (filings.py) and, from each EX-99.1,
  the revenue sentences (extract.py), quoted exactly. Nothing is calculated. A period is named
  only by the filing's own text.
- A row with a parent: parent_note on every result. A row with "Filer covers this business
  from": filings on or before that date are noted as not including the business; the first
  Item 2.02 8-K after it as covering it for part of the period only.
- Publisher name and contact set: no company-list internals (file name, row numbers, "Ready",
  Checked by / As-of values; list warnings are logged), refusals of a company not covered end
  with the contact and relay sentences, and tell_user (the parent note) is the last key.
- Setup faults (company list or SEC not set up) are refused without a contact sentence.
- Time limit: the Budget is asked before each SEC request (edgar.Edgar before_call); filings
  not fetched are "unavailable", the result is incomplete and says to call again.
"""

from __future__ import annotations

import csv
import logging

from company_results import settings as co_settings
from company_results.companies import (
    NO_SEC_FILER,
    NOT_IN_LIST,
    NOT_YET_CHECKED,
    SEVERAL_MATCHES,
    CompaniesError,
    CompaniesLoad,
    Company,
    CompanyLookup,
    load_companies,
    lookup_company,
)
from company_results.edgar import FETCHED, Edgar, index_url
from company_results.extract import (
    NOTE_GROWTH_ONLY,
    NOTE_QUOTED,
    NOTE_TABLES_NOT_READ,
    extract_figures,
)
from company_results.filings import CompanyFilings, fetch_company_filings, iso_date

from . import publisher as pub
from .budget import Budget
from .deps import Deps
from .publisher import Publisher
from .tools import TELL_USER_RULE, InputError, NotCovered

log = logging.getLogger(__name__)

TOOL = "get_company_reported_results"

# ---- what the model reads in tools/list and the instructions ---------------------------------

TITLE = "Show a company's revenue sentences from SEC earnings releases"
_DESCRIPTION = (
    "Finds a company in {where} by exact name, name variant or parent company (case and TM/R "
    "symbols ignored; no partial names) and, for a checked company with an SEC filer, shows its "
    "4 most recent SEC Form 8-K earnings filings (Item 2.02): filing date, report date, link, "
    "and each sentence of the EX-99.1 press release that gives revenue or sales with a dollar "
    "amount, quoted exactly, with what it covers (company total, a named segment, or unclear) "
    "and its flags (core, organic, non-GAAP, constant currency, currency-neutral, prior year "
    "comparable, guidance). Tables are not read. Nothing is calculated, summed or compared. "
    "Refused for a company not in the list, matching more than one company, with no SEC filer "
    "listed, or not yet checked. Filings not fetched within the time limit are unavailable, "
    "never empty.")
FIELD_UNSET = "Company name, name variant or parent company (exact; case ignored)"
TIME_FIELD = "Seconds after which no new SEC request starts"
_SERVER = ("Also: sentences giving revenue, quoted from the SEC earnings releases (Form 8-K, Item "
           "2.02, EX-99.1) of companies in {where}.")
# Separate from the price/adoption REPORTING_RULES (tools.py).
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


def _where(publisher: Publisher) -> str:
    return publisher.company_list if publisher.contactable else "the company list"


def description(publisher: Publisher) -> str:
    return _DESCRIPTION.format(where=_where(publisher))


def company_field(publisher: Publisher) -> str:
    if not publisher.contactable:
        return FIELD_UNSET
    return (f"Company name, for example \"Cytek Biosciences\". Must match a company, name "
            f"variant or parent company in {publisher.company_list} exactly (case ignored).")


def company_text(publisher: Publisher) -> str:
    """Inserted into the server instructions straight after the server sentence."""
    return f"{_SERVER.format(where=_where(publisher))} {COMPANY_RULES}"


def reporting_rules(publisher: Publisher) -> str:
    return f"{COMPANY_RULES} {TELL_USER_RULE}" if publisher.contactable else COMPANY_RULES


# ---- refusals and setup messages -------------------------------------------------------------

EMPTY = "company name is empty"
LIST_UNSET = (f"{co_settings.ENV_COMPANIES_CSV} is not set, so company reported results are not "
              "available on this server.")
PUBLIC_SEC_SETUP = "SEC access is not set up on this server, so no reported results are given."
# Fallback only: from_env always sets Deps.sec_problem (company_results.edgar's own message).
SEC_UNSET = "SEC is not set up on this server; no SEC request was made."


def _public_list_setup(publisher: Publisher) -> str:
    return (f"{publisher.company_list} is not available on this server, so "
            f"{pub.NO_REPORTED_RESULTS}.")


def _load(deps: Deps) -> CompaniesLoad:
    """The company list, or InputError with a setup message (never a contact sentence)."""
    publisher = deps.publisher
    if deps.companies_path is None:
        if publisher.contactable:
            log.warning("%s is not set", co_settings.ENV_COMPANIES_CSV)
            raise InputError(_public_list_setup(publisher))
        raise InputError(LIST_UNSET)
    try:
        return load_companies(deps.companies_path)
    except CompaniesError as exc:
        problem = str(exc)                      # never holds the path
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        problem = f"Company list CSV cannot be read ({type(exc).__name__})."
    if publisher.contactable:
        log.warning("company list: %s", problem)
        raise InputError(_public_list_setup(publisher))
    raise InputError(problem)


def _refuse(r: CompanyLookup, load: CompaniesLoad, query: str, publisher: Publisher) -> None:
    """InputError for every status but ready."""
    q = f"{query!r}"
    if publisher.contactable:
        names = publisher.company_list
        tail = pub.NO_REPORTED_RESULTS
        if r.status == NOT_IN_LIST:
            raise NotCovered(publisher, f"{q} is not in {names}, so {tail}.", what="company")
        if r.status == SEVERAL_MATCHES:
            raise InputError(publisher.several_matches(
                query, [m["company"] for m in r.matches], tail, what="company"))
        if r.status == NO_SEC_FILER:
            raise NotCovered(publisher, f"{q} is in {names}, but no SEC filer is listed for it, "
                                        f"so {tail}.", what="company")
        if r.status == NOT_YET_CHECKED:
            raise NotCovered(publisher, f"{q} is in {names}, but it has not been checked yet, "
                                        f"so {tail}.", what="company")
        return
    if r.status == NOT_IN_LIST:
        raise InputError(f"{q}: not in the company list ({load.source_file}). Names must match a "
                         "company name, name variant or parent company exactly.")
    if r.status == SEVERAL_MATCHES:
        rows = ", ".join(f"row {m['row']} ({m['company']}, matched on {m['matched_on']})"
                         for m in r.matches)
        raise InputError(f"{q}: in the company list more than once ({rows}); not choosing one.")
    if r.status == NO_SEC_FILER:
        raise InputError(f"{q}: in the company list (row {r.matches[0]['row']}), but no SEC filer "
                         "is listed for it (\"SEC CIK (of the filer)\" is empty); no reported "
                         "results.")
    if r.status == NOT_YET_CHECKED:
        raise InputError(f"{q}: in the company list, not yet checked (row {r.matches[0]['row']}: "
                         "Ready for server 3 is not Y); no reported results.")


# ---- result ----------------------------------------------------------------------------------

NOTE_CHOICE = (f"The {co_settings.FILINGS_PER_COMPANY} most recent Form 8-K filings with Item "
               f"{co_settings.EARNINGS_ITEM}, newest first, as filed.")
NOTE_REPORT_DATE = ("report_date is the 8-K's date of report (the earliest event reported), not "
                    "the end of a period.")
# Part 3's fixed notes, given once for all filings rather than per filing.
FIXED_EXTRACT_NOTES = (NOTE_QUOTED, NOTE_TABLES_NOT_READ, NOTE_GROWTH_ONLY)
TOP_NOTES = (NOTE_CHOICE, NOTE_REPORT_DATE, *FIXED_EXTRACT_NOTES)


def covers_date_warning(value: str) -> str:
    return (f"The date from which the SEC filer covers this company ({value!r}) is not a "
            "YYYY-MM-DD date, so no filing is marked as filed before or after it.")


def _coverage_note(company: Company, cf: CompanyFilings, filing) -> str | None:
    day = iso_date(company.filer_covers_from)
    if day is None or iso_date(filing.filing_date) is None:
        return None
    owner = company.parent or cf.sec_name or "the SEC filer"
    if filing.filing_date <= day:
        return f"Filed before {company.name} was part of {owner}; does not include it."
    if filing.accession == cf.first_filing_after_covers_from:
        return f"May cover {company.name} for part of the period only."
    return None


def _filings(company: Company, cf: CompanyFilings) -> list[dict]:
    out = []
    for fr in cf.filings:
        f = fr.filing
        entry = {"filing_date": f.filing_date, "report_date": f.report_date,
                 "link": fr.exhibit_url or index_url(cf.cik10, f.accession),
                 "exhibit": fr.exhibit_status}
        notes = [n for n in [_coverage_note(company, cf, f)] if n]
        if fr.exhibit_status == FETCHED and fr.exhibit_text is not None:
            ex = extract_figures(fr.exhibit_text, cf.sec_name)
            entry["figures"] = [{"sentence": x.sentence, "covers": x.covers,
                                 "flags": list(x.flags)} for x in ex.figures]
            entry["notes"] = notes + [n for n in ex.notes if n not in FIXED_EXTRACT_NOTES]
            entry["warnings"] = ex.warnings
        else:
            entry["reason"] = fr.reason
            entry["notes"] = notes
        out.append(entry)
    return out


def _next_step(deps: Deps) -> str:
    where = ("in the cache file" if deps.cache_is_persistent
             else "in memory while this server runs")
    return (f"Call again with the same arguments: SEC documents already fetched are kept {where} "
            "and come back without a new request.")


def get_company_reported_results(deps: Deps, query: str, budget: Budget) -> dict:
    if not query or not query.strip():
        raise InputError(EMPTY)
    publisher = deps.publisher
    public = publisher.contactable
    load = _load(deps)
    r = lookup_company(query, load.companies)
    _refuse(r, load, query, publisher)
    company = r.company
    if deps.sec_http is None:
        if public:
            log.warning("SEC: %s", deps.sec_problem or SEC_UNSET)
            raise InputError(PUBLIC_SEC_SETUP)
        raise InputError(deps.sec_problem or SEC_UNSET)

    cf = fetch_company_filings(Edgar(deps.sec_http, deps.sec_cache, budget.before_call), company)

    out: dict = {"query": query, "status": r.status, "company": company.name,
                 "matched_on": r.matches[0]["matched_on"], "parent": company.parent or None}
    if r.parent_note:
        out["parent_note"] = r.parent_note
    if public:
        for w in load.warnings:
            log.warning("company list: %s", w)
    else:
        out["company_list"] = {"file": load.source_file, "row": company.row_number,
                               "checked_by": company.checked_by,
                               "as_of_date": company.as_of_date}
        if load.warnings:
            out["company_list_warnings"] = load.warnings
    out["sec_filer"] = {"cik": cf.cik10, "name_at_sec": cf.sec_name}
    out["method_version"] = co_settings.METHOD_VERSION
    out["filings_status"] = cf.status
    if cf.reason is not None:
        out["reason"] = cf.reason
    out["complete"] = cf.complete and budget.complete
    notes = list(TOP_NOTES)
    if budget.calls_skipped:
        notes.insert(0, f"{budget.calls_skipped} SEC request(s) not made: time limit of "
                        f"{budget.seconds:g} s reached. Those filings are unavailable, not "
                        "empty.")
    out["notes"] = notes
    warnings = list(cf.warnings)
    covers = company.filer_covers_from
    if covers and iso_date(covers) is None:
        warnings.append(covers_date_warning(covers))
    out["warnings"] = warnings
    out["filings"] = _filings(company, cf)
    out["reporting_rules"] = reporting_rules(publisher)
    out["time_limit_seconds"] = budget.seconds
    if budget.calls_skipped:
        out["next_step"] = _next_step(deps)
    if public and r.parent_note:
        out["tell_user"] = r.parent_note  # last key: the text the model is to pass on
    return out
