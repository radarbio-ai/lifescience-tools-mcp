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
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Literal

from . import queries
from .counts import check_years, registry_provenance, year_range
from .europepmc import (
    ARTICLE_URL,
    DOI_URL,
    METHOD_VERSION,
    EuropePMC,
    PopulationTooLarge,
    QueryRejected,
)
from .fulltext import extract_sentences
from .registry import Product
from lstools_common.http import Result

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
    open_access: bool | None = None  # from Europe PMC isOpenAccess; None = unknown
    calls: list[dict] = field(default_factory=list)  # one entry per HTTP call made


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
    registry: dict | None = None    # registry_provenance(product): file name, rows, Ready
    method_version: str = METHOD_VERSION

    def to_dict(self) -> dict:
        return asdict(self)


def _terms_for(product: Product, which: str, clauses: queries.ProductClauses) -> list[str]:
    if which == "strict":
        return list(clauses.strict_terms)
    # broad_only / pre_launch: show both the bare name and its company term
    return list(dict.fromkeys([*clauses.bare_terms, *product.must_appear_with,
                               *clauses.strict_terms]))


def _requested_years(year: int | None, years: Sequence[int] | None,
                     today: dt.date) -> list[int] | None:
    """The years asked for, sorted, each once; None = not limited. Raises ValueError."""
    if year is not None and years is not None:
        raise ValueError("give year or years, not both")
    if years is not None and not years:
        raise ValueError("years is empty")
    asked = [year] if year is not None else years
    if asked is None:
        return None
    for y in asked:  # the query check lets PUB_YEAR:[2024, 2025] through
        if type(y) is not int:
            raise ValueError(f"a year must be a whole number, got {y!r}")
    if years is not None:
        check_years(min(asked), max(asked), today.year)
    return sorted(set(asked))


def _clause_and_years(
    product: Product, which: str, asked: list[int] | None, today: dt.date,
    clauses: queries.ProductClauses,
) -> tuple[str | None, list[int] | None, list[str]]:
    notes: list[str] = []
    if which == "strict":
        if clauses.strict is None:
            notes.append("No STRICT terms for this product; nothing to sample.")
        return clauses.strict, asked, notes
    if which == "broad_only":
        clause = queries.broad_only_clause(clauses)
        if clause is None:
            notes.append("STRICT and BROAD are the same query; broad_only is empty.")
        return clause, asked, notes
    if which == "pre_launch":
        if product.launch_year is None:
            raise ValueError("pre_launch needs a Launch year for this product.")
        if asked is not None:
            if asked[-1] >= product.launch_year:
                raise ValueError(f"{asked[-1]} is not before launch year {product.launch_year}.")
            years = asked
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
    years: Sequence[int] | None = None,
) -> SampleResult:
    """Pick papers and load title / links / Methods sentences for each."""
    result = select(product, which, n, year, epmc=epmc, seed=seed, today=today,
                    max_population=max_population, years=years)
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
    years: Sequence[int] | None = None,
) -> SampleResult:
    """Phase 1: pick the papers (IDs only; no metadata or full-text calls).

    years: draw one sample from several publication years together (instead of year). The
    years are not balanced: each paper in them is equally likely to be drawn."""
    if n < 1:
        raise ValueError("n must be >= 1")
    if seed is None:
        seed = random.SystemRandom().randrange(2**32)

    clauses = queries.build_clauses(product)
    now = today()
    clause, searched, notes = _clause_and_years(product, which, _requested_years(year, years, now),
                                                now, clauses)
    query = queries.with_years(clause, searched) if clause else None
    result = SampleResult(product=product.name, which=which, year=year, years_searched=searched,
                          seed=seed, query=query, population=None, n_requested=n, notes=notes,
                          registry=registry_provenance(product))
    if query is None:
        result.population = 0
        return result

    try:
        ids = epmc.fetch_ids(query, max_results=max_population)
    except PopulationTooLarge as exc:
        result.notes.append(f"Not sampled: {exc}. Narrow with a year.")
        return result
    except QueryRejected as exc:
        result.notes.append(f"Not sampled: query {exc}.")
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
    epmc: EuropePMC, product: Product, selected: SampledPaper, *, max_sentences: int = 4,
    non_oa_retries: int = 0,
) -> SampledPaper:
    """Phase 2: fetch metadata and Methods sentences for one selected paper.

    Never raises for network problems; missing parts are reported in
    quote_note, and every call (with its failure reason) in paper.calls.
    """
    terms = _terms_for(product, selected.set, queries.build_clauses(product))
    paper = SampledPaper(set=selected.set, source=selected.source, id=selected.id,
                         pmcid=selected.pmcid, europepmc_url=selected.europepmc_url)
    source, ext_id = selected.source, selected.id
    notes: list[str] = []

    def call(name: str, fn: Callable[[], Result]) -> Result:
        t0 = time.monotonic()
        r = fn()
        paper.calls.append({"call": name, "ok": r.value is not None, "reason": r.reason,
                            "attempts": r.attempts,
                            "seconds": round(time.monotonic() - t0, 1)})
        return r

    meta_r = call("metadata", lambda: epmc.article_meta_result(source, ext_id))
    meta = meta_r.value
    if meta is None:
        notes.append(f"metadata unavailable ({meta_r.reason})")
    else:
        paper.title = meta.get("title")
        paper.journal = meta.get("journalTitle")
        year_raw = str(meta.get("pubYear") or "")
        paper.year = int(year_raw) if year_raw.isdigit() else None
        if meta.get("doi"):
            paper.doi_url = DOI_URL.format(doi=meta["doi"])
        paper.pmcid = paper.pmcid or meta.get("pmcid")
        oa = meta.get("isOpenAccess")
        paper.open_access = True if oa == "Y" else False if oa == "N" else None

    if not paper.pmcid:
        notes.append("no PMCID, so no full text")
    else:
        # Europe PMC often times out or returns 500 for papers that are not
        # open access: one try only, so they cannot use up the time budget.
        retries = non_oa_retries if paper.open_access is False else None
        ft = call("fulltext", lambda: epmc.full_text_xml_result(paper.pmcid,
                                                                max_retries=retries))
        xml_text = ft.value
        if xml_text is None:
            prefix = "not open access; " if paper.open_access is False else ""
            notes.append(f"{prefix}full text unavailable (Europe PMC: {ft.reason})")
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
