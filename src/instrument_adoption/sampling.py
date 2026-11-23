"""Random paper samples for hand-checking the STRICT / BROAD counts.

which:
  "strict"     - papers matched by STRICT
  "broad_only" - papers matched by BROAD but not STRICT
  "pre_launch" - papers matched by BROAD in years before the launch year

The full ID list is fetched (cursorMark + resultType=idlist), sorted, and
sampled locally with a seeded RNG, so the same seed on the same result set
gives the same papers regardless of server ordering.

A paper is never dropped: if its metadata or full text cannot be loaded the
missing fields are None and the quote is "quote unavailable".
"""

from __future__ import annotations

import datetime as dt
import random
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Literal

from . import queries
from .counts import year_range
from .europepmc import ARTICLE_URL, DOI_URL, EuropePMC, PopulationTooLarge
from .fulltext import extract_sentences
from .registry import Product

Which = Literal["strict", "broad_only", "pre_launch"]
QUOTE_UNAVAILABLE = "quote unavailable"


@dataclass
class SampledPaper:
    set: str
    source: str
    id: str
    pmcid: str | None
    title: str | None = None
    year: int | None = None
    journal: str | None = None
    europepmc_url: str = ""
    doi_url: str | None = None
    sentences: list[str] = field(default_factory=list)
    quote: str = QUOTE_UNAVAILABLE
    quote_note: str = ""


@dataclass
class SampleResult:
    product: str
    which: str
    year: int | None
    years_searched: list[int] | None
    seed: int
    query: str | None
    population: int | None  # None = ID list unavailable
    n_requested: int
    papers: list[SampledPaper] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _terms_for(product: Product, which: str, clauses: queries.ProductClauses) -> list[str]:
    if which == "strict":
        return list(clauses.strict_terms)
    # broad_only / pre_launch: show both the bare name and its company term
    return list(dict.fromkeys([*clauses.bare_terms, *product.must_appear_with,
                               *clauses.strict_terms]))


def _clause_and_years(
    product: Product, which: str, year: int | None, today: dt.date,
    clauses: queries.ProductClauses,
) -> tuple[str | None, list[int] | None, list[str]]:
    notes: list[str] = []
    if which == "strict":
        if clauses.strict is None:
            notes.append("No STRICT terms for this product; nothing to sample.")
        return clauses.strict, [year] if year else None, notes
    if which == "broad_only":
        clause = queries.broad_only_clause(clauses)
        if clause is None:
            notes.append("STRICT and BROAD are the same query; broad_only is empty.")
        return clause, [year] if year else None, notes
    if which == "pre_launch":
        if product.launch_year is None:
            raise ValueError("pre_launch needs a Launch year for this product.")
        if year is not None:
            if year >= product.launch_year:
                raise ValueError(f"{year} is not before launch year {product.launch_year}.")
            years = [year]
        else:
            years = list(range(year_range(product.launch_year, today.year).start,
                               product.launch_year))
        if not years:
            notes.append("No pre-launch years in the counting window.")
            return None, years, notes
        return clauses.broad, years, notes
    raise ValueError(f"which must be strict, broad_only or pre_launch, not {which!r}")


def sample(
    product: Product,
    which: Which,
    n: int,
    year: int | None = None,
    *,
    epmc: EuropePMC,
    seed: int | None = None,
    today: Callable[[], dt.date] = dt.date.today,
    max_population: int = 20000,
    max_sentences: int = 4,
) -> SampleResult:
    """Pick papers and load title / links / Methods sentences for each."""
    result = select(product, which, n, year, epmc=epmc, seed=seed, today=today,
                    max_population=max_population)
    result.papers = [
        load_paper(epmc, product, p, max_sentences=max_sentences) for p in result.papers
    ]
    return result


def select(
    product: Product,
    which: Which,
    n: int,
    year: int | None = None,
    *,
    epmc: EuropePMC,
    seed: int | None = None,
    today: Callable[[], dt.date] = dt.date.today,
    max_population: int = 20000,
) -> SampleResult:
    """Phase 1: pick the papers (IDs only; no metadata or full-text calls)."""
    if n < 1:
        raise ValueError("n must be >= 1")
    if seed is None:
        seed = random.SystemRandom().randrange(2**32)

    clauses = queries.build_clauses(product)
    clause, years, notes = _clause_and_years(product, which, year, today(), clauses)
    query = queries.with_years(clause, years) if clause else None
    result = SampleResult(product=product.name, which=which, year=year, years_searched=years,
                          seed=seed, query=query, population=None, n_requested=n, notes=notes)
    if query is None:
        result.population = 0
        return result

    try:
        ids = epmc.fetch_ids(query, max_results=max_population)
    except PopulationTooLarge as exc:
        result.notes.append(f"Not sampled: {exc}. Narrow with a year.")
        return result
    if ids is None:
        result.notes.append("ID list unavailable (Europe PMC call failed); nothing sampled.")
        return result

    population = sorted(ids.records)
    result.population = len(population)
    if len(population) != ids.hit_count:
        result.notes.append(
            f"hitCount was {ids.hit_count} but {len(population)} IDs were returned."
        )
    if n >= len(population):
        chosen = population
        if n > len(population):
            result.notes.append(f"Only {len(population)} papers in this set; all returned.")
    else:
        chosen = sorted(random.Random(seed).sample(population, n))

    for source, ext_id in chosen:
        result.papers.append(SampledPaper(
            set=which, source=source, id=ext_id, pmcid=ids.records[(source, ext_id)],
            europepmc_url=ARTICLE_URL.format(source=source, id=ext_id),
            quote_note="not loaded yet",
        ))
    return result


def load_paper(
    epmc: EuropePMC, product: Product, selected: SampledPaper, *, max_sentences: int = 4
) -> SampledPaper:
    """Phase 2: fetch metadata and Methods sentences for one selected paper.

    Never raises for network problems; missing parts are reported in quote_note.
    """
    terms = _terms_for(product, selected.set, queries.build_clauses(product))
    paper = SampledPaper(set=selected.set, source=selected.source, id=selected.id,
                         pmcid=selected.pmcid, europepmc_url=selected.europepmc_url)
    source, ext_id = selected.source, selected.id
    notes: list[str] = []

    meta = epmc.article_meta(source, ext_id)
    if meta is None:
        notes.append("metadata unavailable")
    else:
        paper.title = meta.get("title")
        paper.journal = meta.get("journalTitle")
        year_raw = str(meta.get("pubYear") or "")
        paper.year = int(year_raw) if year_raw.isdigit() else None
        if meta.get("doi"):
            paper.doi_url = DOI_URL.format(doi=meta["doi"])
        paper.pmcid = paper.pmcid or meta.get("pmcid")

    if not paper.pmcid:
        notes.append("no PMCID, so no full text")
    else:
        xml_text = epmc.full_text_xml(paper.pmcid)
        if xml_text is None:
            notes.append("full text unavailable (Europe PMC call failed)")
        else:
            ext = extract_sentences(xml_text, terms, max_sentences=max_sentences)
            if ext.error:
                notes.append(ext.error)
            elif not ext.sentences:
                notes.append("no sentence naming the product found in full text")
            else:
                paper.sentences = ext.sentences
                paper.quote = " … ".join(ext.sentences)
                if not ext.in_methods:
                    notes.append(
                        "not found in a detected Methods section; sentence is from the body"
                        if ext.methods_found else
                        "no Methods section detected; sentence is from the body"
                    )
                if ext.truncated:
                    notes.append(f"{ext.truncated} more matching sentence(s) not shown")

    paper.quote_note = "; ".join(notes)
    return paper
