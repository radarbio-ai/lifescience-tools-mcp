"""Name comparison shared by the adoption core (product families) and price evidence
(price_evidence.textmatch imports these unchanged)."""

from __future__ import annotations

import re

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
