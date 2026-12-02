"""Release check of every Ready Registry row: years, flags, family overlap, plan and resume
rules. Pure functions, no I/O; scripts/check_ready_rows.py does the calls and the files.

Internal check only. The ratios here (count / baseline, BROAD / STRICT, member / family) decide
which rows a person looks at; they are never reported as results. In particular the baseline is
not a superset of a product's papers, so count / baseline is not a share.

Every flag is "yes", "no" or "not checked". A missing count (unavailable or rejected) gives
"not checked" unless the counts that are there already give "yes"; it never gives "no".

Family overlap (papers counted on both a family row and a member row):
  F1 bound - the smaller of the two counts; the overlap cannot be larger.
  F1 exact - the same, when every member name holds one of the family's STRICT terms, so
             every member paper is also a family paper.
  F3       - Europe PMC's count for (family AND member). The joined clauses can pass 1,500
             characters, so phrases that hold another phrase of the same clause are dropped.
F1 exact and F3 assume that a paper matching a phrase also matches any shorter phrase inside it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from . import queries
from .europepmc import METHOD_VERSION, CountOutcome
from .families import FamilyLink
from .names import phrase_in
from .registry import Product, RegistryLoad
from .settings import is_instrument_type

# ---- agreed thresholds (2 Dec 2026, before any run) ---------------------------------------
VERY_LARGE_SHARE = 0.10     # very large: count / baseline of the same year above this
BROAD_STRICT_FACTOR = 3     # BROAD above this many times STRICT (or STRICT 0 with BROAD > 0)
OVERLAP_SHARE = 0.50        # overlap: member / family above this ...
OVERLAP_MIN_FAMILY = 20     # ... and the family count at least this

# ---- years --------------------------------------------------------------------------------
BASE_YEARS = (2024, 2025)
RECENT_LAUNCH_FROM = 2025   # rows launched in or after this year ...
RECENT_EXTRA_YEAR = 2026    # ... are also counted in this one

YES, NO, NOT_CHECKED = "yes", "no", "not checked"
NOT_DEFINED = "not_defined"  # no STRICT terms: there is no query, so no outcome
FLAGS = ("zero", "very_large", "broad_vs_strict", "pre_launch", "rejected", "unavailable")


def thresholds_unset() -> list[str]:
    """Names of the thresholds that have no value; nothing may run until this is empty."""
    return [n for n in ("VERY_LARGE_SHARE", "BROAD_STRICT_FACTOR", "OVERLAP_SHARE",
                        "OVERLAP_MIN_FAMILY") if globals()[n] is None]


def thresholds_text() -> str:
    return (f"zero: count 0 at/after launch, partial years excepted; "
            f"very large: count / baseline > {VERY_LARGE_SHARE:.0%}; "
            f"BROAD vs STRICT: BROAD > {BROAD_STRICT_FACTOR} x STRICT, or STRICT 0 with BROAD > 0; "
            f"pre-launch: any hit before the launch year; "
            f"overlap: member / family > {OVERLAP_SHARE:.0%} and family >= {OVERLAP_MIN_FAMILY}")


def any_of(values: Iterable[str]) -> str:
    values = list(values)
    if YES in values:
        return YES
    return NOT_CHECKED if NOT_CHECKED in values else NO


# ---- what is checked ------------------------------------------------------------------------

def rows_to_check(load: RegistryLoad) -> list[Product]:
    """Ready rows the adoption tools cover (Instrument only, when the column exists)."""
    return [p for p in load.products
            if p.ready and (not load.has_product_type or is_instrument_type(p.product_type))]


def years_for(product: Product, base_years: Sequence[int]) -> tuple[int, ...]:
    years = set(base_years)
    if product.launch_year is not None and product.launch_year >= RECENT_LAUNCH_FROM:
        years.add(RECENT_EXTRA_YEAR)
    return tuple(sorted(years))


def baseline_query(term: str, year: int) -> str:
    return queries.for_year(queries.baseline_clause(term), year)


# ---- one row, one year ------------------------------------------------------------------------

@dataclass(frozen=True)
class Line:
    product: Product
    year: int
    partial: bool
    strict: CountOutcome | None   # None: not defined (no STRICT terms)
    broad: CountOutcome | None    # equal to strict when the two are one query
    baseline: CountOutcome
    method_version: str
    finished_at: str

    @property
    def one_query(self) -> bool:
        return queries.build_clauses(self.product).strict_equals_broad

    @property
    def pre_launch(self) -> bool:
        return self.product.launch_year is not None and self.year < self.product.launch_year

    def measured(self) -> list[tuple[str, CountOutcome]]:
        """STRICT, and BROAD when it is a query of its own."""
        cells = [("STRICT", self.strict)]
        if not self.one_query:
            cells.append(("BROAD", self.broad))
        return [(k, o) for k, o in cells if o is not None]


def is_finished(line: Line) -> bool:
    """Nothing to fetch again: every count is counted or rejected."""
    return not any(o is not None and o.status == "unavailable"
                   for o in (line.strict, line.broad, line.baseline))


@dataclass
class RowFlags:
    values: dict[str, str]
    hits: list[str] = field(default_factory=list)   # "zero: STRICT", ...
    notes: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "; ".join(self.hits)


def _ratio(n: int | None, of: int | None) -> float | None:
    return n / of if n is not None and of else None


def _rejected_by(reason: str | None) -> str:
    return "local check" if (reason or "").startswith("rejected (local check)") else "Europe PMC"


def _zero(line: Line, n: int | None) -> str:
    if n is None:
        return NOT_CHECKED
    if n > 0 or line.pre_launch or line.partial:
        return NO
    return NOT_CHECKED if line.product.launch_year is None else YES


def _very_large(line: Line, n: int | None) -> str:
    ratio = _ratio(n, line.baseline.count)
    if ratio is None:
        return NOT_CHECKED
    return YES if ratio > VERY_LARGE_SHARE else NO


def _pre_launch(line: Line, n: int | None) -> str:
    if line.product.launch_year is None:
        return NOT_CHECKED
    if not line.pre_launch:
        return NO
    if n is None:
        return NOT_CHECKED
    return YES if n > 0 else NO


def _broad_vs_strict(line: Line) -> str:
    if line.one_query:
        return NO
    s = line.strict.count if line.strict else None
    b = line.broad.count if line.broad else None
    if s is None or b is None:
        return NOT_CHECKED
    return YES if (b > BROAD_STRICT_FACTOR * s if s else b > 0) else NO


def row_flags(line: Line) -> RowFlags:
    cells = line.measured()
    out = RowFlags({})

    for key, label, rule in (("zero", "zero", _zero), ("very_large", "very large", _very_large),
                             ("pre_launch", "pre-launch hits", _pre_launch)):
        results = {name: rule(line, o.count) for name, o in cells}
        out.values[key] = any_of(results.values())
        if out.values[key] == YES:
            out.hits.append(f"{label}: " + ", ".join(n for n, v in results.items() if v == YES))

    out.values["broad_vs_strict"] = _broad_vs_strict(line)
    if out.values["broad_vs_strict"] == YES:
        out.hits.append("BROAD vs STRICT")

    asked = [*cells, ("baseline", line.baseline)]
    out.values["rejected"] = any_of(
        {"rejected": YES, "unavailable": NOT_CHECKED}.get(o.status, NO) for _, o in asked)
    out.values["unavailable"] = any_of(YES if o.status == "unavailable" else NO for _, o in asked)
    out.hits += [f"rejected ({_rejected_by(o.reason)}): {n}" for n, o in asked
                 if o.status == "rejected"]
    out.hits += [f"unavailable: {n}" for n, o in asked if o.status == "unavailable"]

    if line.pre_launch:
        out.notes.append("year is before the launch year; 0 is expected")
    if line.partial:
        out.notes.append("partial year" + ("; 0 so far is not flagged"
                                           if any(o.count == 0 for _, o in cells) else ""))
    out.values = {k: out.values[k] for k in FLAGS}
    return out


# ---- family overlap ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Link:
    family: Product
    member: Product
    exact: bool   # every member name holds a STRICT family term: every member paper overlaps

    @property
    def sets(self) -> tuple[str, ...]:
        """BROAD only when it is a query of its own for at least one of the two rows."""
        one = all(queries.build_clauses(p).strict_equals_broad for p in (self.family, self.member))
        return ("STRICT",) if one else ("STRICT", "BROAD")


F3Key = tuple[int, int, int, str]   # family row, member row, year, set


def checked_links(found: Iterable[FamilyLink], rows: Sequence[Product]) -> list[Link]:
    """Links whose two rows are both checked."""
    by_row = {p.row_number: p for p in rows}
    out = []
    for l in found:
        family, member = by_row.get(l.family_row), by_row.get(l.member_row)
        if family is None or member is None:
            continue
        terms = queries.build_clauses(family).strict_terms
        exact = all(any(phrase_in(t, name) for t in terms) for name in member.all_names)
        out.append(Link(family, member, exact))
    return out


def _tokens(phrase: str) -> str:
    """Words with each symbol as a word of its own, as Europe PMC indexes them."""
    return " " + " ".join(re.sub(r"([™®])", r" \1 ", phrase).casefold().split()) + " "


def without_contained(phrases: Sequence[str]) -> tuple[str, ...]:
    """Drop each phrase that holds another one (or repeats an earlier one)."""
    tok = [_tokens(p) for p in phrases]
    return tuple(p for i, p in enumerate(phrases)
                 if not any(j != i and tok[j] in tok[i] and (tok[j] != tok[i] or j < i)
                            for j in range(len(phrases))))


def short_clause(product: Product, which: str) -> str | None:
    """The row's STRICT or BROAD clause without the phrases that add nothing."""
    c = queries.build_clauses(product)
    parts = [queries.methods(f) for f in without_contained(c.strict_forms)]
    if which == "BROAD" and c.bare_terms and product.must_appear_with:
        bare = queries._or([queries.methods(t) for t in c.bare_terms])
        must = queries._or([queries.methods(t) for t in product.must_appear_with])
        parts.append(f"({bare} AND {must})")
    return queries._or(parts) if parts else None


