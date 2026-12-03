"""Hand-check sheet for one Registry row: 20 STRICT papers from 2024-2025, seed 1.

    uv run --env-file .env python scripts/handcheck_row.py 16                       # plan only
    uv run --env-file .env python scripts/handcheck_row.py 16 --go --limit-min 20   # live

Without --go nothing is sent and nothing is written. Do not pipe the output: progress is
printed per call. Columns: instrument_adoption/row_handcheck.py.

Output: the paper IDs in INSTRUMENT_SAMPLES_DIR (saved before any paper is fetched) and the sheet
local/handcheck_rows/handcheck_row<row>_2024-2025.csv, which lists every paper from the start and
is saved as each row finishes. Run the same command again to continue: papers come from the saved
IDs and are never drawn again; only unfinished rows are fetched; a row in which a person filled
in verdict, notes or model_checked, or pasted a sentence, is never changed. Close the sheet in
the spreadsheet program during a run, or its next save puts the old rows back.

The time limit has the three layers of check_ready_rows.py: no new call after --limit-min, an
alarm per call, and a watchdog thread. Exit codes: 0 finished; 2 stopped early (time limit or
Ctrl-C), finished rows are saved; 1 could not run.
"""

from __future__ import annotations

import csv
import datetime as dt
import math
import signal
import sqlite3
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

from adoption_mcp.budget import Budget
from check_ready_rows import (
    CALL_LIMIT_S,
    WATCHDOG_GRACE_S,
    CallTimeout,
    SetupError,
    _Parser,
    _start_watchdog,
    write_csv,
)
from instrument_adoption import queries, settings
from instrument_adoption import row_handcheck as rh
from instrument_adoption.accuracy import list_samples
from instrument_adoption.europepmc import METHOD_VERSION, EuropePMC
from instrument_adoption.handcheck import csv_row
from instrument_adoption.registry import Product, RegistryError, load_registry
from instrument_adoption.sampling import SampleResult, load_paper, select
from instrument_adoption.saved_samples import read_sample, resolve_dir, save_sample
from lstools_common.cache import Cache
from lstools_common.config import ENV_CACHE_DB, ConfigError, env
from lstools_common.http import HttpClient, Result

OUT = Path(__file__).resolve().parent.parent / "local" / "handcheck_rows"
WHICH, N, YEARS, SEED = "strict", 20, (2024, 2025), 1
DEFAULT_LIMIT_MIN = 20.0
ID_PAGE = 1000                                  # EuropePMC.fetch_ids page size
TYPICAL_PAPER_S, TYPICAL_PAGE_S = 31, 16        # the Nov 2026 Aurora runs; for the estimate only
monotonic = time.monotonic


class GuardedHttp:
    """The three HttpClient calls EuropePMC makes, each with the time limits and a progress
    line. A call that is not made or is ended is a failed Result, never an empty answer."""

    def __init__(self, factory: Callable[[], HttpClient], budget: Budget,
                 say: Callable[[str], None]) -> None:
        self._factory, self._budget, self._say = factory, budget, say
        self._client = factory()
        self._armed = False
        self.where = ""
        self.stopped = False     # the time limit refused or ended a call

    def on_alarm(self, signum, frame) -> None:
        if self._armed:
            raise CallTimeout

    def _guard(self, what: str, call: Callable[[], Result]) -> Result:
        refused = self._budget.before_call(what)
        if refused is not None:
            self.stopped = True
            return Result(None, refused, 0)
        self._say(f"call {self._budget.calls_made}: {self.where}, {what} ...")
        start = monotonic()
        left = self._budget.deadline - start
        try:
            try:
                self._armed = True
                signal.setitimer(signal.ITIMER_REAL, max(min(CALL_LIMIT_S, left), 0.05))
                r = call()
            finally:
                self._armed = False
                signal.setitimer(signal.ITIMER_REAL, 0)
        except CallTimeout:
            limiter = self._client.limiter   # new connections; the request spacing carries on
            self._client.close()
            self._client = self._factory()
            self._client.limiter = limiter
            if left < CALL_LIMIT_S:
                self.stopped = True
                reason = f"call ended: time limit of {self._budget.seconds:g} s reached"
            else:
                reason = f"call ended: call limit of {CALL_LIMIT_S:g} s reached"
            r = Result(None, reason, 1)
        shown = "ok" if r.value is not None else f"failed: {r.reason}"
        self._say(f"  {shown} ({monotonic() - start:.1f} s)")
        return r

    def get_json(self, url, params=None):
        return self._guard("ID page", lambda: self._client.get_json_result(url, params)).value

    def get_json_result(self, url, params=None, **kw) -> Result:
        return self._guard("metadata", lambda: self._client.get_json_result(url, params, **kw))

    def get_text_result(self, url, params=None, **kw) -> Result:
        return self._guard("full text", lambda: self._client.get_text_result(url, params, **kw))

    def close(self) -> None:
        self._client.close()


