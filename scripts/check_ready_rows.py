"""Release check: count every Ready Registry row and flag rows a person should look at.

    uv run --env-file .env python scripts/check_ready_rows.py                        # plan only
    uv run --env-file .env python scripts/check_ready_rows.py --go --limit-min 60    # live

Without --go nothing is sent and nothing is written. Do not pipe the output: progress is
printed per call. Rules, thresholds and columns: instrument_adoption/release_check.py.

Output, rewritten whole after each finished row (temp file, then swap), so a stop at any moment
leaves complete files: local/release_check/check_<registry>_<years>.csv and ..._overlap.csv.
Run the same command again to continue: finished rows are kept, unavailable counts are asked
again, and rows whose query changed are redone.

The time limit has three layers, all inside this one process:
  1. no new call starts after --limit-min;
  2. an alarm ends each count after CALL_LIMIT_S, or when the time limit is reached;
  3. a watchdog thread ends the process if the alarm cannot get through (a signal handler does
     not run while Python is stuck in, say, a DNS lookup).

Exit codes: 0 finished; 2 stopped early (time limit or Ctrl-C), finished rows are saved;
1 could not run.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import signal
import sqlite3
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

from adoption_mcp.budget import Budget
from instrument_adoption import release_check as rc
from instrument_adoption import settings
from instrument_adoption.counts import check_years, count_adoption, is_partial
from instrument_adoption.europepmc import METHOD_VERSION, CountOutcome, EuropePMC
from instrument_adoption.families import derive_families
from instrument_adoption.registry import RegistryError, load_registry
from lstools_common.cache import Cache
from lstools_common.config import ENV_CACHE_DB, ConfigError, env
from lstools_common.http import HttpClient

OUT = Path(__file__).resolve().parent.parent / "local" / "release_check"
CALL_LIMIT_S = 130.0     # one count, retries included (4 tries of 30 s + 7 s of waits = 127 s)
WATCHDOG_GRACE_S = 15.0
TYPICAL_CALL_S = 16      # mean gap between answers in the 23 Nov 2026 runs; for the estimate only
monotonic = time.monotonic


class SetupError(Exception):
    pass


class CallTimeout(BaseException):
    """Raised by the alarm; not an Exception, so no library handler can swallow it."""


def _locked(exc: sqlite3.OperationalError) -> bool:
    return "locked" in str(exc) or "busy" in str(exc)


class GuardedEPMC(EuropePMC):
    """EuropePMC with a limit per count, progress lines, and held answers (the baselines)."""

    def __init__(self, http_factory: Callable[[], HttpClient], budget: Budget,
                 labels: dict[str, str], total: int, say: Callable[[str], None]) -> None:
        super().__init__(http_factory(), Cache.from_env())
        self._http_factory = http_factory
        self._budget, self._labels, self._total, self._say = budget, labels, total, say
        self._armed = False
        self.held: dict[str, CountOutcome] = {}
        self.cut_short = False   # a call was ended by the time limit, not by its own limit

    def on_alarm(self, signum, frame) -> None:
        if self._armed:
            raise CallTimeout

    def _before_call(self, query: str) -> str | None:
        stop = self._budget.before_call(query)
        if stop is None:
            self._say(f"call {self._budget.calls_made} of {self._total}: {self._labels[query]} ...")
        return stop

    def count(self, query: str, *, ttl_seconds: float, before_call=None) -> CountOutcome:
        if query in self.held:
            return self.held[query]
        start = monotonic()
        left = self._budget.deadline - start
        limit = min(CALL_LIMIT_S, left)
        try:
            try:
                self._armed = True
                signal.setitimer(signal.ITIMER_REAL, max(limit, 0.05))
                out = super().count(query, ttl_seconds=ttl_seconds, before_call=self._before_call)
            finally:
                self._armed = False
                signal.setitimer(signal.ITIMER_REAL, 0)
        except CallTimeout:
            self._reset()
            if left < CALL_LIMIT_S:
                self.cut_short = True
                reason = f"call ended: time limit of {self._budget.seconds:g} s reached"
            else:
                reason = f"call ended: call limit of {CALL_LIMIT_S:g} s reached"
            out = CountOutcome("unavailable", None, query, reason)
        except sqlite3.OperationalError as exc:
            if not _locked(exc):
                raise
            self._reset()
            out = CountOutcome("unavailable", None, query,
                               f"cache: {exc} (is another program using the cache file?)")
        shown = f"{out.count}" if out.status == "counted" else f"{out.status}: {out.reason}"
        how = "from cache" if out.from_cache else f"{monotonic() - start:.1f} s"
        self._say(f"  {self._labels[query]} = {shown} ({how})")
        return out

    def _reset(self) -> None:
        """New connections after an interrupted call; the request spacing carries on."""
        limiter = self.http.limiter
        self.http.close()
        self.http = self._http_factory()
        self.http.limiter = limiter
        if self.cache is not None:
            self.cache.close()   # also drops a half-made write
        try:
            self.cache = Cache.from_env()
        except sqlite3.OperationalError as exc:
            if not _locked(exc):
                raise
            self.cache = None
            self._say(f"  cache not used for the rest of this run: {exc}")

    def close(self) -> None:
        self.http.close()
        if self.cache is not None:
            self.cache.close()


# ---- files ----------------------------------------------------------------------------------

def write_csv(path: Path, columns: Sequence[str], records: Iterable[dict]) -> None:
    """Whole file or nothing: written beside the target, then swapped in."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, columns)
        writer.writeheader()
        writer.writerows(records)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def read_csv(path: Path, columns: Sequence[str]) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != tuple(columns):
            raise SetupError(f"{path.name} does not have this script's columns; move it away "
                             "to start a new one (it was not changed)")
        return list(reader)