def f3_query(link: Link, which: str, year: int) -> str | None:
    family, member = short_clause(link.family, which), short_clause(link.member, which)
    if family is None or member is None:
        return None
    return queries.for_year(f"{family} AND {member}", year)


def f3_targets(links: Iterable[Link], planned: Mapping[int, Sequence[int]]) -> dict[F3Key, str]:
    """F3 queries: inexact links only, in years planned for both rows."""
    out = {}
    for link in links:
        if link.exact:
            continue
        f, m = link.family.row_number, link.member.row_number
        for year in planned[f]:
            for which in link.sets:
                query = f3_query(link, which, year) if year in planned[m] else None
                if query is not None:
                    out[(f, m, year, which)] = query
    return out


def overlap_flag(family: int | None, member: int | None) -> str:
    if family is None or member is None:
        return NOT_CHECKED
    return YES if family >= OVERLAP_MIN_FAMILY and member / family > OVERLAP_SHARE else NO


def _set_count(line: Line | None, which: str) -> int | None:
    o = None if line is None else line.strict if which == "STRICT" else line.broad
    return None if o is None else o.count


def _outcome_cells(prefix: str, o: CountOutcome | None) -> dict:
    return {f"{prefix}_outcome": o.status if o else NOT_DEFINED,
            f"{prefix}_reason": o.reason if o else None,
            f"{prefix}_from_cache": (YES if o.from_cache else NO) if o else None,
            f"{prefix}_fetched_at": o.fetched_at if o else None}


