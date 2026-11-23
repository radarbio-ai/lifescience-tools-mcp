"""Find a product in the Registry by name. Never guesses.

Matching is exact after the Registry's own cleaning (TM/(R) removed,
spaces collapsed) and ignoring case, on the product name or any variant.
No fuzzy or partial matching: "Aurora CS" does not find "Aurora".

status:
  "not_in_registry"  - no row has this name or variant
  "not_yet_checked"  - the only matching row has Ready = N
  "ready"            - the only matching row has Ready = Y (product set)
  "several_rows"     - more than one row matches; all are listed, none picked
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .registry import Product, clean_text

MESSAGES = {
    "not_in_registry": "not in Registry",
    "not_yet_checked": "in Registry, not yet checked",
    "ready": "in Registry, checked",
    "several_rows": "in Registry more than once; not choosing one",
}


@dataclass
class LookupResult:
    query: str
    status: str
    message: str
    product: Product | None = None
    matches: list[dict] = field(default_factory=list)  # row, name, matched_on, ready


def _key(text: str) -> str:
    return clean_text(text).casefold()


def lookup_product(name: str, products: list[Product]) -> LookupResult:
    """products should come from load_registry(..., include_not_ready=True)."""
    want = _key(name)
    hits: list[tuple[Product, str]] = []
    if want:
        for p in products:
            for term in p.all_names:
                if _key(term) == want:
                    hits.append((p, "name" if term == p.name else f"variant {term!r}"))
                    break
    matches = [{"row": p.row_number, "name": p.name, "matched_on": how, "ready": p.ready}
               for p, how in hits]
    if not hits:
        status, product = "not_in_registry", None
    elif len(hits) > 1:
        status, product = "several_rows", None
    elif hits[0][0].ready:
        status, product = "ready", hits[0][0]
    else:
        status, product = "not_yet_checked", None
    return LookupResult(name, status, MESSAGES[status], product, matches)
