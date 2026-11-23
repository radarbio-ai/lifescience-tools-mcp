"""Build Europe PMC query strings. Pure functions, no I/O.

STRICT = product name and all variants, EXCEPT bare ambiguous names.
BROAD  = STRICT OR (bare ambiguous name AND a "Must appear with" term).
Bare (only when Ambiguous = Y): the product name itself and any one-word
variant. Every term carries its own METHODS: prefix.
STRICT and BROAD are separate numbers and must never be added together.

Trademark forms (method 1.1): Europe PMC indexes ™ and ® as separate words,
so "Cytek® Aurora" does not match the phrase "Cytek Aurora". Each STRICT term
of n words is also searched with ™, and with ®, after each of words 1..n-1.
A symbol after the last word does not break the phrase, so it is not added;
one-word terms, bare names and "Must appear with" terms get no forms.
Measured for Aurora 2023-2025: +12/+8/+13 papers (™) and +37/+46/+76 (®).
"""

from __future__ import annotations

from dataclasses import dataclass

from .registry import Product

EXCLUDE_PREPRINTS = "NOT SRC:PPR"
TRADEMARK_SYMBOLS = ("™", "®")


def symbol_forms(term: str) -> list[str]:
    """term, then term with each symbol after each word except the last."""
    words = term.split()
    forms = [term]
    for sym in TRADEMARK_SYMBOLS:
        for i in range(len(words) - 1):
            forms.append(" ".join(w + sym if j == i else w for j, w in enumerate(words)))
    return list(dict.fromkeys(forms))


def quote(term: str) -> str:
    return '"' + term.replace("\\", "\\\\").replace('"', '\\"') + '"'


def methods(term: str) -> str:
    return f"METHODS:{quote(term)}"


def _or(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"


def is_bare(product: Product, term: str) -> bool:
    if not product.ambiguous:
        return False
    return term.casefold() == product.name.casefold() or len(term.split()) == 1


@dataclass(frozen=True)
class ProductClauses:
    strict: str | None  # None when the row has no strict terms
    broad: str | None   # None when nothing at all is queryable
    strict_terms: tuple[str, ...]   # as in the Registry (no symbols)
    bare_terms: tuple[str, ...]
    strict_forms: tuple[str, ...] = ()  # strict_terms plus their ™/® forms (what is searched)

    @property
    def strict_equals_broad(self) -> bool:
        return self.strict == self.broad


def build_clauses(product: Product) -> ProductClauses:
    strict_terms = [t for t in product.all_names if not is_bare(product, t)]
    bare_terms = [t for t in product.all_names if is_bare(product, t)]

    strict_forms = [f for t in strict_terms for f in symbol_forms(t)]
    strict_parts = [methods(f) for f in strict_forms]
    strict = _or(strict_parts) if strict_parts else None

    broad_parts = list(strict_parts)
    if bare_terms and product.must_appear_with:
        bare = _or([methods(t) for t in bare_terms])
        must = _or([methods(t) for t in product.must_appear_with])
        broad_parts.append(f"({bare} AND {must})")
    # Ambiguous row with no "Must appear with": bare names are dropped
    # entirely (never searched alone), so BROAD falls back to STRICT.
    broad = _or(broad_parts) if broad_parts else None

    return ProductClauses(strict, broad, tuple(strict_terms), tuple(bare_terms),
                          tuple(strict_forms))


def baseline_clause(term: str) -> str:
    return methods(term)


def for_year(clause: str, year: int) -> str:
    return f"{clause} AND PUB_YEAR:{year} AND {EXCLUDE_PREPRINTS}"


def with_years(clause: str, years: list[int] | None) -> str:
    """clause + optional year filter + preprint exclusion. None = any year."""
    if not years:
        return f"{clause} AND {EXCLUDE_PREPRINTS}"
    if len(years) == 1:
        return for_year(clause, years[0])
    year_part = "(" + " OR ".join(f"PUB_YEAR:{y}" for y in years) + ")"
    return f"{clause} AND {year_part} AND {EXCLUDE_PREPRINTS}"


def broad_only_clause(c: ProductClauses) -> str | None:
    """BROAD minus STRICT. None when the two are identical (empty set)."""
    if c.broad is None or c.strict_equals_broad:
        return None
    if c.strict is None:
        return c.broad
    return f"{c.broad} AND NOT {c.strict}"