OVERLAP_COLUMNS = (
    "family_row", "family_name", "member_row", "member_name", "year", "set", "family_count",
    "member_count", "member_over_family", "flag_overlap", "overlap", "method",
    "overlap_over_family", "f3_count", "f3_outcome", "f3_reason", "f3_from_cache",
    "f3_fetched_at", "f3_query", "notes", "method_version", "registry_file", "thresholds")


def overlap_records(links: Iterable[Link], planned: Mapping[int, Sequence[int]],
                    lines: Mapping[tuple[int, int], Line],
                    f3: Mapping[F3Key, CountOutcome]) -> list[dict]:
    """One record per link, year and set. flag_overlap follows the agreed rule, member /
    family; overlap is the best figure available (F3, else F1)."""
    out = []
    for link in links:
        f, m = link.family.row_number, link.member.row_number
        for year in sorted({*planned[f], *planned[m]}):
            for which in link.sets:
                notes = [f"row {r} is not in the plan for {year}" for r in (f, m)
                         if year not in planned[r]]
                fam = _set_count(lines.get((f, year)), which)
                mem = _set_count(lines.get((m, year)), which)
                o = f3.get((f, m, year, which))
                bound = min(fam, mem) if fam is not None and mem is not None else None
                if o is not None and o.count is not None:
                    overlap, method = o.count, "F3"
                    if bound is not None and o.count > bound:
                        notes.append("F3 is larger than the family or member count (fetched at "
                                     "different times, or the phrase assumption does not hold)")
                else:
                    overlap, method = bound, "F1 exact" if link.exact else "F1 bound"
                if any((ln := lines.get((r, year))) is not None and ln.partial for r in (f, m)):
                    notes.append("partial year")
                ratio, best = _ratio(mem, fam), _ratio(overlap, fam)
                f3_cells = _outcome_cells("f3", o)
                if o is None:
                    f3_cells["f3_outcome"] = None   # not needed, or not asked yet
                values = {
                    "family_row": f, "family_name": link.family.name,
                    "member_row": m, "member_name": link.member.name, "year": year, "set": which,
                    "family_count": fam, "member_count": mem,
                    "member_over_family": None if ratio is None else round(ratio, 4),
                    "flag_overlap": overlap_flag(fam, mem),
                    "overlap": overlap, "method": method,
                    "overlap_over_family": None if best is None else round(best, 4),
                    "f3_count": o.count if o else None, **f3_cells,
                    "f3_query": o.query if o else None, "notes": "; ".join(notes),
                    "method_version": METHOD_VERSION, "registry_file": _registry(link.family),
                    "thresholds": thresholds_text()}
                out.append({c: values[c] for c in OVERLAP_COLUMNS})
    return out


