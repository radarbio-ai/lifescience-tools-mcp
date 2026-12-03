"""Pull the sentence(s) naming a product out of a JATS full-text XML.

Only real sentences from the document are returned; nothing is guessed.
Matching ignores ™ and ® (so "Cytek® Aurora" matches the term "Cytek Aurora"),
but the sentence is always returned exactly as written.
Methods sections are searched first; the whole body is used only as a
labelled fallback when no Methods sentence matches.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass, field

_METHODS_TITLE = re.compile(
    r"\b(methods?|materials|methodology|experimental (procedures?|section|design)|"
    r"procedures)\b",
    re.IGNORECASE,
)
_ABBREV = {
    "inc", "ltd", "co", "corp", "e.g", "i.e", "approx", "fig", "figs", "vs", "etc",
    "dr", "st", "no", "cat", "al", "ca", "resp", "suppl", "ref", "refs", "u.s", "mr", "ms",
}
_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[\"“])")


@dataclass
class Extraction:
    sentences: list[str] = field(default_factory=list)
    in_methods: bool = False
    methods_found: bool = False
    error: str | None = None
    truncated: int = 0  # matching sentences not returned


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _is_methods_sec(sec: ET.Element) -> bool:
    sec_type = (sec.get("sec-type") or "").lower()
    if "method" in sec_type or "materials" in sec_type:
        return True
    for child in sec:
        if _local(child.tag) == "title":
            return bool(_METHODS_TITLE.search("".join(child.itertext())))
    return False


def _methods_sections(root: ET.Element) -> list[ET.Element]:
    found: list[ET.Element] = []

    def walk(el: ET.Element) -> None:
        for child in el:
            if _local(child.tag) == "sec" and _is_methods_sec(child):
                found.append(child)  # nested subsections come along with it
            else:
                walk(child)

    for body in (e for e in root.iter() if _local(e.tag) == "body"):
        walk(body)
    return found


def _paragraphs(el: ET.Element) -> Iterator[str]:
    """Text of outermost <p> elements (nested <p> are included once)."""
    for child in el:
        if _local(child.tag) == "p":
            yield re.sub(r"\s+", " ", "".join(child.itertext())).strip()
        else:
            yield from _paragraphs(child)


def split_sentences(text: str) -> list[str]:
    pieces = _SPLIT.split(text)
    out: list[str] = []
    for piece in pieces:
        if out:
            prev_word = (
                out[-1].rsplit(None, 1)[-1].rstrip(".").lstrip("([\"'“").lower()
                if out[-1] else ""
            )
            if prev_word in _ABBREV or re.fullmatch(r"[a-z]", prev_word):
                out[-1] = f"{out[-1]} {piece}"
                continue
        out.append(piece)
    return [s.strip() for s in out if s.strip()]


_MARKS = re.compile(r"[™®]")


def strip_marks(text: str) -> str:
    """Text with ™ and ® replaced by a space, for matching only (never for
    display). A space, not nothing, so "Cytek®Aurora" still reads as two words,
    as Europe PMC indexes it."""
    return _MARKS.sub(" ", text)


def term_pattern(term: str) -> re.Pattern[str]:
    """Whole-word, case-insensitive; any run of spaces between words. Use it on
    strip_marks(text): "Cytek ® Aurora" -> "Cytek  Aurora" still matches."""
    words = [re.escape(w) for w in strip_marks(term).split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", re.IGNORECASE)


def mentions(text: str, term: str) -> bool:
    return term_pattern(term).search(strip_marks(text)) is not None


_term_pattern = term_pattern  # previous name


def _matching(paragraphs: list[str], terms: list[str], max_sentences: int) -> tuple[list[str], int]:
    patterns = [_term_pattern(t) for t in terms]
    hits: list[tuple[int, int, str]] = []  # (-distinct terms, position, sentence)
    pos = 0
    for para in paragraphs:
        for sent in split_sentences(para):
            plain = strip_marks(sent)
            n = sum(1 for p in patterns if p.search(plain))
            if n:
                hits.append((-n, pos, sent))
            pos += 1
    chosen = sorted(hits)[:max_sentences]
    chosen.sort(key=lambda h: h[1])  # back to document order
    return [h[2] for h in chosen], max(0, len(hits) - max_sentences)


def matching_paragraphs(xml_text: str, pattern: re.Pattern[str]) -> list[str] | None:
    """Every paragraph that matches, with ™ and ® replaced by a space: those in Methods
    sections, or, when none matches there, those in the whole body (as extract_sentences).
    None when the XML cannot be read."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    bodies = [b for b in root.iter() if _local(b.tag) == "body"]
    for sections in (_methods_sections(root), bodies):
        found = [t for sec in sections for p in _paragraphs(sec)
                 if pattern.search(t := strip_marks(p))]
        if found:
            return found
    return []


def extract_sentences(xml_text: str, terms: list[str], *, max_sentences: int = 4) -> Extraction:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return Extraction(error=f"full text is not valid XML ({exc})")

    methods = _methods_sections(root)
    result = Extraction(methods_found=bool(methods))
    methods_paras = [p for sec in methods for p in _paragraphs(sec)]
    sents, extra = _matching(methods_paras, terms, max_sentences)
    if sents:
        result.sentences, result.truncated, result.in_methods = sents, extra, True
        return result

    body_paras = [p for b in root.iter() if _local(b.tag) == "body" for p in _paragraphs(b)]
    sents, extra = _matching(body_paras, terms, max_sentences)
    result.sentences, result.truncated = sents, extra
    return result
