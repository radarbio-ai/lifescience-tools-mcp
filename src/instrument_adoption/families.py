"""Product families, derived from the Registry. Pure functions, no I/O.

A family row is a row whose name or variant appears, as whole words, inside another row's
name or variant (the member): "CytoFLEX" is inside "CytoFLEX S", so papers naming the
CytoFLEX S can also be counted on the CytoFLEX row. Same containment rule as
price_evidence.siblings.find_siblings, with one addition: a term both rows contain does not
make a family. That is the only known difference from price siblings ("Twin A" and "Twin B"
both with the variant "Twin": price siblings of each other, no family here).

Only Instrument rows take part when the Registry has a Product Type column (rows the
adoption tools do not include are left out); without the column every row does. Ready = N
rows take part: their papers overlap all the same.

Every product keeps its own name. Rows named in settings.FAMILY_MEMBERS (Aurora, Aurora CS,
Aurora Evo) keep their hand-written label and notes: no derived notes are added for them,
and a compare note for a pair listed there is the hand-written one. Their "family" field is
still derived from the Registry.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import settings
from .names import normalize, phrase_in
from .queries import is_bare
from .registry import Product
from .settings import is_instrument_type


@dataclass(frozen=True)
class FamilyLink:
    """family_term (one of the family row's names) is inside member_term (one of the member
    row's names)."""

    family_row: int
    family_name: str
    member_row: int
    member_name: str
    family_term: str
    member_term: str

    def basis(self) -> dict:
        return {"family_row": self.family_row, "member_row": self.member_row,
                "family_term": self.family_term, "member_term": self.member_term}


def _eligible(products: list[Product], product_types: bool) -> list[Product]:
    return [p for p in products if not product_types or is_instrument_type(p.product_type)]


def _link(family: Product, other: Product) -> FamilyLink | None:
    """The basis shown for the pair: a family term that is searched in STRICT (not bare) if
    there is one, then the member's shortest name, then the longest family term."""
    own = [t for t in family.all_names if normalize(t)]
    own_keys = {normalize(t) for t in own}
    other_keys = {normalize(t) for t in other.all_names if normalize(t)}
    found = []
    for i, term in enumerate(other.all_names):
        key = normalize(term)
        if not key or key in own_keys:      # identical in both rows (as in find_siblings)
            continue
        for j, t in enumerate(own):
            if normalize(t) in other_keys:  # a term both rows contain: not a family term
                continue
            if phrase_in(t, term):
                found.append((is_bare(family, t), len(key), -len(normalize(t)), i, j, t, term))
    if not found:
        return None
    *_, family_term, member_term = min(found)
    return FamilyLink(family.row_number, family.name, other.row_number, other.name,
                      family_term, member_term)


def derive_families(products: list[Product], *, product_types: bool) -> list[FamilyLink]:
    """One link per (family row, member row), in Registry order.

    products: from load_registry(..., include_not_ready=True); product_types:
    RegistryLoad.has_product_type. A row in two families, or a member that is itself a
    family row, is listed as it is, never merged."""
    rows = _eligible(products, product_types)
    links = []
    for family in rows:
        for other in rows:
            if other.row_number == family.row_number and other.name == family.name:
                continue
            link = _link(family, other)
            if link is not None:
                links.append(link)
    return links


def family_dict(row: int, links: list[FamilyLink], *, rows: bool = True) -> dict | None:
    """The "family" field of a product: None when the row is in no family. rows=False:
    names instead of row numbers (members and member_of by name; basis with family_name and
    member_name in place of family_row and member_row)."""
    members = [l for l in links if l.family_row == row]
    member_of = [l for l in links if l.member_row == row]
    if not members and not member_of:
        return None
    if not rows:
        return {
            "members": [{"name": l.member_name} for l in members],
            "member_of": [{"name": l.family_name} for l in member_of],
            "basis": [{"family_name": l.family_name, "member_name": l.member_name,
                       "family_term": l.family_term, "member_term": l.member_term}
                      for l in members + member_of],
        }
    return {
        "members": [{"row": l.member_row, "name": l.member_name} for l in members],
        "member_of": [{"row": l.family_row, "name": l.family_name} for l in member_of],
        "basis": [l.basis() for l in members + member_of],
    }


def _hand_written(name: str) -> bool:
    return name in settings.FAMILY_MEMBERS or any(
        name in members for members in settings.FAMILY_MEMBERS.values())


def family_notes(product: Product, links: list[FamilyLink], *, rows: bool = True) -> list[str]:
    """Never-add notes for this row, as family row and as member; none for rows with
    hand-written notes (settings.FAMILY_MEMBERS). rows=False: the same notes without row
    numbers or the words "Registry" and "row"."""
    if _hand_written(product.name):
        return []
    row = product.row_number
    if not rows:
        out = [f"Some {l.member_name} papers are also counted here: \"{l.family_term}\" also "
               f"matches \"{l.member_term}\". {l.member_name} is also counted on its own; never "
               "add the two." for l in links if l.family_row == row]
        out += [f"Some {l.member_name} papers are also counted in {l.family_name}: "
                f"\"{l.family_term}\" also matches \"{l.member_term}\". Never add the two."
                for l in links if l.member_row == row]
        return out
    out = [f"Some {l.member_name} papers are also counted here: \"{l.family_term}\" also "
           f"matches \"{l.member_term}\". {l.member_name} has its own Registry row (row "
           f"{l.member_row}); never add the two." for l in links if l.family_row == row]
    out += [f"Some {l.member_name} papers are also counted in the {l.family_name} row (row "
            f"{l.family_row}): \"{l.family_term}\" also matches \"{l.member_term}\". Never add "
            "the two." for l in links if l.member_row == row]
    return out


def member_names(product: Product, links: list[FamilyLink]) -> list[str]:
    """Names of this row's derived members, in Registry order; none for rows with
    hand-written notes (settings.FAMILY_MEMBERS) or rows that are not a family row."""
    if _hand_written(product.name):
        return []
    return [l.member_name for l in links if l.family_row == product.row_number]


def compare_notes(products: list[Product], links: list[FamilyLink], *,
                  rows: bool = True) -> list[str]:
    """A note for each family row and member row both compared; pairs listed in
    settings.FAMILY_MEMBERS get the hand-written note instead (not from here). rows=False:
    "never add the X and Y counts" in place of "... rows"."""
    compared = {p.row_number for p in products}
    what = "rows" if rows else "counts"
    return [f"Some {l.member_name} papers are also counted in {l.family_name}; never add the "
            f"{l.family_name} and {l.member_name} {what}."
            for l in links
            if l.family_row in compared and l.member_row in compared
            and l.member_name not in settings.FAMILY_MEMBERS.get(l.family_name, ())]
