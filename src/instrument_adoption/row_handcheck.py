"""Hand-check sheet for one Registry row: its columns and what the script fills in.
Pure functions, no I/O; the runner is scripts/handcheck_row.py.

Columns are handcheck.CSV_COLUMNS plus, for some rows, columns that say what the text names:
  s_match        CytoFLEX S row: is the match "CytoFLEX S" or a possessive ("CytoFLEX's")?
  models_named   CytoFLEX and FACSymphony A5 rows (their counts include other models): the models
                 the text names. "none named" is not "the base model": a paper that only says
                 "CytoFLEX" may have used any of them.
  model_checked  the model a person decided on; always left empty here.
They are read from every matching paragraph, not only from the sentences shown. The count query
is never changed here. A row is recognised by its names, not by its row number.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace

from .fulltext import matching_paragraphs
from .handcheck import CSV_COLUMNS
from .registry import Product
from .sampling import SampledPaper

NOT_LOADED = "not loaded"
LOADED = "loaded"
RETRY = "retry on the next run"
PERSON_COLUMNS = ("verdict", "notes", "model_checked")   # the script never writes these


def _re(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# All patterns are used on text whose ™ and ® were replaced by a space.
_FLEX = r"(?<!\w)cytoflex"
_JOIN = r"[\s(\-‐-–]+"           # space, "(", hyphens, en dash
_CYTOFLEX = _re(_FLEX + r"(?!\w)")
_S = _re(_FLEX + r"\s+s(?!\w)")
_STRAIGHT = _re(_FLEX + r"\s*'s(?!\w)")
_CURLY = _re(_FLEX + r"\s*[’‘ʼ′]s(?!\w)")     # ’ and look-alikes
_S_OTHER = _re(_FLEX + r"(?!\s+s(?!\w))(?!\s*['’‘ʼ′]s(?!\w))[\W_]{1,4}s(?!\w)")
_CYTOFLEX_MODELS = {
    "S": _re(_FLEX + r"(?:\s+|\s*[\-‐-–]\s*)s(?!\w)"),
    **{m: _re(_FLEX + _JOIN + m + r"(?!\w)") for m in ("LX", "nano", "SRT", "mosaic")},
}
_SYMPHONY_A5 = r"(?<!\w)(?:fac)?symphony[\s\-]+a5"
_SE = r"[\s(\-‐-–]*se(?!\w)"
_A5 = _re(_SYMPHONY_A5 + rf"(?:(?!\w)|{_SE})")
_A5_MODELS = {"A5": _re(_SYMPHONY_A5 + rf"(?!\w)(?!{_SE})"), "A5 SE": _re(_SYMPHONY_A5 + _SE)}


def _has_name(product: Product, name: str) -> bool:
    return name.casefold() in {t.casefold() for t in product.all_names}


def _is_cytoflex_s(product: Product) -> bool:
    return _has_name(product, "CytoFLEX S")


def _models(product: Product) -> tuple[re.Pattern[str], dict[str, re.Pattern[str]]] | None:
    if _has_name(product, "CytoFLEX"):
        return _CYTOFLEX, _CYTOFLEX_MODELS
    if _has_name(product, "FACSymphony A5"):
        return _A5, _A5_MODELS
    return None


def columns(product: Product) -> tuple[str, ...]:
    return (*(c for c in CSV_COLUMNS if c != "verdict"), *extra_cells(product, None),
            "verdict", "notes", "run_status")


def sentence_product(product: Product) -> Product:
    """The product whose names the sentence search uses. The CytoFLEX S row also looks for
    "CytoFLEX", because its own names do not find "CytoFLEX's"."""
    if _is_cytoflex_s(product):
        return replace(product, variants=(*product.variants, "CytoFLEX"))
    return product


def extra_cells(product: Product, xml_text: str | None) -> dict[str, str]:
    """The row's extra columns; empty cells when there is no readable full text."""
    if _is_cytoflex_s(product):
        return {"s_match": _read(xml_text, _CYTOFLEX, _s_match)}
    models = _models(product)
    if models is None:
        return {}
    family, patterns = models
    return {"models_named": _read(xml_text, family, lambda paras: "; ".join(
        m for m, p in patterns.items() if any(p.search(t) for t in paras)) or "none named"),
        "model_checked": ""}


def _read(xml_text, family, describe) -> str:
    paras = None if xml_text is None else matching_paragraphs(xml_text, family)
    return "" if paras is None else describe(paras)


def _s_match(paras: list[str]) -> str:
    def seen(p: re.Pattern[str]) -> bool:
        return any(p.search(t) for t in paras)
    possessive = [label for label, p in (("'s straight", _STRAIGHT), ("’s curly", _CURLY))
                  if seen(p)]
    if seen(_S):
        return "S + possessive" if possessive else "S"
    return "; ".join(possessive + (["S other"] if seen(_S_OTHER) else [])) or "none"


# ---- which rows still need loading ----------------------------------------------------------

def run_status(paper: SampledPaper) -> str:
    """LOADED, or RETRY + why when a call failed in a way another try may fix. Final failures:
    full text of a paper that is not open access, and answers such as http 404."""
    for c in paper.calls:
        reason = c["reason"] or ""
        final = (c["call"] == "fulltext" and paper.open_access is False
                 or reason == "record not found"
                 or reason.startswith("http 4") and reason != "http 429")
        if not c["ok"] and not final:
            return f"{RETRY}: {c['call']} failed ({reason})"
    return LOADED


def touched(row: Mapping[str, str]) -> bool:
    """A person has filled something in, or pasted a sentence: the row is never changed again."""
    if any((row.get(c) or "").strip() for c in PERSON_COLUMNS):
        return True
    return bool((row.get("sentence") or "").strip()) and not row["fulltext_call"].startswith("ok")


def needs_loading(row: Mapping[str, str]) -> bool:
    return not touched(row) and row["run_status"] != LOADED
