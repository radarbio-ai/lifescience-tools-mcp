"""Revenue sentences from an EX-99.1 earnings release (company reported results, Part 3). No mcp.

Rules (decided 2026-12-07/08):
- Python's built-in html.parser only. Text inside <table> is not read (table lines are a later
  part); script and style are ignored. A new text block starts at each block-level tag.
- A figure = one sentence with a revenue term (revenue, revenues, sales, net sales) AND a dollar
  amount. Quoted from the decoded text with whitespace runs shown as one space and a leading
  bullet (•) left out; footnote markers such as "core(1)" stay as written. Sentences with only a
  growth rate are not figures.
- Excluded: cost of revenue/sales, expenses ("Sales and marketing expenses ..."), deferred
  revenue, proceeds from sales, non-GAAP definitions, forward-looking boilerplate and "about the
  company" lines. A sentence whose subject is an expense ("General and administrative expenses
  were ...", "Operating expenses for the quarter increased ...", "Cost of ...") is excluded
  whatever words follow (decided 2026-12-08: "sales commission" is not a revenue term).
- Covers: "segment: <name as written>" | "company total (<SEC filer name>)" | "unclear".
  A sentence whose subject is organic revenue is never "company total".
- Flags as written: core, organic, non-GAAP, constant currency, currency-neutral, prior year
  comparable; then guidance (shown, not dropped).
- Duplicates kept, in document order. No calculations, sums, growth rates or ranks.
- A warning when a text block ends mid-sentence and the next begins in lowercase; a block holding
  only a page number is skipped when finding the next. Sentences are not joined. No warning when
  either excerpt (or the 20 characters beyond it) holds an email address (also written &#64;)
  or a phone number: a press-contact block is not a page break (decided 2026-12-08).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

NOTE_QUOTED = ("Sentences are quoted from the exhibit's text with HTML codes decoded, runs of "
               "spaces shown as one space, and a leading bullet (•) left out.")
NOTE_TABLES_NOT_READ = ("Text inside tables was not read; a figure given only in a table is "
                        "not shown.")
NOTE_GROWTH_ONLY = ("A sentence with a revenue term but no dollar amount (for example a growth "
                    "rate alone) is not counted as a figure.")
NOTE_NO_SEGMENT = "Segment revenue was not found in sentences."
NOTE_NO_FIGURES = "No sentence with a revenue term and a dollar amount was found."
PAGE_SPLIT_WARNING = ("A text block ends mid-sentence and the next begins in lowercase (perhaps "
                      "a page break); the sentence is not joined")

UNCLEAR = "unclear"
NO_SEC_NAME = "SEC filer name not known"

_BLOCK_TAGS = frozenset({
    "address", "article", "blockquote", "body", "br", "center", "dd", "div", "dl", "dt",
    "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "html", "li", "ol", "p",
    "section", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
})
_SKIP_TAGS = frozenset({"script", "style"})


@dataclass(frozen=True)
class Figure:
    sentence: str
    covers: str
    flags: tuple[str, ...]


@dataclass
class Extraction:
    figures: list[Figure] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ---- text blocks ------------------------------------------------------------------------------

class _Blocks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)  # also maps &#149; etc. as browsers do
        self.blocks: list[tuple[str, bool]] = []  # (text, inside a table)
        self._buf: list[str] = []
        self._tables = 0
        self._skip = 0

    def _flush(self) -> None:
        text = " ".join("".join(self._buf).split())  # str.split also splits on nbsp, en space
        self._buf = []
        if text:
            self.blocks.append((text, self._tables > 0))

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        if tag in _BLOCK_TAGS:
            self._flush()
        if tag == "table":
            self._tables += 1

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if tag in _BLOCK_TAGS:
            self._flush()
        if tag == "table":
            self._tables = max(0, self._tables - 1)

    def handle_data(self, data):
        if not self._skip:
            self._buf.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


def _blocks(html: str) -> list[tuple[str, bool]]:
    parser = _Blocks()
    parser.feed(html)
    parser.close()
    return parser.blocks


def document_text(html: str) -> str:
    """Every text block, tables included, decoded and whitespace-collapsed, one per line."""
    return "\n".join(text for text, _ in _blocks(html))


# ---- sentences --------------------------------------------------------------------------------

_SPLIT = re.compile(r"(?<=[.!?])([”\"’)]*)\s+(?=[A-Z“\"(\[•])")
_ABBREV = re.compile(
    r"\b(?:U\.S|U\.K|Inc|Corp|Co|Ltd|No|Nos|vs|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|"
    r"Dec|St|Mr|Ms|Dr|approx|e\.g|i\.e)\.$")
_INITIAL = re.compile(r"(?:^|\s)[A-Z]\.$")


def split_sentences(text: str) -> list[str]:
    out: list[str] = []
    start = 0
    for m in _SPLIT.finditer(text):
        end = m.end(1)
        head = text[start:end]
        bare = head.rstrip("”\"’)")
        if _ABBREV.search(bare) or _INITIAL.search(bare):
            continue
        out.append(head.strip())
        start = m.end()
    out.append(text[start:].strip())
    return [s for s in out if s]


# ---- one sentence -----------------------------------------------------------------------------

_TERM = re.compile(r"\b(?:net sales|revenues?|sales)\b", re.I)
_DOLLAR = re.compile(r"\$\s?\d")
_NOT_REVENUE = re.compile(
    r"\b(?:costs? of (?:net )?(?:revenues?|sales)|deferred revenues?|proceeds from (?:the )?"
    r"sales?|sales and marketing|sales operations)\b", re.I)
_EXCLUDE = re.compile(
    r"non-GAAP (?:financial )?measures?\b|\bwe define\b|\bis defined as\b|does not reconcile|"
    r"\bwe use certain\b|\bwe exclude\b|excludes the impact|rounded to the nearest|"
    r"forward-looking statements|risks and uncertainties|safe harbor|actual results may differ|"
    r"\bemploys\b|\bemployees\b|annual revenue|world leader|\bBased in\b", re.I)
_QUALIFIERS = (
    ("core", re.compile(r"\bcore\b", re.I)),
    ("organic", re.compile(r"\borganic\b", re.I)),
    ("non-GAAP", re.compile(r"\bnon-GAAP\b", re.I)),
    ("constant currency", re.compile(r"\bconstant currency\b", re.I)),
    ("currency-neutral", re.compile(r"\bcurrency-neutral\b", re.I)),
    ("prior year comparable", re.compile(r"\bprior year comparable\b", re.I)),
)
_GUIDANCE = re.compile(r"(?<![-\w])(?:expects?|expected|outlook|guidance|anticipates?|anticipated|"
                       r"forecasts?|forecasted|projected)\b", re.I)
_SEGMENT = re.compile(r"\b((?:[A-Z][\w&-]*\s+(?:and\s+)?)*[A-Z][\w&-]*\s+"
                      r"(?:segment|Segment|Division|Group|Business Unit|business))\b")
_PERIOD = r"(?:full[- ]year|fiscal year|(?:first|second|third|fourth)[- ]quarter)"
# Subject is organic revenue (never "company total", decided 2026-12-08): "Organic revenue ...",
# or after one introductory phrase, "Including ..., full-year 2026 organic reported revenue ...".
_ORGANIC_SUBJECT = re.compile(
    rf"^(?:(?:Including|Excluding|On|In|For|At|As|With)\b[^,]*,\s*)?"
    rf"(?:{_PERIOD}(?: 20\d\d)?\s+)?organic (?:reported )?revenues?\b", re.I)
# Subject is an expense (excluded whatever follows): optional introductory phrase and period,
# expense-type words, "expense(s)", an optional "for/in ..." phrase, then a verb; or "Cost(s) of".
_EXPENSE_WORDS = (r"(?:total|gaap|non-gaap|adjusted|operating|general|and|administrative|research|"
                  r"development|selling|sales|marketing|r&d|sg&a|other|interest|restructuring|"
                  r"stock-based|compensation|acquisition-related|amortization)")
_INTRO = r"(?:(?:In|For|During)\b[^,]*,\s*)?"
_EXPENSE_SUBJECT = re.compile(
    rf"^{_INTRO}(?:{_PERIOD}(?: 20\d\d)?\s+)?(?:{_EXPENSE_WORDS}\s+)*expenses?\b"
    rf"(?:\s+(?:for|in)\b[^,.;$]{{0,60}}?)?\s+(?:were|was|are|is|increased|decreased|rose|fell|"
    rf"grew|declined|totaled|totalled|amounted)\b"
    rf"|^{_INTRO}(?:Total\s+)?(?:GAAP\s+|non-GAAP\s+)?Costs? of\b", re.I)
_NOT_TOTAL = re.compile(r"^Revenues? from\b|\bacquired business\b")
_TOTAL_START = re.compile(
    rf"^(?:Total\b|Revenues?\b|Net sales\b|The Company\b|"
    rf"{_PERIOD}(?: 20\d\d)? (?:total )?(?:net sales|revenues?)\b)", re.I)
_TOTAL_ANYWHERE = re.compile(
    rf"today reported revenue|\bTotal Company\b|"
    rf"\b{_PERIOD} 20\d\d (?:reported )?revenues? (?:is|are) expected", re.I)


def _covers(sentence: str, sec_name: str | None) -> str:
    seg = _SEGMENT.search(sentence)
    if seg:
        return "segment: " + re.sub(r"^The\s+", "", seg.group(1))
    if _NOT_TOTAL.search(sentence) or _ORGANIC_SUBJECT.search(sentence):
        return UNCLEAR
    first = re.split(r"[\s,]+", sec_name.strip())[0].lower() if sec_name else ""
    if (_TOTAL_START.search(sentence) or _TOTAL_ANYWHERE.search(sentence)
            or (first and sentence.lower().startswith(first + " "))):
        return f"company total ({sec_name or NO_SEC_NAME})"
    return UNCLEAR


def _figure(sentence: str, sec_name: str | None) -> Figure | None:
    if not _TERM.search(sentence) or not _DOLLAR.search(sentence):
        return None
    if not _TERM.search(_NOT_REVENUE.sub(" ", sentence)) or _EXCLUDE.search(sentence):
        return None
    if _EXPENSE_SUBJECT.search(sentence):
        return None
    flags = tuple(name for name, rx in _QUALIFIERS if rx.search(sentence))
    if _GUIDANCE.search(sentence):
        flags += ("guidance",)
    return Figure(sentence, _covers(sentence, sec_name), flags)


# ---- page-break warnings ----------------------------------------------------------------------

_PAGE_NUMBER = re.compile(r"\d{1,3}")
_ENDS_SENTENCE = re.compile(r"[.!?:;”\"’)]$")
_EXCERPT = 60
_MARGIN = 20  # also look a little past each excerpt, so a cut-off address or number counts
# &#64; / &#x40; are already "@" in the decoded text; any word character on both sides of "@"
# counts, so an address cut at the excerpt's edge is still found.
_EMAIL = re.compile(r"[\w.+-]@[\w-]")
_PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]\d{4}(?!\d)")


def _contact_details(text: str) -> bool:
    return bool(_EMAIL.search(text) or _PHONE.search(text))


def _page_split_warnings(prose: list[str]) -> list[str]:
    blocks = [b for b in prose if not _PAGE_NUMBER.fullmatch(b)]
    out = []
    for a, b in zip(blocks, blocks[1:]):
        if not _ENDS_SENTENCE.search(a) and b[:1].islower():
            if _contact_details(a[-(_EXCERPT + _MARGIN):]) or _contact_details(
                    b[:_EXCERPT + _MARGIN]):
                continue
            out.append(f'{PAGE_SPLIT_WARNING}: "…{a[-_EXCERPT:]}" / "{b[:_EXCERPT]}…"')
    return out


# ---- one exhibit ------------------------------------------------------------------------------

def extract_figures(html: str, sec_name: str | None) -> Extraction:
    prose = [text for text, in_table in _blocks(html) if not in_table]
    out = Extraction(notes=[NOTE_QUOTED, NOTE_TABLES_NOT_READ, NOTE_GROWTH_ONLY],
                     warnings=_page_split_warnings(prose))
    for block in prose:
        for sentence in split_sentences(block):
            fig = _figure(re.sub(r"^•\s*", "", sentence), sec_name)
            if fig is not None:
                out.figures.append(fig)
    if not out.figures:
        out.notes.append(NOTE_NO_FIGURES)
    elif not any(f.covers.startswith("segment: ") for f in out.figures):
        out.notes.append(NOTE_NO_SEGMENT)
    return out
