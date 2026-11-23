"""Render sample results as a Markdown hand-check table or CSV."""

from __future__ import annotations

import html
import re

from .fulltext import mentions
from .sampling import SampledPaper, SampleResult

# Real tags only (<i>, </sub>, <span class="x">, <br/>), so a literal
# "< 5 and > 2" in a title is left alone.
_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9:-]*(?:\s[^<>]{0,200})?/?>")


def plain_title(raw: str | None) -> str | None:
    """Unescape HTML entities (also double-escaped ones like &amp;lt;) and
    drop tags such as <i> and <sub>. The raw title is kept elsewhere."""
    if raw is None:
        return None
    text = raw
    for _ in range(3):  # "&amp;lt;i&amp;gt;" -> "&lt;i&gt;" -> "<i>"
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    text = _TAG.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def describe_call(call: dict | None) -> str:
    """'ok (1 try, 0.8s)' / 'failed: timeout (1 try, 30.0s)' / '' if not made."""
    if not call:
        return ""
    tries = f"{call['attempts']} {'try' if call['attempts'] == 1 else 'tries'}"
    head = "ok" if call["ok"] else f"failed: {call['reason']}"
    return f"{head} ({tries}, {call['seconds']}s)"


CSV_COLUMNS = (
    "row", "set", "source", "id", "pmcid", "year", "title", "journal", "europepmc_url",
    "doi_url", "open_access", "sentence", "note", "metadata_call", "fulltext_call",
    "flag", "verdict",
)


def csv_row(i: int, p: SampledPaper, *, flag_term: str | None = None) -> dict[str, str]:
    """One CSV row; title is plain text, verdict is left empty."""
    calls = {c["call"]: c for c in p.calls}
    oa = {True: "Y", False: "N", None: ""}[p.open_access]
    return {
        "row": str(i), "set": p.set, "source": p.source, "id": p.id, "pmcid": p.pmcid or "",
        "year": "" if p.year is None else str(p.year), "title": plain_title(p.title) or "",
        "journal": p.journal or "", "europepmc_url": p.europepmc_url,
        "doi_url": p.doi_url or "", "open_access": oa,
        "sentence": "" if p.quote == "quote unavailable" else p.quote,
        "note": p.quote_note, "metadata_call": describe_call(calls.get("metadata")),
        "fulltext_call": describe_call(calls.get("fulltext")),
        "flag": flag_mentions(p.sentences, flag_term) if flag_term else "",
        "verdict": "",
    }


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    return re.sub(r"\s+", " ", text).replace("|", "\\|").strip()


def flag_mentions(sentences: list[str], term: str) -> str:
    """'Y' if any sentence contains term, 'N' if not, '' if there is no quote."""
    if not sentences:
        return ""
    return "Y" if any(mentions(s, term) for s in sentences) else "N"


def to_markdown(
    results: list[SampleResult], *, title: str, flag_term: str | None = None
) -> str:
    lines = header_lines(results, title=title, flag_term=flag_term)
    i = 0
    for r in results:
        for p in r.papers:
            i += 1
            lines.append(row_line(i, p, flag_term=flag_term))
    lines.append("")
    return "\n".join(lines)


def header_lines(
    results: list[SampleResult], *, title: str, flag_term: str | None = None
) -> list[str]:
    """Title, per-set summary and the table header (no rows)."""
    lines = [f"# {title}", ""]
    regs = {(r.registry or {}).get("label") for r in results}
    for label in sorted(x for x in regs if x):
        lines.append(f"Registry: {label}")
    versions = sorted({r.method_version for r in results})
    lines += [f"Method version: {', '.join(versions)}", ""]
    for r in results:
        lines.append(
            f"- **{r.which}**: population {r.population if r.population is not None else 'unavailable'}, "
            f"sampled {len(r.papers)}, seed {r.seed}"
            + (f", years {r.years_searched}" if r.years_searched else ", any year")
        )
        lines.append(f"  - query: `{r.query}`")
        for note in r.notes:
            lines.append(f"  - note: {note}")
    lines.append("")

    header = ["#", "set", "year", "title", "link", "sentence", "my verdict"]
    if flag_term:
        header.append(f"{flag_term}?")
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "---|" * len(header))
    return lines


def row_line(i: int, p: SampledPaper, *, flag_term: str | None = None) -> str:
    links = f"[Europe PMC]({p.europepmc_url})"
    if p.doi_url:
        links += f" · [DOI]({p.doi_url})"
    sentence = p.quote
    if p.quote_note:
        sentence += f" _({p.quote_note})_"
    title = plain_title(p.title)
    row = [str(i), p.set, p.year if p.year is not None else "unavailable",
           title if title is not None else "unavailable", links, sentence, ""]
    if flag_term:
        row.append(flag_mentions(p.sentences, flag_term))
    return "| " + " | ".join(_cell(c) if k != 4 else c for k, c in enumerate(row)) + " |"
