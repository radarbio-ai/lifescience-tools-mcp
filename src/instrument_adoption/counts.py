"""Per-year STRICT / BROAD / baseline counts for one product.

A count of None means "unavailable" (the call failed) or "rejected" (the
query was refused); outcomes[...] says which and why. It is never 0.
STRICT and BROAD are reported side by side and are never added together.

Every result carries provenance: method_version, source name and endpoint,
the Registry row's "Checked by" and "As-of date", and, per count, the exact
query sent and the UTC time Europe PMC answered (fetched_at).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field

from . import queries, settings
from .europepmc import BeforeCall, CountOutcome, EuropePMC, source_info
from .registry import Product


@dataclass
class YearCount:
    year: int
    strict: int | None
    broad: int | None
    baseline: int | None
    partial: bool
    # "strict" / "broad" / "baseline" -> CountOutcome.to_dict(): status,
    # count, exact query, reason, fetched_at (UTC), from_cache
    outcomes: dict[str, dict] = field(default_factory=dict)


@dataclass
class AdoptionResult:
    product: str
    label: str
    company: str
    launch_year: int | None
    baseline_term: str
    strict_defined: bool
    strict_equals_broad: bool
    strict_clause: str | None
    broad_clause: str | None
    baseline_clause: str
    years: list[YearCount] = field(default_factory=list)
    pre_launch_hits: bool = False
    pre_launch_years: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    provenance: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def registry_provenance(product: Product) -> dict:
    """Registry file (name only, row / Ready counts) plus this row's check fields."""
    info = product.registry
    return {
        **(info.to_dict() if info else {"file": None, "label": "Registry not recorded "
                                        "(product not loaded from a Registry file)"}),
        "row": product.row_number, "checked_by": product.checked_by,
        "as_of_date": product.as_of_date,
    }


def year_range(
    launch_year: int | None,
    current_year: int,
    *,
    earliest: int = settings.DEFAULT_EARLIEST_YEAR,
    lookback: int = settings.DEFAULT_PRELAUNCH_LOOKBACK,
) -> range:
    start = earliest if launch_year is None else max(earliest, launch_year - lookback)
    start = min(start, current_year)
    return range(start, current_year + 1)


EARLIEST_ALLOWED_YEAR = 1900


def check_years(first: int, last: int, current_year: int) -> None:
    """Raise ValueError with a specific message for a year range that must not be sent."""
    if first > last:
        raise ValueError(f"start year {first} is after end year {last}")
    if last > current_year:
        raise ValueError(f"end year {last} is after the current year {current_year}; "
                         "Europe PMC would answer 0 for it, which is not a count")
    if first < EARLIEST_ALLOWED_YEAR:
        raise ValueError(f"start year {first} is before {EARLIEST_ALLOWED_YEAR}")


def is_partial(year: int, today: dt.date, cutoff: tuple[int, int]) -> bool:
    if year >= today.year:
        return True
    if year == today.year - 1:
        month, day = cutoff
        return today < dt.date(today.year, month, day)
    return False


def count_adoption(
    product: Product,
    epmc: EuropePMC,
    *,
    baseline_term: str | None = None,
    today: Callable[[], dt.date] = dt.date.today,
    partial_cutoff: tuple[int, int] | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
    before_call: BeforeCall | None = None,
    family_notes: Sequence[str] = (),
) -> AdoptionResult:
    """before_call: see EuropePMC.count (used for time limits and progress).
    family_notes: never-add notes from the Registry's families (families.family_notes),
    shown right after the hand-written notes.

    Raises ValueError for a year after the current year (Europe PMC would
    answer 0, which would look like "nothing found") or start > end."""
    term = settings.resolve_baseline_term(baseline_term)
    cutoff = settings.resolve_partial_cutoff(partial_cutoff)
    now = today()

    clauses = queries.build_clauses(product)
    base_clause = queries.baseline_clause(term)

    years = year_range(product.launch_year, now.year)
    if start_year is not None or end_year is not None:
        first = years.start if start_year is None else start_year
        last = years.stop - 1 if end_year is None else end_year
        check_years(first, last, now.year)
        years = range(first, last + 1)

    result = AdoptionResult(
        product=product.name,
        label=settings.DISPLAY_LABELS.get(product.name, product.name),
        company=product.company,
        launch_year=product.launch_year,
        baseline_term=term,
        strict_defined=clauses.strict is not None,
        strict_equals_broad=clauses.strict_equals_broad,
        strict_clause=clauses.strict,
        broad_clause=clauses.broad,
        baseline_clause=base_clause,
        provenance={
            **source_info(),
            "run_started_at": epmc.now(),
            "registry": registry_provenance(product),
        },
    )
    result.notes.extend(settings.PRODUCT_NOTES.get(product.name, ()))
    result.notes.extend(family_notes)
    if clauses.strict_equals_broad:
        result.notes.append("STRICT and BROAD are the same query for this product.")
    if clauses.strict is None:
        result.notes.append("No STRICT terms (every name is bare); STRICT is not defined.")
    if product.ambiguous and not product.must_appear_with:
        result.notes.append("Ambiguous row with no 'Must appear with'; bare names not searched.")

    for year in years:
        partial = is_partial(year, now, cutoff)
        ttl = settings.TTL_PARTIAL_YEAR if partial else settings.TTL_COMPLETE_YEAR

        def fetch(clause: str | None) -> CountOutcome | None:
            if clause is None:
                return None
            return epmc.count(queries.for_year(clause, year), ttl_seconds=ttl,
                              before_call=before_call)

        strict = fetch(clauses.strict)
        broad = strict if clauses.strict_equals_broad else fetch(clauses.broad)
        baseline = fetch(base_clause)
        cells = {"strict": strict, "broad": broad, "baseline": baseline}
        yc = YearCount(year, *(o.count if o else None for o in cells.values()), partial,
                       outcomes={k: o.to_dict() for k, o in cells.items() if o is not None})
        result.years.append(yc)
        for k, o in cells.items():
            if o is not None and o.status != "counted":
                result.notes.append(f"{year} {k}: {o.status} ({o.reason})")

    if product.launch_year is not None:
        result.pre_launch_years = [
            yc.year
            for yc in result.years
            if yc.year < product.launch_year
            and any(c is not None and c > 0 for c in (yc.strict, yc.broad))
        ]
        result.pre_launch_hits = bool(result.pre_launch_years)
        if result.pre_launch_hits:
            result.notes.append(
                "pre-launch hits: papers found before the launch year "
                f"({result.pre_launch_years}); terms may match something else."
            )
    else:
        result.notes.append("Launch year empty; pre-launch check skipped.")

    return result