def row_overlap(records: Iterable[dict], row: int, year: int) -> str:
    """The flag of the row as a family row ("no" when it is not one)."""
    return any_of(r["flag_overlap"] for r in records
                  if r["family_row"] == row and r["year"] == year)


# ---- records (CSV lines) and resume --------------------------------------------------------------

def _registry(p: Product) -> str:
    return p.registry.file if p.registry else ""


_OUTCOME = ("", "_outcome", "_reason", "_from_cache", "_fetched_at")
ROW_COLUMNS = (
    "row", "name", "company", "launch_year", "year", "partial", "pre_launch",
    *(f"strict{s}" for s in _OUTCOME), *(f"broad{s}" for s in _OUTCOME), "strict_equals_broad",
    *(f"baseline{s}" for s in _OUTCOME), "strict_ratio_baseline", "broad_ratio_baseline",
    *(f"flag_{f}" for f in FLAGS), "flag_overlap", "flags", "notes",
    "strict_chars", "broad_chars", "strict_query", "broad_query", "baseline_query",
    "method_version", "registry_file", "checked_by", "as_of_date", "row_finished_at", "thresholds")


def line_record(line: Line, overlap: str) -> dict:
    p, flags = line.product, row_flags(line)
    values = {
        "row": p.row_number, "name": p.name, "company": p.company, "launch_year": p.launch_year,
        "year": line.year, "partial": YES if line.partial else NO,
        "pre_launch": YES if line.pre_launch else NO,
        "strict_equals_broad": YES if line.one_query else NO,
        **{f"flag_{k}": v for k, v in flags.values.items()}, "flag_overlap": overlap,
        "flags": "; ".join([*flags.hits, *(["overlap: family row"] if overlap == YES else [])]),
        "notes": "; ".join(flags.notes), "method_version": line.method_version,
        "registry_file": _registry(p), "checked_by": p.checked_by, "as_of_date": p.as_of_date,
        "row_finished_at": line.finished_at, "thresholds": thresholds_text()}
    for name, o in (("strict", line.strict), ("broad", line.broad), ("baseline", line.baseline)):
        ratio = _ratio(o.count if o else None, line.baseline.count)
        values |= {name: o.count if o else None, **_outcome_cells(name, o),
                   f"{name}_query": o.query if o else None,
                   f"{name}_chars": len(o.query) if o else None,
                   f"{name}_ratio_baseline": None if ratio is None else round(ratio, 4)}
    return {c: values[c] for c in ROW_COLUMNS}


