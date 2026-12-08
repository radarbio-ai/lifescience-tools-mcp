"""Choice of earnings filings and their EX-99.1 (company reported results, Part 2). No mcp.

Rules (decided 2026-12-07/08):
- Form 8-K (never 8-K/A) whose submissions "items" field lists 2.02 (split on commas, exact).
- The 4 most recent by acceptanceDateTime, kept as filed: no skip rule (a January
  pre-announcement counts like any other). Each result carries filing date and report date.
- filings.recent only: the overflow files listed in filings.files are not fetched.
- Exhibit: the EX-99.1 row of the filing index, linked under this filing's own folder.
- Filer check: SEC's "name" compared exactly with the row's "SEC filer name"; a mismatch (or no
  name from SEC) is a warning. "" and None in that column are the same: no value, no check.
- "Filer covers this business from" is carried on the result, with the accession of the first
  Item 2.02 8-K filed after it (by filing date, from the whole recent list, not only the four
  chosen; Part 4). A value that is not a YYYY-MM-DD date has no first filing after it.

Company status: "found" | "nothing_found" (SEC answered: no such filing) |
"unavailable" (the call failed) | "rejected" (local check; no request made).
"""

from __future__ import annotations

import datetime as dt
import html as html_lib
import re
from dataclasses import dataclass, field

from . import settings
from .companies import Company, cik10
from .edgar import FETCHED, REFUSED_EARLIER, REJECTED, UNAVAILABLE, Edgar

FOUND = "found"
NOTHING_FOUND = "nothing_found"

NO_EX991 = "no EX-99.1 linked under this filing in the filing index"
NO_EARNINGS = "no Form 8-K with Item 2.02 in SEC's recent filings list"

_RECENT_KEYS = ("accessionNumber", "form", "items", "acceptanceDateTime", "filingDate",
                "reportDate", "primaryDocument")
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


@dataclass(frozen=True)
class Filing:
    accession: str
    form: str
    filing_date: str
    report_date: str
    accepted: str                 # acceptanceDateTime, as SEC gives it
    items: tuple[str, ...]
    primary_document: str


@dataclass(frozen=True)
class Exhibit:
    filename: str
    url: str


@dataclass
class FilingResult:
    filing: Filing
    exhibit_status: str           # fetched | unavailable | rejected
    exhibit_url: str | None = None
    exhibit_text: str | None = None
    reason: str | None = None


@dataclass
class CompanyFilings:
    company: str
    cik10: str | None
    status: str                   # found | nothing_found | unavailable | rejected
    reason: str | None = None
    sec_name: str | None = None
    warnings: list[str] = field(default_factory=list)
    filer_covers_from: str | None = None
    # accession of the earliest Item 2.02 8-K filed after filer_covers_from (it may not be
    # among the chosen filings); None when there is none or the value is not a date
    first_filing_after_covers_from: str | None = None
    filings: list[FilingResult] = field(default_factory=list)
    # True when every chosen filing was attempted (a 404 on one still counts as attempted);
    # also True for nothing_found. False for unavailable / rejected, and for "found" when
    # SEC refused partway (decided 2026-12-08).
    complete: bool = False


# ---- choice of filings ----------------------------------------------------------------------

def _recent(data: object) -> dict[str, list]:
    """filings.recent, checked: every needed column is a list, all of one length."""
    try:
        recent = data["filings"]["recent"]  # type: ignore[index]
        cols = {k: recent[k] for k in _RECENT_KEYS}
    except (KeyError, TypeError) as exc:
        raise ValueError("submissions answer lacks filings.recent or one of its columns "
                         f"({exc})") from exc
    lengths = {len(v) for v in cols.values() if isinstance(v, list)}
    if len(lengths) != 1 or not all(isinstance(v, list) for v in cols.values()):
        raise ValueError("submissions filings.recent columns are not lists of one length")
    return cols


def earnings_filings(data: dict, *,
                     limit: int | None = settings.FILINGS_PER_COMPANY) -> list[Filing]:
    """The Item 2.02 8-Ks, newest first by acceptance time; the first `limit` (None: all)."""
    # filings.recent only; overflow files (filings.files) not fetched. SEC keeps at least a
    # year of filings in recent, far more than the 4 earnings 8-Ks needed.
    cols = _recent(data)
    out: list[Filing] = []
    for i in range(len(cols["accessionNumber"])):
        items = tuple(p.strip() for p in str(cols["items"][i] or "").split(",") if p.strip())
        if cols["form"][i] != settings.EARNINGS_FORM or settings.EARNINGS_ITEM not in items:
            continue
        out.append(Filing(
            accession=str(cols["accessionNumber"][i]), form=str(cols["form"][i]),
            filing_date=str(cols["filingDate"][i] or ""),
            report_date=str(cols["reportDate"][i] or ""),
            accepted=str(cols["acceptanceDateTime"][i] or ""), items=items,
            primary_document=str(cols["primaryDocument"][i] or "")))
    # ISO timestamps of one format sort as text; the sort is stable for equal times
    out.sort(key=lambda f: f.accepted, reverse=True)
    return out[:limit]


# ---- EX-99.1 from the filing index ------------------------------------------------------------

def _text(cell: str) -> str:
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", cell)).split())


