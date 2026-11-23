"""Render sample results as a Markdown hand-check table."""

from __future__ import annotations

import re

from .sampling import SampledPaper, SampleResult


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    return re.sub(r"\s+", " ", text).replace("|", "\\|").strip()


def flag_mentions(sentences: list[str], term: str) -> str:
    """'Y' if any sentence contains term, 'N' if not, '' if there is no quote."""
    if not sentences:
        return ""
    pattern = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.IGNORECASE)
    return "Y" if any(pattern.search(s) for s in sentences) else "N"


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
    row = [str(i), p.set, p.year if p.year is not None else "unavailable",
           p.title if p.title is not None else "unavailable", links, sentence, ""]
    if flag_term:
        row.append(flag_mentions(p.sentences, flag_term))
    return "| " + " | ".join(_cell(c) if k != 4 else c for k, c in enumerate(row)) + " |"
