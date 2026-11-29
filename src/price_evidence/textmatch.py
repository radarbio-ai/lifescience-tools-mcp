"""Local re-check of USAspending's description match.

USAspending matches a phrase of whole words, case-insensitive, hyphens as spaces,
but the last word as a prefix ("Auror" finds "Aurora"). Records are kept only when
the term appears as whole words, in order; a term ending in a letter may run straight on
into digits ("Cytek Aurora CS" in "CYTEK AURORA CS5-LASER", see phrase_in_digits).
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


def _own_pattern(term: str) -> re.Pattern | None:
    """The normalized term as whole words; a term ending in a letter may run straight on
    into digits ("cs" in "cs5"). A term ending in a digit needs a word break ("a5" is not
    in "a50" or "a5se")."""
    t = normalize(term)
    if not t:
        return None
    tail = r"(?= |$|[0-9])" if t[-1].isalpha() else r"(?= |$)"
    return re.compile(r"(?:^|(?<= ))" + re.escape(t) + tail)


def phrase_in_digits(term: str, text: str) -> bool:
    """phrase_in, and also when the term ends in a letter and the text runs straight on into
    digits: "Cytek Aurora CS" is in "CYTEK AURORA CS5-LASER" (CS, 5 lasers). Used for the
    re-check of this row's own terms (and matched_terms); not for other rows."""
    pat = _own_pattern(term)
    return pat is not None and pat.search(normalize(text)) is not None


def mask_terms(text: str, terms) -> str:
    """normalize(text) with every occurrence of the terms (longest first, matched as in
    phrase_in_digits) replaced by "|", so no new word sequence is formed."""
    out = normalize(text)
    for t in sorted(terms, key=lambda x: len(normalize(x)), reverse=True):
        pat = _own_pattern(t)
        if pat is not None:
            out = pat.sub("|", out)
    return out


def tokens_in(term: str, text: str) -> bool:
    """Every word of term appears in text as a whole word, in any order."""
    words = normalize(term).split()
    return bool(words) and set(words) <= set(normalize(text).split())


def must_appear_ok(product: Product, text: str) -> bool:
    """For an Ambiguous = Y row with "Must appear with" terms, one of them must be in
    the text. Other rows always pass."""
    if not product.ambiguous or not product.must_appear_with:
        return True
    return any(phrase_in(m, text) for m in product.must_appear_with)
