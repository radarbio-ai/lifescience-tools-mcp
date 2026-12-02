"""Find a product in the Registry by name. Never guesses.

Matching is exact after the Registry's own cleaning (TM/(R) removed,
spaces collapsed) and ignoring case, on the product name or any variant.
No fuzzy or partial matching: "Aurora CS" does not find "Aurora".

status:
  "not_in_registry"  - no row has this name or variant
  "not_yet_checked"  - the only matching row has Ready = N
  "ready"            - the only matching row has Ready = Y (product set)
  "several_rows"     - more than one row matches; all are listed, none picked
  "not_included"     - with product_types=True only: the only matching row's Product
                       Type is not Instrument (checked before Ready, so it takes
                       precedence over "not_yet_checked")
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .registry import Product, clean_text
from .settings import INSTRUMENT_TYPE, is_instrument_type

MESSAGES = {
    "not_in_registry": "not in Registry",
    "not_yet_checked": "in Registry, not yet checked",
    "ready": "in Registry, checked",
    "several_rows": "in Registry more than once; not choosing one",
}


def not_included_message(product_type: str) -> str:
    shown = f"is {product_type!r}" if product_type else "is empty"
    return (f"in Registry, not included: Product Type {shown}; only {INSTRUMENT_TYPE} "
            "rows are covered")


@dataclass
class LookupResult:
    query: str
    status: str
    message: str
    product: Product | None = None
    # row, name, matched_on, ready (+ product_type with product_types=True)
    matches: list[dict] = field(default_factory=list)


def _key(text: str) -> str:
    return clean_text(text).casefold()


def lookup_product(name: str, products: list[Product], *,
                   product_types: bool = False) -> LookupResult:
    """products should come from load_registry(..., include_not_ready=True).

    product_types: the Registry has a "Product Type" column (RegistryLoad.has_product_type);
    a single matching row that is not Instrument is then "not_included"."""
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
    if product_types:
        for m, (p, _) in zip(matches, hits):
            m["product_type"] = p.product_type
    if not hits:
        status, product = "not_in_registry", None
    elif len(hits) > 1:
        status, product = "several_rows", None
    elif product_types and not is_instrument_type(hits[0][0].product_type):
        return LookupResult(name, "not_included", not_included_message(hits[0][0].product_type),
                            None, matches)
    elif hits[0][0].ready:
        status, product = "ready", hits[0][0]
    else:
        status, product = "not_yet_checked", None
    return LookupResult(name, status, MESSAGES[status], product, matches)