# ---- the run ----------------------------------------------------------------------------------

class Check:
    """What is planned, what is already saved, and the two output files."""

    def __init__(self, base_years: tuple[int, ...], today: dt.date, out_dir: Path) -> None:
        self.load = load_registry(include_not_ready=True)
        self.term = settings.resolve_baseline_term()
        cutoff = settings.resolve_partial_cutoff()
        self.rows = rc.rows_to_check(self.load)
        self.planned = {p.row_number: rc.years_for(p, base_years) for p in self.rows}
        self.partial = {y: is_partial(y, today, cutoff)
                        for y in sorted({y for ys in self.planned.values() for y in ys})}
        for y in (*base_years, *self.partial):
            check_years(y, y, today.year)
        self.links = rc.checked_links(
            derive_families(self.load.products, product_types=self.load.has_product_type), self.rows)
        self.f3_targets = rc.f3_targets(self.links, self.planned)
        self.work = [(p, y) for p in self.rows for y in self.planned[p.row_number]]

        stem = f"check_{Path(self.load.info.file).stem}_{'_'.join(map(str, base_years))}"
        self.path = out_dir / f"{stem}.csv"
        self.overlap_path = out_dir / f"{stem}_overlap.csv"
        self.lines: dict[tuple[int, int], rc.Line] = {}
        saved = {(r["row"], r["year"]): r for r in read_csv(self.path, rc.ROW_COLUMNS)}
        for p, y in self.work:
            rec = saved.get((str(p.row_number), str(y)))
            line = rec and rc.line_from_record(rec, p, y, self.partial[y], self.term)
            if line:
                self.lines[(p.row_number, y)] = line
        self.f3 = rc.f3_from_records(read_csv(self.overlap_path, rc.OVERLAP_COLUMNS),
                                     self.f3_targets)

    def todo(self) -> list[tuple]:
        return [(p, y) for p, y in self.work
                if (ln := self.lines.get((p.row_number, y))) is None or not rc.is_finished(ln)]

    def f3_todo(self) -> dict:
        return {k: q for k, q in self.f3_targets.items()
                if k not in self.f3 or self.f3[k].status == "unavailable"}

    def records(self) -> tuple[list[dict], list[dict]]:
        overlap = rc.overlap_records(self.links, self.planned, self.lines, self.f3)
        rows = [rc.line_record(ln, rc.row_overlap(overlap, p.row_number, y)) for p, y in self.work
                if (ln := self.lines.get((p.row_number, y))) is not None]
        return rows, overlap

    def save(self) -> None:
        rows, overlap = self.records()
        write_csv(self.path, rc.ROW_COLUMNS, rows)
        write_csv(self.overlap_path, rc.OVERLAP_COLUMNS, overlap)

    def ttl(self, year: int) -> int:
        return settings.TTL_PARTIAL_YEAR if self.partial[year] else settings.TTL_COMPLETE_YEAR