class KeepsXml(EuropePMC):
    """Keeps the last full text in memory, for the columns read from all of it."""

    last_xml: str | None = None

    def full_text_xml_result(self, pmcid, **kw) -> Result:
        r = super().full_text_xml_result(pmcid, **kw)
        self.last_xml = r.value
        return r


class Sheet:
    """One Registry row: its product, its saved sample (if drawn) and its CSV (if written)."""

    def __init__(self, row: int, out_dir: Path) -> None:
        self.load = load_registry(include_not_ready=True)
        self.product = _product(self.load, row)
        self.clauses = queries.build_clauses(self.product)
        if self.clauses.strict is None:
            raise SetupError(f"row {row} ({self.product.name}) has no STRICT terms")
        self.query = queries.with_years(self.clauses.strict, list(YEARS))
        self.columns = rh.columns(self.product)
        self.path = out_dir / f"handcheck_row{row}_{YEARS[0]}-{YEARS[-1]}.csv"
        self.samples_dir = resolve_dir()
        self.sample = self._find_sample()
        if self.path.exists():
            if self.sample is None:
                raise SetupError(f"{self.path.name} exists but there is no saved sample for "
                                 f"{self.product.name!r} (was the Registry row renamed, or the "
                                 "saved sample moved?); nothing was drawn or changed")
            self.read()

    def _find_sample(self) -> SampleResult | None:
        if not self.samples_dir.is_dir():
            return None
        samples, problems = list_samples(self.samples_dir)
        mine = [s for s in samples if s.product.casefold() == self.product.name.casefold()
                and (s.set, s.seed, s.years_searched) == (WHICH, SEED, YEARS)]
        if len(mine) > 1:
            raise SetupError(f"{len(mine)} saved samples fit this row: "
                             f"{', '.join(s.sample_id for s in mine)}; keep one")
        if not mine:
            if problems:   # one of them may be this row's sample
                raise SetupError(f"saved samples could not be read: {'; '.join(problems)}")
            return None
        return read_sample(self.samples_dir / f"{mine[0].sample_id}.json")

    def read(self) -> list[dict]:
        """The CSV as it is now. Raises SetupError when it is not this sample's sheet."""
        with self.path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if tuple(reader.fieldnames or ()) != self.columns:
                raise SetupError(f"{self.path.name} does not have this script's columns; it was "
                                 "not changed")
            rows = [{c: r.get(c) or "" for c in self.columns} for r in reader]
        if Counter(_key(r) for r in rows) != Counter((p.source, p.id) for p in self.sample.papers):
            raise SetupError(f"the IDs in {self.path.name} are not those of the saved sample; it "
                             "was not changed")
        return rows

    def create(self) -> None:
        """Every sampled paper, not loaded yet."""
        write_csv(self.path, self.columns, [
            self._record(i, p, None, rh.NOT_LOADED) for i, p in enumerate(self.sample.papers, 1)])

    def _record(self, i: int, paper, xml: str | None, status: str) -> dict:
        return {**csv_row(i, paper), **rh.extra_cells(self.product, xml), "notes": "",
                "run_status": status}

    def save(self, i: int, paper, xml: str | None) -> str:
        """Put one loaded paper into the CSV as it is on disk now; returns what was done."""
        rows = self.read()
        at = next(k for k, r in enumerate(rows) if _key(r) == (paper.source, paper.id))
        status = rh.run_status(paper)
        if rh.touched(rows[at]):
            return "filled in by a person meanwhile; not changed"
        if status != rh.LOADED and rows[at]["run_status"] != rh.NOT_LOADED:
            return f"{status}; the earlier try is kept"
        rows[at] = self._record(i, paper, xml, status)
        write_csv(self.path, self.columns, rows)
        return status

    def todo(self) -> list[tuple[int, object]]:
        """(number, saved paper) of the rows still to load."""
        if self.sample is None:
            return []
        papers = list(enumerate(self.sample.papers, 1))
        if not self.path.exists():
            return papers
        need = {_key(r) for r in self.read() if rh.needs_loading(r)}
        return [(i, p) for i, p in papers if (p.source, p.id) in need]


