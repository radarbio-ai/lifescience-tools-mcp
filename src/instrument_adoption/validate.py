"""Registry validation. Returns warnings; never raises, never blocks."""

from __future__ import annotations

import re
from itertools import combinations

from .europepmc import QUERY_CHAR_LIMIT
from .queries import build_clauses, for_year
from .registry import Product


def _label(p: Product) -> str:
    return f"row {p.row_number} ({p.name})"


def _contains_word(needle: str, haystack: str) -> bool:
    pattern = r"(?<!\w)" + re.escape(needle) + r"(?!\w)"
    return re.search(pattern, haystack, flags=re.IGNORECASE) is not None


def validate(products: list[Product]) -> list[str]:
    warnings: list[str] = []

    for p in products:
        for term in p.all_names:
            if re.fullmatch(r"[a-z]+", term):
                warnings.append(
                    f"{_label(p)}: {term!r} is a single lowercase word and may match "
                    "ordinary text; consider marking the row ambiguous or removing it"
                )
        if p.ambiguous and not p.must_appear_with:
            warnings.append(
                f"{_label(p)}: Ambiguous = Y but 'Must appear with' is empty; "
                "bare names are dropped, BROAD = STRICT"
            )
        clauses = build_clauses(p)
        for kind, clause in (("STRICT", clauses.strict), ("BROAD", clauses.broad)):
            if clause and clause != (clauses.strict if kind == "BROAD" else None):
                n = len(for_year(clause, 2000))  # every year has 4 digits: same length
                if n > QUERY_CHAR_LIMIT:
                    warnings.append(
                        f"{_label(p)}: {kind} would be {n} characters (limit "
                        f"{QUERY_CHAR_LIMIT}); it will be rejected (local check). "
                        "Shorten the name or variants"
                    )
        if p.ambiguous and clauses.strict is None:
            warnings.append(
                f"{_label(p)}: Ambiguous = Y and every name is bare; STRICT has no terms"
            )

    for a, b in combinations(products, 2):
        for ta in a.all_names:
            for tb in b.all_names:
                if ta.casefold() == tb.casefold():
                    warnings.append(
                        f"{ta!r} is used by both {_label(a)} and {_label(b)}"
                    )
                elif _contains_word(ta, tb):
                    warnings.append(
                        f"{ta!r} ({_label(a)}) appears inside {tb!r} ({_label(b)}); "
                        f"counts for {a.name} will include papers about {b.name}"
                    )
                elif _contains_word(tb, ta):
                    warnings.append(
                        f"{tb!r} ({_label(b)}) appears inside {ta!r} ({_label(a)}); "
                        f"counts for {b.name} will include papers about {a.name}"
                    )
    return warnings