def print_plan(check: Check, plan: list[rc.Planned]) -> int:
    """Prints the plan and returns the number of calls needed. Nothing is sent: the same count()
    as a real run, with no HTTP client and every call refused."""
    raw = env(ENV_CACHE_DB)
    exists = raw is not None and Path(raw).expanduser().is_file()
    cache = Cache(raw if exists else None)
    try:
        offline = EuropePMC(None, cache)
        status = {}
        for q in plan:
            o = offline.count(q.query, ttl_seconds=1, before_call=lambda _q: "plan only")
            status[q] = "cached" if o.from_cache else o.status
    finally:
        cache.close()

    print(f"Rows checked: {len(check.rows)}; row-years: {len(check.work)}, of which finished in "
          f"the output file: {len(check.work) - len(check.todo())}")
    print("Years: " + "; ".join(
        f"{y}{' (partial)' if part else ''}: {sum(y in ys for ys in check.planned.values())} rows"
        for y, part in check.partial.items()))
    exact = sum(l.exact for l in check.links)
    print(f"Family links: {len(check.links)} ({exact} exact with F1, {len(check.links) - exact} "
          f"also asked with F3); F3 queries finished in the output file: "
          f"{len(check.f3_targets) - len(check.f3_todo())} of {len(check.f3_targets)}")
    print(f"{'queries':<12}{'all':>6}{'cached':>8}{'rejected':>10}{'needed':>8}")
    totals: Counter = Counter()
    for kind in dict.fromkeys(q.kind for q in plan):
        c = Counter(s for q, s in status.items() if q.kind == kind)
        totals += c
        print(f"{kind:<12}{c.total():>6}{c['cached']:>8}{c['rejected']:>10}{c['unavailable']:>8}")
    needed = totals["unavailable"]
    for q, s in status.items():
        if s == "rejected":
            print(f"  rejected (local check): {q.label}, {len(q.query)} characters")
    longest = max(plan, key=lambda q: len(q.query), default=None)
    if longest:
        print(f"Longest query: {len(longest.query)} characters ({longest.label})")
    print(f"cached: {totals['cached']}; rejected: {totals['rejected']}; calls needed: {needed}")
    print(f"About {needed * TYPICAL_CALL_S / 60:.0f} min at {TYPICAL_CALL_S} s per call "
          "(past runs; it varies)")
    return needed


def _start_watchdog(seconds: float, say: Callable[[str], None]) -> threading.Event:
    done = threading.Event()

    def watch() -> None:
        if done.wait(seconds):
            return
        # Printing from its own thread: a paused terminal must not keep the process alive.
        t = threading.Thread(target=say, daemon=True, args=(
            "STOPPED by the watchdog: a call did not react to the time limit. Finished rows are "
            "saved; run the same command again to continue.",))
        t.start()
        t.join(1.0)
        os._exit(2)

    threading.Thread(target=watch, daemon=True, name="watchdog").start()
    return done


def run_live(check: Check, epmc: GuardedEPMC, budget: Budget, today: Callable[[], dt.date]) -> bool:
    """True when everything planned was asked; False when the time limit stopped it."""
    todo, f3_todo = check.todo(), check.f3_todo()
    for year in sorted({y for _, y in todo}):
        if budget.expired():
            return False
        q = rc.baseline_query(check.term, year)
        epmc.held[q] = epmc.count(q, ttl_seconds=check.ttl(year))
    for p, year in todo:
        if budget.expired():
            return False
        yc = count_adoption(p, epmc, baseline_term=check.term, today=today, start_year=year,
                            end_year=year).years[0]
        cells = {k: CountOutcome(**yc.outcomes[k]) if k in yc.outcomes else None
                 for k in ("strict", "broad", "baseline")}
        check.lines[(p.row_number, year)] = rc.Line(
            p, year, yc.partial, **cells, method_version=METHOD_VERSION, finished_at=epmc.now())
        check.save()
    for key, query in f3_todo.items():
        if budget.expired():
            return False
        check.f3[key] = epmc.count(query, ttl_seconds=check.ttl(key[2]))
        check.save()
    check.save()   # thresholds and flags are current even when nothing had to be asked
    return not (budget.calls_skipped or epmc.cut_short)


