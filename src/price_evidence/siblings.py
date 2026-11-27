"""Siblings, derived from the Registry: another row whose name or variant contains one
of this row's names as whole words ("Cytek Aurora CS" contains "Cytek Aurora").

A record that names a sibling is about that model, not this one. Rows of any Product
Type count (a Module row is still a sibling). A term that is identical in both rows is
not a sibling term: it cannot tell the two apart.
"""

from __future__ import annotations

from dataclasses import dataclass

from instrument_adoption.registry import Product

from .textmatch import normalize, phrase_in


@dataclass(frozen=True)
class Sibling:
    row: int
    name: str
    term: str
    product_type: str

    @property
    def label(self) -> str:
        return f"{self.name} (row {self.row})"


def find_siblings(product: Product, products: list[Product]) -> list[Sibling]:
    own = [t for t in product.all_names if normalize(t)]
    own_keys = {normalize(t) for t in own}
    out: list[Sibling] = []
    for other in products:
        if other.row_number == product.row_number and other.name == product.name:
            continue
        for term in other.all_names:
            key = normalize(term)
            if not key or key in own_keys:
                continue
            if any(phrase_in(t, term) for t in own):
                out.append(Sibling(other.row_number, other.name, term, other.product_type))
    return out


def siblings_named(description: str, siblings: list[Sibling]) -> list[Sibling]:
    """The siblings (one per row) whose term appears in the description."""
    seen: set[int] = set()
    out: list[Sibling] = []
    for s in siblings:
        if s.row not in seen and phrase_in(s.term, description):
            seen.add(s.row)
            out.append(s)
    return out