def _outcome(rec: Mapping[str, str], prefix: str, query: str, count_col: str) -> CountOutcome:
    """Raises ValueError when the cells do not make an outcome."""
    status, raw = rec[f"{prefix}_outcome"], rec[count_col]
    if status not in ("counted", "unavailable", "rejected") or (status == "counted") != bool(raw):
        raise ValueError(f"{prefix}: outcome {status!r} with count {raw!r}")
    return CountOutcome(status, int(raw) if raw else None, query, rec[f"{prefix}_reason"] or None,
                        rec[f"{prefix}_fetched_at"] or None, rec[f"{prefix}_from_cache"] == YES)


def line_from_record(rec: Mapping[str, str], product: Product, year: int, partial: bool,
                     baseline_term: str) -> Line | None:
    """The saved line, or None when its queries or method version are not today's."""
    c = queries.build_clauses(product)
    want = {"strict": c.strict and queries.for_year(c.strict, year),
            "broad": c.broad and queries.for_year(c.broad, year),
            "baseline": baseline_query(baseline_term, year)}
    if rec["method_version"] != METHOD_VERSION or any(
            rec[f"{k}_query"] != (q or "") for k, q in want.items()):
        return None
    cells = {k: _outcome(rec, k, q, k) if q else None for k, q in want.items()}
    return Line(product, year, partial, **cells, method_version=rec["method_version"],
                finished_at=rec["row_finished_at"])


def f3_from_records(recs: Iterable[Mapping[str, str]],
                    targets: Mapping[F3Key, str]) -> dict[F3Key, CountOutcome]:
    """Saved F3 outcomes whose query and method version are today's."""
    out = {}
    for rec in recs:
        key = (int(rec["family_row"]), int(rec["member_row"]), int(rec["year"]), rec["set"])
        if (rec["f3_outcome"] and rec["method_version"] == METHOD_VERSION
                and targets.get(key) == rec["f3_query"]):
            out[key] = _outcome(rec, "f3", rec["f3_query"], "f3_count")
    return out


# ---- plan --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Planned:
    kind: str    # "baseline", "STRICT", "BROAD", "F3 STRICT", "F3 BROAD"
    label: str   # shown on screen
    query: str


def planned_queries(todo: Sequence[tuple[Product, int]], f3_todo: Mapping[F3Key, str],
                    baseline_term: str) -> list[Planned]:
    """Every query of a run, in order: baseline once per year, rows, then F3."""
    out = [Planned("baseline", f"baseline {y}", baseline_query(baseline_term, y))
           for y in sorted({y for _, y in todo})]
    for p, year in todo:
        c = queries.build_clauses(p)
        for which, clause in (("STRICT", c.strict),
                              ("BROAD", None if c.strict_equals_broad else c.broad)):
            if clause:
                out.append(Planned(which, f"row {p.row_number} {p.name} {year} {which}",
                                   queries.for_year(clause, year)))
    out += [Planned(f"F3 {which}", f"overlap rows {f} and {m} {year} {which}", query)
            for (f, m, year, which), query in f3_todo.items()]
    return out
