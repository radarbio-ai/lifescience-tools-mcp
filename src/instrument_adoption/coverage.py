"""How much of each year Europe PMC can search in Methods.

Per year (preprints excluded):
  total      - all records in Europe PMC
  full_text  - papers whose full text Europe PMC holds (HAS_FT:Y)
  open_access- of those, the open-access ones (HAS_FT:Y AND OPEN_ACCESS:Y)
  open_access_share = open_access / full_text

Methods search only sees the full_text papers, so instrument counts are
out of "papers whose full text Europe PMC holds", never "all papers".

Europe PMC returns 0, not an error, for a field name it does not know, so
verify_fields() checks the fields live before any coverage is reported:
HAS_FT:Y + HAS_FT:N must equal the total, OPEN_ACCESS:Y + OPEN_ACCESS:N
must equal the total, and OA <= full text < total, all > 0.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from . import settings
from .europepmc import BeforeCall, CountOutcome, EuropePMC, source_info
from .queries import EXCLUDE_PREPRINTS

REGISTRY_NOT_USED = {"file": None, "label": "Registry: not used (coverage does not read the Registry)"}

LABEL_TOTAL = "records in Europe PMC (preprints excluded)"
LABEL_FULL_TEXT = "papers whose full text Europe PMC holds"
LABEL_OA = "open-access papers among those whose full text Europe PMC holds"
LABEL_OA_SHARE = "open-access share of papers whose full text Europe PMC holds"


def year_query(year: int, extra: str = "") -> str:
    q = f"PUB_YEAR:{year} AND {EXCLUDE_PREPRINTS}"
    return f"{q} AND {extra}" if extra else q


FULL_TEXT = "HAS_FT:Y"
OPEN_ACCESS = "HAS_FT:Y AND OPEN_ACCESS:Y"


@dataclass
class FieldCheck:
    ok: bool
    year: int
    counts: dict[str, int | None]
    problems: list[str] = field(default_factory=list)
    outcomes: list[dict] = field(default_factory=list)


def verify_fields(epmc: EuropePMC, year: int, *, ttl_seconds: float = settings.TTL_COMPLETE_YEAR,
                  before_call: BeforeCall | None = None) -> FieldCheck:
    names = {
        "total": "", "has_ft_y": "HAS_FT:Y", "has_ft_n": "HAS_FT:N",
        "oa_y": "OPEN_ACCESS:Y", "oa_n": "OPEN_ACCESS:N", "ft_and_oa": OPEN_ACCESS,
    }
    outs = {k: epmc.count(year_query(year, v), ttl_seconds=ttl_seconds, before_call=before_call)
            for k, v in names.items()}
    c = {k: o.count for k, o in outs.items()}
    check = FieldCheck(ok=False, year=year, counts=c, outcomes=[o.to_dict() for o in outs.values()])
    bad = [f"{k}: {o.status} ({o.reason})" for k, o in outs.items() if o.status != "counted"]
    if bad:
        check.problems = ["field check could not run: " + "; ".join(bad)]
        return check
    if any(v == 0 for v in c.values()):
        check.problems.append(f"a field returned 0 (unknown field?): {c}")
    if c["has_ft_y"] + c["has_ft_n"] != c["total"]:
        check.problems.append("HAS_FT:Y + HAS_FT:N does not equal the total")
    if c["oa_y"] + c["oa_n"] != c["total"]:
        check.problems.append("OPEN_ACCESS:Y + OPEN_ACCESS:N does not equal the total")
    if not (c["ft_and_oa"] <= c["has_ft_y"] < c["total"]):
        check.problems.append("expected open access <= full text < total")
    check.ok = not check.problems
    return check


@dataclass
class CoverageYear:
    year: int
    total: int | None
    full_text: int | None
    open_access: int | None
    open_access_share: float | None  # open_access / full_text, 0-1
    partial: bool
    outcomes: dict[str, dict] = field(default_factory=dict)


@dataclass
class CoverageResult:
    field_check: FieldCheck
    years: list[CoverageYear] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=lambda: {
        "total": LABEL_TOTAL, "full_text": LABEL_FULL_TEXT, "open_access": LABEL_OA,
        "open_access_share": LABEL_OA_SHARE})
    provenance: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def coverage_by_year(
    epmc: EuropePMC, years: list[int] | range, *, check_year: int,
    partial_years: set[int] = frozenset(), before_call: BeforeCall | None = None,
) -> CoverageResult:
    """Per-year coverage. Nothing is reported unless the field check passes.
    before_call: see EuropePMC.count."""
    check = verify_fields(epmc, check_year, before_call=before_call)
    result = CoverageResult(field_check=check,
                            provenance={**source_info(), "run_started_at": epmc.now(),
                                        "registry": REGISTRY_NOT_USED})
    if not check.ok:
        result.notes.append("Coverage not reported: " + "; ".join(check.problems))
        return result
    for y in years:
        partial = y in partial_years
        ttl = settings.TTL_PARTIAL_YEAR if partial else settings.TTL_COMPLETE_YEAR
        outs: dict[str, CountOutcome] = {
            "total": epmc.count(year_query(y), ttl_seconds=ttl, before_call=before_call),
            "full_text": epmc.count(year_query(y, FULL_TEXT), ttl_seconds=ttl,
                                    before_call=before_call),
            "open_access": epmc.count(year_query(y, OPEN_ACCESS), ttl_seconds=ttl,
                                      before_call=before_call),
        }
        t, ft, oa = (outs[k].count for k in ("total", "full_text", "open_access"))
        share = round(oa / ft, 4) if ft and oa is not None else None
        result.years.append(CoverageYear(y, t, ft, oa, share, partial,
                                         {k: o.to_dict() for k, o in outs.items()}))
        for k, o in outs.items():
            if o.status != "counted":
                result.notes.append(f"{y} {k}: {o.status} ({o.reason})")
    return result