def _key(row: dict) -> tuple[str, str]:
    return row["source"], row["id"]


def _product(load, row: int) -> Product:
    p = next((p for p in load.products if p.row_number == row), None)
    if p is None:
        raise SetupError(f"there is no product in row {row} of {load.info.file}")
    if not p.ready:
        raise SetupError(f"row {row} ({p.name}) is not Ready")
    if load.has_product_type and not settings.is_instrument_type(p.product_type):
        raise SetupError(f"row {row} ({p.name}): Product Type is {p.product_type!r}, not "
                         f"{settings.INSTRUMENT_TYPE}")
    return p


def _cached_sizes(sheet: Sheet) -> dict[int, int | None]:
    """Per-year counts from the cache; nothing is sent (no HTTP client, every call refused)."""
    raw = env(ENV_CACHE_DB)
    cache = Cache(raw if raw and Path(raw).expanduser().is_file() else None)
    try:
        offline = EuropePMC(None, cache)
        return {y: offline.count(queries.for_year(sheet.clauses.strict, y), ttl_seconds=1,
                                 before_call=lambda _q: "plan only").count for y in YEARS}
    finally:
        cache.close()


def print_plan(sheet: Sheet) -> None:
    p, years = sheet.product, ", ".join(map(str, YEARS))
    print(f"Registry: {sheet.load.info.label}")
    for w in sheet.load.warnings:
        print(f"  Registry warning: {w}")
    print(f"row {p.row_number}: {p.name} ({p.company})")
    same = "the same query as BROAD" if sheet.clauses.strict_equals_broad else "BROAD differs"
    print(f"Sample: {WHICH} set ({same}), {N} papers, years {years}, seed {SEED}, "
          f"method {METHOD_VERSION}")
    print(f"Query ({len(sheet.query)} characters): {sheet.query}")
    extra = list(rh.extra_cells(p, None))
    print(f"Extra columns: {', '.join(extra) or 'none'}")
    if rh.sentence_product(p) is not p:
        print('Sentence search also looks for "CytoFLEX" (the query does not)')
    print(f"Sheet: {sheet.path}")
    if sheet.sample is None:
        sizes = _cached_sizes(sheet)
        print("Set size per year (cache): "
              + "; ".join(f"{y}: {'not cached' if n is None else n}" for y, n in sizes.items()))
        papers, seconds = N, N * TYPICAL_PAPER_S
        if None in sizes.values():
            print("IDs: not drawn yet; ID pages: not known")
        else:   # a paper has one publication year, so the years do not overlap
            total = sum(sizes.values())
            pages, papers = max(1, math.ceil(total / ID_PAGE)), min(N, total)
            seconds = papers * TYPICAL_PAPER_S + (pages + 1) * TYPICAL_PAGE_S
            print(f"IDs: not drawn yet; ID pages: {pages} to {pages + 1}")
    else:
        papers = len(sheet.todo())
        seconds = papers * TYPICAL_PAPER_S
        print(f"IDs: saved ({len(sheet.sample.papers)} papers, set size "
              f"{sheet.sample.population}); they are never drawn again")
        if sheet.sample.query != sheet.query:
            print("NOTE: this row's query has changed since the IDs were drawn; the sample "
                  "belongs to the old query")
    print(f"Papers to load: {papers}, up to {2 * papers} calls before retries; about "
          f"{math.ceil(seconds / 60)} min (past runs; it varies)")


