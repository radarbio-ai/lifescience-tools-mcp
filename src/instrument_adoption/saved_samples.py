"""Save a sample's paper IDs to JSON, and show a saved sample BY ID.

A seed alone does not reproduce a sample: the result set grows (new papers
are indexed every day), so the same seed later picks different papers.
The saved IDs are the record of what was sampled.

File: <dir>/<product>_<set>_seed<seed>_<YYYY-MM-DD>.json (never overwritten;
a suffix _2, _3, ... is added). <dir> comes from INSTRUMENT_SAMPLES_DIR or
an explicit argument; there is no default path.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable
from pathlib import Path

from lstools_common.config import ConfigError, env

from .europepmc import ARTICLE_URL, METHOD_VERSION, EuropePMC, source_info
from .registry import Product
from .sampling import SampledPaper, SampleResult, load_paper

ENV_SAMPLES_DIR = "INSTRUMENT_SAMPLES_DIR"
FORMAT_VERSION = 1


def resolve_dir(directory: str | Path | None = None) -> Path:
    if directory is not None:
        return Path(directory).expanduser()
    raw = env(ENV_SAMPLES_DIR)
    if raw is None:
        raise ConfigError(f"Environment variable {ENV_SAMPLES_DIR} is not set.")
    return Path(raw).expanduser()


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-") or "product"


def to_record(result: SampleResult, *, date: dt.date, note: str | None = None) -> dict:
    rec = {
        "format_version": FORMAT_VERSION,
        "product": result.product,
        "set": result.which,
        "seed": result.seed,
        "date": date.isoformat(),
        "set_size": result.population,
        "papers": [{"source": p.source, "id": p.id, "pmcid": p.pmcid} for p in result.papers],
        "query": result.query,
        "years_searched": result.years_searched,
        "n_requested": result.n_requested,
        "notes": list(result.notes),
        **source_info(),
        "method_version": result.method_version,  # version the sample was drawn under
        "registry": result.registry,
    }
    if note:
        rec["notes"].append(note)
    return rec


def save_sample(
    result: SampleResult, directory: str | Path | None = None, *,
    today: Callable[[], dt.date] = dt.date.today, note: str | None = None,
) -> Path:
    """Write the sample's IDs; returns the new file's path."""
    if result.population is None:
        raise ValueError("Sample has no ID list (Europe PMC call failed); nothing to save.")
    folder = resolve_dir(directory)
    folder.mkdir(parents=True, exist_ok=True)
    date = today()
    stem = f"{_slug(result.product)}_{result.which}_seed{result.seed}_{date.isoformat()}"
    path = folder / f"{stem}.json"
    n = 2
    while path.exists():
        path = folder / f"{stem}_{n}.json"
        n += 1
    rec = to_record(result, date=date, note=note)
    path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def read_sample(path: str | Path) -> SampleResult:
    """The saved sample with its papers selected but not loaded (no network)."""
    rec = json.loads(Path(path).read_text(encoding="utf-8"))
    missing = [k for k in ("product", "set", "seed", "date", "set_size", "papers") if k not in rec]
    if missing:
        raise ValueError(f"not a saved sample (missing {missing})")  # never the path
    result = SampleResult(
        product=rec["product"], which=rec["set"], year=None,
        years_searched=rec.get("years_searched"), seed=rec["seed"], query=rec.get("query"),
        population=rec["set_size"], n_requested=rec.get("n_requested", len(rec["papers"])),
        notes=[*rec.get("notes", []), f"saved sample from {rec['date']}, loaded by ID"],
        registry=rec.get("registry"),
        method_version=rec.get("method_version", "unknown"),
    )
    for p in rec["papers"]:
        result.papers.append(SampledPaper(
            set=rec["set"], source=p["source"], id=p["id"], pmcid=p.get("pmcid"),
            europepmc_url=ARTICLE_URL.format(source=p["source"], id=p["id"]),
            quote_note="not loaded yet",
        ))
    return result


def show_sample(path: str | Path, product: Product, *, epmc: EuropePMC,
                max_sentences: int = 4) -> SampleResult:
    """Load a saved sample's papers BY ID (no search, no re-sampling)."""
    result = read_sample(path)
    if result.product.casefold() != product.name.casefold():
        raise ValueError(f"saved sample is of {result.product!r}, not {product.name!r}")
    result.papers = [load_paper(epmc, product, p, max_sentences=max_sentences)
                     for p in result.papers]
    if result.method_version != METHOD_VERSION:
        result.notes.append(f"sample was drawn under method {result.method_version}; "
                            f"current method is {METHOD_VERSION}, so its set may differ")
    return result
