"""Load the company list CSV and find a company in it by exact name. Never guesses.

Loader:
- Columns are read BY HEADER NAME (BOM and extra spaces in headers ignored).
- Row 2 is the instruction row and is skipped when it looks like one; otherwise it is
  kept and a warning is raised.
- Every row with a Company is loaded, Ready or not (lookup needs them all).
- "Name variants (old names, abbreviations)" is one cell, split on commas.
- "Notes / doubts", "Legal entity names", "Ambiguous name? (Y/N)" and the two formula
  columns ("Files with SEC?", "CIK 10-digit") are never read.
- "Checked by" and "As-of date" are optional (a warning when the column is missing).
- "SEC filer name" and "Filer covers this business from" are optional with no warning:
  stored on the record (used by filings.py and the MCP tool).
- (TM) and (R) are stripped and spaces collapsed (clean_text, as in the Registry).
- The path comes from COMPANY_LIST_CSV or the path argument; there is no sample fallback.
- The load result names its file (source_file: file name only, never the path).
- "SEC CIK (of the filer)" is kept as written; cik10() checks it is 1-10 ASCII digits and
  pads it to 10 for SEC.

Lookup: exact match, ignoring case, extra spaces and (TM)/(R), on Company or a name
variant; "Parent company" is used only when no Company or variant matches. No fuzzy,
partial or punctuation-insensitive matching.

status (checked in this order):
  "not_in_list"      - no row matches
  "several_matches"  - more than one row matched the same way; all listed, none picked
  "no_sec_filer"     - the only matching row has no "SEC CIK (of the filer)"
  "not_yet_checked"  - the only matching row has Ready = N
  "ready"            - the only matching row has a CIK and Ready = Y (company set)

parent_note is set on every lookup that finds one row with a "Parent company".
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from instrument_adoption.registry import clean_text
from lstools_common.config import ConfigError, env

from .settings import ENV_COMPANIES_CSV

COL_COMPANY = "Company"
COL_PARENT = "Parent company"
COL_CIK = "SEC CIK (of the filer)"
COL_VARIANTS = "Name variants (old names, abbreviations)"
COL_READY = "Ready for server 3? - formula"
COL_CHECKED_BY = "Checked by"
COL_AS_OF = "As-of date"
COL_SEC_FILER_NAME = "SEC filer name"
COL_FILER_COVERS_FROM = "Filer covers this business from"
COL_NOTES = "Notes / doubts"  # never read; named so tests can fill it

REQUIRED_COLUMNS = (COL_COMPANY, COL_PARENT, COL_CIK, COL_VARIANTS, COL_READY)
OPTIONAL_COLUMNS = (COL_CHECKED_BY, COL_AS_OF)              # warned about when missing
SILENT_OPTIONAL_COLUMNS = (COL_SEC_FILER_NAME, COL_FILER_COVERS_FROM)  # None when missing

# Same markers as the Registry's instruction row (copied, not imported).
INSTRUCTION_MARKERS = ("you fill in", "do not edit")

NOT_IN_LIST = "not_in_list"
SEVERAL_MATCHES = "several_matches"
NO_SEC_FILER = "no_sec_filer"
NOT_YET_CHECKED = "not_yet_checked"
READY = "ready"


class CompaniesError(RuntimeError):
    pass


@dataclass(frozen=True)
class Company:
    """One company row; sec_filer_name / filer_covers_from: "" = empty cell, None = no column (Part 2: treat both as "no value")."""

    name: str
    parent: str = ""
    variants: tuple[str, ...] = ()
    cik: str = ""
    ready: bool = False
    row_number: int = 0  # 1-based spreadsheet row (header = row 1)
    checked_by: str = ""
    as_of_date: str = ""
    sec_filer_name: str | None = None
    filer_covers_from: str | None = None

    @property
    def all_names(self) -> tuple[str, ...]:
        """Company name followed by variants, de-duplicated ignoring case."""
        seen: set[str] = set()
        out: list[str] = []
        for term in (self.name, *self.variants):
            key = _key(term)
            if key and key not in seen:
                seen.add(key)
                out.append(term)
        return tuple(out)


@dataclass
class CompaniesLoad:
    companies: list[Company] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source_file: str = ""  # file name only, never a path (it may be a personal folder)


_CIK_DIGITS = re.compile(r"[0-9]{1,10}")  # ASCII only: str.isdigit() also accepts "١٢٣"


def cik10(cik: str) -> str | None:
    """The CIK padded to 10 digits, or None unless it is 1-10 ASCII digits. Company.cik
    itself is kept as written."""
    return cik.zfill(10) if _CIK_DIGITS.fullmatch(cik or "") else None


@dataclass
class CompanyLookup:
    query: str
    status: str
    company: Company | None = None  # only when status is "ready"
    matches: list[dict] = field(default_factory=list)  # row, company, matched_on
    parent_note: str | None = None


# ---- helpers (patterns copied from instrument_adoption.registry, not imported) ----------

def _norm_header(h: str) -> str:
    return re.sub(r"\s+", " ", h.replace("﻿", "")).strip()


def _is_yes(value: str) -> bool:
    return clean_text(value).upper() in {"Y", "YES"}


def _key(text: str) -> str:
    return clean_text(text).casefold()


def _split_variants(cell: str) -> tuple[str, ...]:
    return tuple(v for v in (clean_text(p) for p in (cell or "").split(",")) if v)


# ---- loader ------------------------------------------------------------------------------

def resolve_companies_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path).expanduser()
    raw = env(ENV_COMPANIES_CSV)
    if raw is None:
        raise ConfigError(f"Environment variable {ENV_COMPANIES_CSV} is not set.")
    return Path(raw).expanduser()


def load_companies(path: str | Path | None = None) -> CompaniesLoad:
    csv_path = resolve_companies_path(path)
    if not csv_path.is_file():
        # never the path itself: it may be a personal folder
        raise CompaniesError(f"Company list CSV not found at the path in {ENV_COMPANIES_CSV} "
                             "(or the path given).")

    result = CompaniesLoad(source_file=csv_path.name)
    with csv_path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        try:
            raw_header = next(reader)
        except StopIteration as exc:
            raise CompaniesError("Company list CSV is empty.") from exc
        header = [_norm_header(h) for h in raw_header]
        missing = [c for c in REQUIRED_COLUMNS if c not in header]
        if missing:
            raise CompaniesError(f"Company list CSV is missing columns: {missing}")
        idx = {name: header.index(name) for name in header if name}
        for col in OPTIONAL_COLUMNS:
            if col not in idx:
                result.warnings.append(f"column {col!r} not found; it will be empty in results")

        def cell(row: list[str], col: str) -> str:
            i = idx.get(col)
            return row[i] if i is not None and i < len(row) else ""

        def optional(row: list[str], col: str) -> str | None:
            return clean_text(cell(row, col)) if col in idx else None

        for line_no, row in enumerate(reader, start=2):
            if not any(c.strip() for c in row):
                continue
            if line_no == 2:
                joined = " ".join(row).lower()
                if any(m in joined for m in INSTRUCTION_MARKERS):
                    continue
                result.warnings.append(
                    "row 2 does not look like the instruction row; it was kept as data")

            name = clean_text(cell(row, COL_COMPANY))
            if not name:
                continue
            result.companies.append(Company(
                name=name,
                parent=clean_text(cell(row, COL_PARENT)),
                variants=_split_variants(cell(row, COL_VARIANTS)),
                cik=clean_text(cell(row, COL_CIK)),
                ready=_is_yes(cell(row, COL_READY)),
                row_number=line_no,
                checked_by=clean_text(cell(row, COL_CHECKED_BY)),
                as_of_date=clean_text(cell(row, COL_AS_OF)),
                sec_filer_name=optional(row, COL_SEC_FILER_NAME),
                filer_covers_from=optional(row, COL_FILER_COVERS_FROM),
            ))
    return result


# ---- lookup ------------------------------------------------------------------------------

def parent_note(company: Company) -> str | None:
    if not company.parent:
        return None
    return (f"Figures come from {company.parent}'s SEC filings. Unless a quoted line names "
            f"{company.name}, none of them is revenue of {company.name}.")


def lookup_company(query: str, companies: list[Company]) -> CompanyLookup:
    """companies should come from load_companies (all rows, Ready or not)."""
    want = _key(query)
    hits: list[tuple[Company, str]] = []
    if want:
        for c in companies:
            for term in c.all_names:
                if _key(term) == want:
                    hits.append((c, "company" if term == c.name else f"variant {term!r}"))
                    break
        if not hits:
            hits = [(c, f"parent {c.parent!r}") for c in companies
                    if c.parent and _key(c.parent) == want]
    matches = [{"row": c.row_number, "company": c.name, "matched_on": how} for c, how in hits]

    if not hits:
        return CompanyLookup(query, NOT_IN_LIST)
    if len(hits) > 1:
        return CompanyLookup(query, SEVERAL_MATCHES, None, matches)
    found = hits[0][0]
    if not found.cik:
        status = NO_SEC_FILER
    elif not found.ready:
        status = NOT_YET_CHECKED
    else:
        status = READY
    return CompanyLookup(query, status, found if status == READY else None, matches,
                         parent_note(found))