def print_summary(check: Check) -> None:
    rows, overlap = check.records()
    print(f"\nRow-years in the file: {len(rows)} of {len(check.work)}")
    for flag in (*rc.FLAGS, "overlap"):
        c = Counter(r[f"flag_{flag}"] for r in rows)
        print(f"  {flag:<16} yes {c[rc.YES]:>4}   no {c[rc.NO]:>4}   "
              f"not checked {c[rc.NOT_CHECKED]:>4}")
    for r in rows:
        if r["flags"]:
            print(f"  row {r['row']} {r['name']} {r['year']}: {r['flags']}")
    for r in overlap:
        if r["flag_overlap"] == rc.YES:
            print(f"  overlap: {r['member_name']} in {r['family_name']}, {r['year']} {r['set']}: "
                  f"member {r['member_count']}, family {r['family_count']}, "
                  f"overlap {r['overlap']} ({r['method']})")
    left = len(check.todo()) + len(check.f3_todo())
    if left:
        print(f"{left} row-year(s) or overlap(s) are missing or unavailable; run the same command "
              "again to retry them.")
    print(f"Files: {check.path}\n       {check.overlap_path}")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):   # argparse would exit 2, which means "stopped early" here
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def _years(text: str) -> tuple[int, ...]:
    try:
        return tuple(sorted({int(y) for y in text.split(",")}))
    except ValueError:
        raise SetupError(f"--years must be years joined by commas, got {text!r}") from None


def main(argv: Sequence[str] | None = None, *, out_dir: Path = OUT,
         http_factory: Callable[[], HttpClient] = HttpClient,
         today: Callable[[], dt.date] = dt.date.today,
         grace_s: float = WATCHDOG_GRACE_S) -> int:
    ap = _Parser(description="Count every Ready Registry row and flag rows to look at.")
    ap.add_argument("--go", action="store_true", help="ask Europe PMC (default: plan only)")
    ap.add_argument("--limit-min", type=float, default=60.0, help="time limit in minutes")
    ap.add_argument("--years", default=",".join(map(str, rc.BASE_YEARS)),
                    help=f"years for every row; rows launched {rc.RECENT_LAUNCH_FROM} or later also "
                         f"get {rc.RECENT_EXTRA_YEAR}")
    args = ap.parse_args(argv)

    try:
        if rc.thresholds_unset():
            raise SetupError(f"thresholds not set: {', '.join(rc.thresholds_unset())}")
        if not args.limit_min > 0:
            raise SetupError("--limit-min must be above 0")
        check = Check(_years(args.years), today(), out_dir)
        print(f"Registry: {check.load.info.label}")
        for w in check.load.warnings:
            print(f"  Registry warning: {w}")
        print(f"Method {METHOD_VERSION}. Thresholds: {rc.thresholds_text()}")
        plan = rc.planned_queries(check.todo(), check.f3_todo(), check.term)
        needed = print_plan(check, plan)
        if not args.go:
            print("Plan only: nothing was sent or written. Add --go to run.")
            return 0
        if env(ENV_CACHE_DB) is None:
            print(f"{ENV_CACHE_DB} is not set: answers are kept only in the output files.")
        seconds = args.limit_min * 60
        start = monotonic()

        def say(msg: str) -> None:
            print(f"[{monotonic() - start:7.1f}s] {msg}", flush=True)

        budget = Budget(seconds, clock=lambda: monotonic())
        epmc = GuardedEPMC(http_factory, budget, {q.query: q.label for q in plan}, needed, say)
    except (SetupError, ConfigError, RegistryError, ValueError, OSError,
            sqlite3.Error) as exc:
        print(f"check_ready_rows: cannot run: {exc}", file=sys.stderr)
        return 1

    old_handler = signal.signal(signal.SIGALRM, epmc.on_alarm)
    watchdog = _start_watchdog(seconds + grace_s, say)
    try:
        finished = run_live(check, epmc, budget, today)
        why = f"time limit of {args.limit_min:g} min reached"
    except KeyboardInterrupt:
        finished, why = False, "Ctrl-C"
    finally:
        watchdog.set()
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)
        epmc.close()
    print_summary(check)
    if not finished:
        print(f"STOPPED: {why}. Finished rows are saved; run the same command again to continue.")
        return 2
    print("Finished.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
