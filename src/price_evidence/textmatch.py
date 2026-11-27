"""Local re-check of USAspending's description match.

USAspending matches a phrase of whole words, case-insensitive, hyphens as spaces,
but the last word as a prefix ("Auror" finds "Aurora"). Records are kept only when
the term appears as whole words, in order.
"""

from __future__ import annotations

import re

from instrument_adoption.registry import Product

_NON_WORD = re.compile(r"[^0-9a-z]+")


def normalize(text: str) -> str:
    """casefold, drop TM/R symbols, every other non-alphanumeric -> space, collapse."""
    text = (text or "").replace("™", "").replace("®", "").casefold()
    return _NON_WORD.sub(" ", text).strip()


def phrase_in(term: str, text: str) -> bool:
    """term appears in text as whole words, in order."""
    t = normalize(term)
    if not t:
        return False
    return f" {t} " in f" {normalize(text)} "


def must_appear_ok(product: Product, text: str) -> bool:
    """For an Ambiguous = Y row with "Must appear with" terms, one of them must be in
    the text. Other rows always pass."""
    if not product.ambiguous or not product.must_appear_with:
        return True
    return any(phrase_in(m, text) for m in product.must_appear_with)