def run_live(sheet: Sheet, epmc: KeepsXml, http: GuardedHttp, say: Callable[[str], None],
             today: Callable[[], dt.date]) -> bool:
    """True when every row was tried; False when the time limit stopped it."""
    if sheet.sample is None:
        http.where = "listing the set"
        drawn = select(sheet.product, WHICH, N, epmc=epmc, seed=SEED, today=today, years=YEARS)
        if not drawn.papers:
            if http.stopped:
                return False
            raise SetupError("nothing was drawn or saved: " + ("; ".join(drawn.notes)
                             or "the set is empty"))
        path = save_sample(drawn, sheet.samples_dir, today=today)
        sheet.sample = drawn
        say(f"IDs saved: {path.name} ({len(drawn.papers)} papers, set size {drawn.population})")
        for note in drawn.notes:
            say(f"note: {note}")
    if not sheet.path.exists():
        sheet.create()
    total = len(sheet.sample.papers)
    product = rh.sentence_product(sheet.product)
    for i, selected in sheet.todo():
        http.where, epmc.last_xml = f"row {i} of {total}", None
        paper = load_paper(epmc, product, selected)
        if http.stopped:     # half loaded: the row stays as it was
            return False
        say(f"row {i} of {total}: {sheet.save(i, paper, epmc.last_xml)}")
    return True


def print_summary(sheet: Sheet) -> None:
    if not sheet.path.exists():
        print("No sheet was written.")
        return
    rows = sheet.read()
    print(f"\nRows: {len(rows)}; loaded {sum(r['run_status'] == rh.LOADED for r in rows)}; "
          f"with a sentence {sum(bool(r['sentence']) for r in rows)}; "
          f"with a verdict {sum(bool(r['verdict'].strip()) for r in rows)}")
    left = len(sheet.todo())
    if left:
        print(f"{left} row(s) are not fully loaded; run the same command again to continue.")
    print(f"Sheet: {sheet.path}\nWhen every verdict is filled in (Y, N or ?), save a copy as UTF-8 "
          f"CSV in INSTRUMENT_VERDICTS_DIR, named {sheet.path.stem}_verdicts_YYYY-MM-DD.csv")


def main(argv: Sequence[str] | None = None, *, out_dir: Path = OUT,
         http_factory: Callable[[], HttpClient] = HttpClient,
         today: Callable[[], dt.date] = dt.date.today,
         grace_s: float = WATCHDOG_GRACE_S) -> int:
    ap = _Parser(description="Draw and load the hand-check sheet of one Registry row.")
    ap.add_argument("row", type=int, help="Registry row number (header = row 1)")
    ap.add_argument("--go", action="store_true", help="ask Europe PMC (default: plan only)")
    ap.add_argument("--limit-min", type=float, default=DEFAULT_LIMIT_MIN,
                    help="time limit in minutes (default %(default)g)")
    args = ap.parse_args(argv)

    def cannot(exc: Exception) -> int:
        print(f"handcheck_row: cannot run: {exc}", file=sys.stderr)
        return 1

    errors = (SetupError, ConfigError, RegistryError, ValueError, OSError, sqlite3.Error)
    try:
        if not args.limit_min > 0:
            raise SetupError("--limit-min must be above 0")
        sheet = Sheet(args.row, out_dir)
        print_plan(sheet)
        if not args.go:
            print("Plan only: nothing was sent or written. Add --go to run.")
            return 0
        if sheet.sample is not None and sheet.path.exists() and not sheet.todo():
            print_summary(sheet)
            print("Finished: nothing left to load.")
            return 0
        seconds, start = args.limit_min * 60, monotonic()

        def say(msg: str) -> None:
            print(f"[{monotonic() - start:7.1f}s] {msg}", flush=True)

        budget = Budget(seconds, clock=lambda: monotonic())
        http = GuardedHttp(http_factory, budget, say)
    except errors as exc:
        return cannot(exc)

    old_handler = signal.signal(signal.SIGALRM, http.on_alarm)
    watchdog = _start_watchdog(seconds + grace_s, say)
    try:
        finished = run_live(sheet, KeepsXml(http), http, say, today)
        why = f"time limit of {args.limit_min:g} min reached"
    except KeyboardInterrupt:
        finished, why = False, "Ctrl-C"
    except errors as exc:
        return cannot(exc)
    finally:
        watchdog.set()
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)
        http.close()
    print_summary(sheet)
    if not finished:
        print(f"STOPPED: {why}. Finished rows are saved; run the same command again to continue.")
        return 2
    print("Finished.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