def find_ex991(index_html: str, cik: str, accession: str) -> Exhibit | None:
    """The first EX-99.1 row (Type column, exact) whose link is a plain file directly under
    /Archives/edgar/data/<cik>/<accession-no-dashes>/; None otherwise."""
    c10 = cik10(cik)
    if c10 is None:
        return None
    folder = f"/Archives/edgar/data/{int(c10)}/{accession.replace('-', '')}/"
    for table in re.findall(r'<table[^>]*class="tableFile"[^>]*>(.*?)</table>', index_html,
                            re.S | re.I):
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S | re.I)
        if not rows:
            continue
        heads = [_text(h) for h in re.findall(r"<th[^>]*>(.*?)</th>", rows[0], re.S | re.I)]
        if "Document" not in heads or "Type" not in heads:
            continue
        doc_col, type_col = heads.index("Document"), heads.index("Type")
        for row in rows[1:]:
            cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)
            if len(cells) <= max(doc_col, type_col):
                continue
            if _text(cells[type_col]) != settings.EXHIBIT_TYPE:
                continue
            m = re.search(r'href="([^"]*)"', cells[doc_col], re.I)
            href = html_lib.unescape(m.group(1)) if m else ""
            name = href[len(folder):] if href.startswith(folder) else ""
            if _FILENAME.fullmatch(name):
                return Exhibit(name, settings.SEC_SITE + folder + name)
    return None


# ---- filer check ------------------------------------------------------------------------------

def filer_name_warning(sec_name: str | None, row_value: str | None) -> str | None:
    if not row_value:  # "" (empty cell) and None (no column): no value, no check
        return None
    if sec_name == row_value:
        return None
    if not sec_name:
        return (f"SEC's filing list gives no filer name, so it could not be checked against "
                f"{row_value!r}. The filings shown are those of the CIK given.")
    return (f"SEC gives this filer's name as {sec_name!r}, not {row_value!r} as expected. The "
            "filings shown are those of the CIK given.")


# ---- "Filer covers this business from" -----------------------------------------------------------

_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def iso_date(value: str | None) -> str | None:
    """value when it is a real YYYY-MM-DD date, else None."""
    if not value or not _ISO_DATE.fullmatch(value):
        return None
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        return None
    return value


def first_filing_after(filings: list[Filing], covers_from: str | None) -> str | None:
    """Accession of the earliest filing (by filing date) filed after covers_from."""
    day = iso_date(covers_from)
    if day is None:
        return None
    after = [f for f in filings if iso_date(f.filing_date) and f.filing_date > day]
    return min(after, key=lambda f: (f.filing_date, f.accepted)).accession if after else None


# ---- one company ------------------------------------------------------------------------------

def _one(edgar: Edgar, c10: str, f: Filing) -> FilingResult:
    idx = edgar.index(c10, f.accession)
    if idx.status != FETCHED:
        return FilingResult(f, idx.status, reason=idx.reason)
    ex = find_ex991(idx.value, c10, f.accession)
    if ex is None:
        return FilingResult(f, UNAVAILABLE, reason=NO_EX991)
    doc = edgar.document(c10, f.accession, ex.filename)
    if doc.status != FETCHED:
        return FilingResult(f, doc.status, ex.url, reason=doc.reason)
    return FilingResult(f, FETCHED, ex.url, doc.value)


def fetch_company_filings(edgar: Edgar, company: Company) -> CompanyFilings:
    out = CompanyFilings(company=company.name, cik10=cik10(company.cik), status=REJECTED,
                         filer_covers_from=company.filer_covers_from)
    if out.cik10 is None:
        out.reason = f"rejected (local check): CIK {company.cik!r} is not 1-10 digits"
        return out
    sub = edgar.submissions(out.cik10)
    if sub.status != FETCHED:
        out.status, out.reason = sub.status, sub.reason
        return out
    try:
        every = earnings_filings(sub.value, limit=None)
    except ValueError as exc:
        out.status, out.reason = UNAVAILABLE, f"unexpected answer from SEC: {exc}"
        return out
    chosen = every[:settings.FILINGS_PER_COMPANY]
    out.first_filing_after_covers_from = first_filing_after(every, company.filer_covers_from)
    out.sec_name = sub.value.get("name")
    if (w := filer_name_warning(out.sec_name, company.sec_filer_name)) is not None:
        out.warnings.append(w)
    if not chosen:
        out.status, out.reason, out.complete = NOTHING_FOUND, NO_EARNINGS, True
        return out
    out.status = FOUND
    refused_after: int | None = None  # filings attempted before SEC refused
    for i, f in enumerate(chosen):
        if edgar.refused:
            # no request, and no cache read either, so "the rest are unavailable" stays true
            if refused_after is None:
                refused_after = i
            out.filings.append(FilingResult(f, UNAVAILABLE, reason=REFUSED_EARLIER))
            continue
        result = _one(edgar, out.cik10, f)
        out.filings.append(result)
        if edgar.refused and result.exhibit_status != FETCHED:
            refused_after = i  # refused while fetching this filing
    if refused_after is None:
        out.complete = True
    else:
        out.reason = (f"SEC refused after {refused_after} of {len(chosen)} filings; "
                      "the rest are unavailable")
    return out
