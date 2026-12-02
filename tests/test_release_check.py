"""Release check: flag, overlap, plan and resume logic (instrument_adoption/release_check.py) and
the runner (scripts/check_ready_rows.py). Fake rows and a fake Europe PMC; offline.

Both modules are imported on first use, so that each test fails on its own when one is missing.
"""

from __future__ import annotations

import csv
import datetime as dt
import importlib
import importlib.util
import os
import sqlite3
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest

from instrument_adoption.europepmc import METHOD_VERSION, CountOutcome, check_query
from instrument_adoption.families import derive_families
from instrument_adoption.queries import build_clauses, for_year
from instrument_adoption.registry import Product
from lstools_common.cache import Cache

from .conftest import FakeEuropePMC, make_http

ROOT = Path(__file__).resolve().parent.parent
RUNNER = ROOT / "scripts" / "check_ready_rows.py"
TODAY = dt.date(2026, 12, 2)


class _Lazy:
    def __init__(self, load):
        self.__dict__["_load"] = load

    def __getattr__(self, name):
        return getattr(self._load(), name)


def _load_runner():
    if "check_ready_rows" not in sys.modules:
        spec = importlib.util.spec_from_file_location("check_ready_rows", RUNNER)
        module = importlib.util.module_from_spec(spec)
        sys.modules["check_ready_rows"] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            del sys.modules["check_ready_rows"]
            raise
    return sys.modules["check_ready_rows"]


rc = _Lazy(lambda: importlib.import_module("instrument_adoption.release_check"))
runner = _Lazy(_load_runner)


# ---- fake rows --------------------------------------------------------------------------

def prod(row=3, name="Zorblax 9000", *variants, launch=2017, ambiguous=False, must=()):
    return Product(name=name, company="Co", variants=variants, launch_year=launch, row_number=row,
                   ambiguous=ambiguous, must_appear_with=must, product_type="Instrument")


def ambiguous_prod(**kw):
    return prod(3, "Aurora", "Cytek Aurora", ambiguous=True, must=("Cytek",), **kw)


def got(n, query="q"):
    return CountOutcome("counted", n, query, fetched_at="2026-12-02T10:00:00Z")


def unavailable(reason="timeout"):
    return CountOutcome("unavailable", None, "q", reason)


def rejected(reason="rejected (local check): query is 1520 characters; the limit is 1500"):
    return CountOutcome("rejected", None, "q", reason)


def line(strict, broad=None, baseline=None, *, p=None, year=2025, partial=False):
    if p is None:
        p = prod() if broad is None else ambiguous_prod()
    return rc.Line(p, year, partial, strict, strict if broad is None else broad,
                   got(1000) if baseline is None else baseline, METHOD_VERSION,
                   "2026-12-02T10:00:00Z")


def flag(which, *args, **kw):
    return rc.row_flags(line(*args, **kw)).values[which]


# ---- thresholds -------------------------------------------------------------------------

def test_thresholds_are_the_agreed_ones_and_are_all_in_the_text():
    assert (rc.VERY_LARGE_SHARE, rc.BROAD_STRICT_FACTOR) == (0.10, 3)
    assert (rc.OVERLAP_SHARE, rc.OVERLAP_MIN_FAMILY) == (0.50, 20)
    text = rc.thresholds_text()
    for part in ("10%", "3 x STRICT", "50%", ">= 20"):
        assert part in text, part


# ---- 1. zero ----------------------------------------------------------------------------

def test_zero_at_or_after_launch_is_flagged():
    assert flag("zero", got(0), year=2025) == "yes"
    assert flag("zero", got(0), p=prod(launch=2025), year=2025) == "yes"
    assert flag("zero", got(1)) == "no"


def test_missing_count_is_never_zero():
    for missing in (unavailable(), rejected()):
        assert flag("zero", missing) == "not checked"


def test_zero_before_launch_is_expected_and_noted():
    f = rc.row_flags(line(got(0), p=prod(launch=2026), year=2025))
    assert f.values["zero"] == "no"
    assert f.values["pre_launch"] == "no"
    assert any("before the launch year" in n for n in f.notes)


def test_zero_in_a_partial_year_is_a_note_not_a_flag():
    f = rc.row_flags(line(got(0), p=prod(launch=2025), year=2026, partial=True))
    assert f.values["zero"] == "no"
    assert any("partial year" in n for n in f.notes)


def test_strict_zero_is_flagged_even_when_broad_has_hits():
    f = rc.row_flags(line(got(0), got(5)))
    assert f.values["zero"] == "yes"
    assert "zero: STRICT" in f.text and "zero: STRICT, BROAD" not in f.text


def test_zero_with_no_launch_year_is_not_checked():
    assert flag("zero", got(0), p=prod(launch=None)) == "not checked"
    assert flag("pre_launch", got(4), p=prod(launch=None)) == "not checked"


# ---- 2. very large ----------------------------------------------------------------------

@pytest.mark.parametrize("n, expected", [(99, "no"), (100, "no"), (101, "yes")])
def test_very_large_is_strictly_above_the_threshold(n, expected):
    assert flag("very_large", got(n)) == expected


def test_very_large_looks_at_broad_too():
    f = rc.row_flags(line(got(90), got(150)))
    assert f.values["very_large"] == "yes"
    assert "very large: BROAD" in f.text


def test_very_large_needs_a_baseline():
    for base in (unavailable(), rejected(), got(0)):
        assert flag("very_large", got(500), baseline=base) == "not checked"
    assert flag("very_large", unavailable()) == "not checked"


# ---- BROAD vs STRICT ----------------------------------------------------------------------

@pytest.mark.parametrize("s, b, expected", [
    (10, 30, "no"), (10, 31, "yes"), (0, 1, "yes"), (0, 0, "no")])
def test_broad_vs_strict(s, b, expected):
    assert flag("broad_vs_strict", got(s), got(b)) == expected


def test_broad_vs_strict_missing_or_same_query():
    assert flag("broad_vs_strict", unavailable(), got(9)) == "not checked"
    assert flag("broad_vs_strict", got(9), unavailable()) == "not checked"
    assert flag("broad_vs_strict", got(9)) == "no"  # STRICT and BROAD are one query


# ---- pre-launch ---------------------------------------------------------------------------

def test_any_hit_before_launch_is_flagged():
    p = ambiguous_prod(launch=2026)
    assert flag("pre_launch", got(1), got(1), p=p) == "yes"
    assert flag("pre_launch", got(0), got(1), p=p) == "yes"
    assert flag("pre_launch", unavailable(), got(1), p=p) == "yes"
    assert flag("pre_launch", unavailable(), got(0), p=p) == "not checked"
    assert flag("pre_launch", got(7), p=prod(launch=2025), year=2025) == "no"


# ---- 3. rejected, 4. unavailable ------------------------------------------------------------

def test_local_and_europe_pmc_rejections_are_told_apart():
    local = rc.row_flags(line(rejected()))
    remote = rc.row_flags(line(rejected("rejected by Europe PMC: bad (errCode 404)")))
    assert local.values["rejected"] == remote.values["rejected"] == "yes"
    assert "rejected (local check): STRICT" in local.text
    assert "rejected (Europe PMC): STRICT" in remote.text
    assert local.values["unavailable"] == "no"


def test_unavailable_is_flagged_and_leaves_rejected_not_checked():
    f = rc.row_flags(line(unavailable()))
    assert f.values["unavailable"] == "yes"
    assert f.values["rejected"] == "not checked"
    assert flag("unavailable", got(1), baseline=unavailable()) == "yes"
    assert flag("unavailable", got(1)) == "no"


def test_missing_inputs_never_give_no():
    f = rc.row_flags(line(unavailable(), unavailable(), unavailable(), p=ambiguous_prod(launch=2026)))
    assert {k for k, v in f.values.items() if v == "no"} == set()


# ---- 5. overlap ---------------------------------------------------------------------------

def family_rows():
    """Link 10->11 is inexact ("Blip Max" holds no STRICT family term); 20->21 is exact."""
    return [prod(10, "Acme Blip"), prod(11, "Acme Blip Max", "Blip Max"),
            prod(20, "Foo", "Acme Foo"), prod(21, "Foo X", "Acme Foo X"), prod(30, "Lone 5")]


def links_of(rows):
    return rc.checked_links(derive_families(rows, product_types=True), rows)


def test_links_are_exact_when_every_member_name_holds_a_strict_family_term():
    assert [(l.family.row_number, l.member.row_number, l.exact) for l in links_of(family_rows())] \
        == [(10, 11, False), (20, 21, True)]


def test_links_to_rows_that_are_not_checked_are_left_out():
    rows = family_rows()
    found = derive_families(rows, product_types=True)
    assert [l.family.row_number for l in rc.checked_links(found, rows[:3])] == [10]


@pytest.mark.parametrize("family, member, expected", [
    (20, 10, "no"),      # exactly 50%
    (20, 11, "yes"),
    (19, 19, "no"),      # family below 20 papers
    (0, 5, "no"),
    (None, 11, "not checked"), (20, None, "not checked"),
])
def test_overlap_flag(family, member, expected):
    assert rc.overlap_flag(family, member) == expected


def overlap_records(rows, counts, f3=None, year=2025):
    """counts: row -> (strict, broad); None = unavailable."""
    def cell(n):
        return unavailable() if n is None else got(n)
    lines = {(p.row_number, year): rc.Line(p, year, False, *(cell(n) for n in counts[p.row_number]),
                                           got(1000), METHOD_VERSION, "t")
             for p in rows if p.row_number in counts}
    planned = {p.row_number: (year,) for p in rows}
    return rc.overlap_records(links_of(rows), planned, lines, f3 or {})


def test_overlap_record_bound_exact_and_f3():
    rows = family_rows()
    counts = {10: (100, 100), 11: (60, 60), 20: (100, 100), 21: (30, 30)}
    bound, exact = overlap_records(rows, counts)
    assert (bound["overlap"], bound["method"], bound["flag_overlap"]) == (60, "F1 bound", "yes")
    assert (exact["overlap"], exact["method"], exact["flag_overlap"]) == (30, "F1 exact", "no")
    f3, _ = overlap_records(rows, counts, {(10, 11, 2025, "STRICT"): got(12)})
    assert (f3["overlap"], f3["method"], f3["overlap_over_family"]) == (12, "F3", 0.12)
    assert f3["member_over_family"] == 0.6 and f3["flag_overlap"] == "yes"  # rule: member / family


def test_failed_f3_falls_back_to_the_bound_and_says_so():
    rec = overlap_records(family_rows(), {10: (100, 100), 11: (60, 60)},
                          {(10, 11, 2025, "STRICT"): unavailable("http 500")})[0]
    assert rec["method"] == "F1 bound" and rec["f3_outcome"] == "unavailable"
    assert rec["f3_reason"] == "http 500" and rec["f3_count"] is None


def test_f3_above_a_count_it_cannot_exceed_is_noted():
    rec = overlap_records(family_rows(), {10: (100, 100), 11: (60, 60)},
                          {(10, 11, 2025, "STRICT"): got(61)})[0]
    assert "larger than" in rec["notes"]


def test_overlap_with_a_missing_count_is_not_checked():
    for counts in ({10: (None, None), 11: (60, 60)}, {10: (100, 100), 11: (None, None)},
                   {10: (100, 100)}):
        assert overlap_records(family_rows(), counts)[0]["flag_overlap"] == "not checked"


def test_strict_is_only_compared_with_strict_and_broad_with_broad():
    rows = [ambiguous_prod(), prod(4, "Aurora CS", "Cytek Aurora CS", ambiguous=True,
                                   must=("Cytek",))]
    s, b = overlap_records(rows, {3: (100, 400), 4: (40, 300)})
    assert (s["set"], s["family_count"], s["member_count"], s["flag_overlap"]) \
        == ("STRICT", 100, 40, "no")
    assert (b["set"], b["family_count"], b["member_count"], b["flag_overlap"]) \
        == ("BROAD", 400, 300, "yes")


def test_a_year_planned_for_only_one_of_the_two_rows_is_not_checked():
    rows = family_rows()[:2]
    recs = rc.overlap_records(links_of(rows), {10: (2025,), 11: (2025, 2026)}, {}, {})
    assert [(r["year"], r["flag_overlap"]) for r in recs] == [(2025, "not checked"),
                                                             (2026, "not checked")]
    assert "not in the plan" in recs[1]["notes"]


def test_row_overlap_flag_is_the_family_rows_own():
    recs = overlap_records(family_rows(), {10: (100, 100), 11: (60, 60), 20: (100, 100)})
    assert rc.row_overlap(recs, 10, 2025) == "yes"
    assert rc.row_overlap(recs, 11, 2025) == "no"           # a member, not a family row
    assert rc.row_overlap(recs, 20, 2025) == "not checked"  # member not counted
    assert rc.row_overlap(recs, 30, 2025) == "no"


def test_short_clause_drops_only_phrases_that_hold_another_phrase():
    assert rc.without_contained(("Foo", "Acme Foo", "Acme™ Foo", "Foobar", "foo")) \
        == ("Foo", "Foobar")
    p = ambiguous_prod()
    assert rc.short_clause(p, "BROAD") == build_clauses(p).broad  # nothing to drop
    assert rc.short_clause(prod(1, "Foo", "Acme Foo"), "STRICT") == 'METHODS:"Foo"'


def test_f3_query_is_the_two_clauses_joined_with_and():
    link = links_of(family_rows())[0]
    q = rc.f3_query(link, "STRICT", 2025)
    assert q == for_year(f"{rc.short_clause(link.family, 'STRICT')} AND "
                         f"{rc.short_clause(link.member, 'STRICT')}", 2025)
    assert check_query(q) is None


# ---- years --------------------------------------------------------------------------------

def test_years_per_row():
    assert rc.years_for(prod(launch=2017), (2024, 2025)) == (2024, 2025)
    assert rc.years_for(prod(launch=2024), (2024, 2025)) == (2024, 2025)
    assert rc.years_for(prod(launch=2025), (2024, 2025)) == (2024, 2025, 2026)
    assert rc.years_for(prod(launch=2026), (2024, 2025)) == (2024, 2025, 2026)
    assert rc.years_for(prod(launch=None), (2024, 2025)) == (2024, 2025)


# ---- 6. resume (pure part) ------------------------------------------------------------------

def real_line(strict=None, broad=None, baseline=None, p=None):
    p = p or prod()
    c = build_clauses(p)
    qs, qb = for_year(c.strict, 2025), for_year(c.broad, 2025)
    s = strict or got(7, qs)
    s.query = qs
    b = broad or (s if qs == qb else got(8, qb))
    b.query = qb
    base = baseline or got(1000)
    base.query = rc.baseline_query("flow cytometry", 2025)
    return rc.Line(p, 2025, False, s, b, base, METHOD_VERSION, "2026-12-02T10:00:00Z")


def as_csv(rec):
    """What csv.DictReader gives back."""
    return {k: "" if v is None else str(v) for k, v in rec.items()}


def test_line_survives_the_csv():
    for ln in (real_line(), real_line(p=ambiguous_prod()), real_line(strict=rejected()),
               real_line(baseline=unavailable())):
        back = rc.line_from_record(as_csv(rc.line_record(ln, "no")), ln.product, 2025, False,
                                   "flow cytometry")
        assert back == ln


def test_changed_query_or_method_version_is_not_reused():
    rec = as_csv(rc.line_record(real_line(), "no"))
    args = (2025, False, "flow cytometry")
    assert rc.line_from_record(rec, prod(3, "Zorblax 9000", "Zorb"), *args) is None
    assert rc.line_from_record({**rec, "method_version": "1.0"}, prod(), *args) is None
    assert rc.line_from_record(rec, prod(), 2025, False, "cytometry") is None


def test_only_lines_without_an_unavailable_count_are_finished():
    assert rc.is_finished(real_line())
    assert rc.is_finished(real_line(strict=rejected()))
    assert not rc.is_finished(real_line(strict=unavailable()))
    assert not rc.is_finished(real_line(baseline=unavailable()))


def test_every_record_carries_the_thresholds_and_provenance():
    rec = rc.line_record(real_line(), "no")
    assert tuple(rec) == rc.ROW_COLUMNS
    assert rec["thresholds"] == rc.thresholds_text() and rec["method_version"] == METHOD_VERSION
    over = overlap_records(family_rows(), {})[0]
    assert tuple(over) == rc.OVERLAP_COLUMNS and over["thresholds"] == rc.thresholds_text()


# ---- the runner -----------------------------------------------------------------------------

HEADER = ["Platform / product name", "Company (owner today)", "Name variant 1", "Name variant 2",
          "Name variant 3", "Name variant 4", "Ambiguous name? (Y/N)",
          "Must appear with (for ambiguous names)", "Launch year",
          "Ready for server 1? - formula", "Checked by", "As-of date", "Product Type"]


def sheet_row(name, v1="", v2="", amb="N", must="", launch="2017", ready="Y", ptype="Instrument"):
    return [name, "Co", v1, v2, "", "", amb, must, launch, ready, "SMP", "2026-12-01", ptype]


DEFAULT_ROWS = (sheet_row("Acme Blip"), sheet_row("Acme Blip Max", "Blip Max"),
                sheet_row("Lone 5", launch="2025"))
# sheet rows 2, 3, 4: 2 + 2 + 3 row-years; baseline 3; F3 for 2->3 in 2 years
DEFAULT_CALLS = 7 + 3 + 2


class Env:
    def __init__(self, tmp_path, monkeypatch):
        self.out = tmp_path / "out"
        self.registry = tmp_path / "Registry_Test.csv"
        self.cache = tmp_path / "cache.sqlite"
        self.write(DEFAULT_ROWS)
        monkeypatch.setenv("INSTRUMENT_REGISTRY_CSV", str(self.registry))
        monkeypatch.setenv("LSTOOLS_CACHE_DB", str(self.cache))
        self.epmc = FakeEuropePMC(lambda q: 1000 if "flow cytometry" in q else 30)
        self.http_made = 0

    def write(self, rows):
        with self.registry.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows([HEADER, *rows])

    def http(self):
        self.http_made += 1
        return make_http(self.epmc, max_retries=0)

    def run(self, *argv):
        return runner.main(list(argv), out_dir=self.out, http_factory=self.http,
                           today=lambda: TODAY)

    def rows(self, kind=""):
        files = [p for p in self.out.glob("*.csv") if p.stem.endswith("_overlap") == bool(kind)]
        assert len(files) == 1, files
        with files[0].open(newline="", encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, monkeypatch)


def test_without_go_nothing_is_sent_or_written(env, capsys):
    assert env.run() == 0
    out = capsys.readouterr().out
    assert env.http_made == 0 and env.epmc.queries == []
    assert not env.out.exists() and not env.cache.exists()
    assert rc.thresholds_text() in out
    assert f"calls needed: {DEFAULT_CALLS}" in out


def test_full_run_writes_both_files_and_asks_each_query_once(env, capsys):
    assert env.run("--go") == 0
    assert len(env.epmc.queries) == len(set(env.epmc.queries)) == DEFAULT_CALLS
    assert sum("flow cytometry" in q for q in env.epmc.queries) == 3  # baseline once per year
    rows = env.rows()
    assert [(r["row"], r["year"]) for r in rows] == [
        ("2", "2024"), ("2", "2025"), ("3", "2024"), ("3", "2025"),
        ("4", "2024"), ("4", "2025"), ("4", "2026")]
    lone = rows[4:]
    assert [r["pre_launch"] for r in lone] == ["yes", "no", "no"]
    assert [r["flag_pre_launch"] for r in lone] == ["yes", "no", "no"]
    assert [r["partial"] for r in lone] == ["no", "no", "yes"]
    assert rows[0]["flag_overlap"] == "yes"   # 30 of 30
    over = env.rows("overlap")
    assert [(r["family_row"], r["member_row"], r["year"], r["method"]) for r in over] == [
        ("2", "3", "2024", "F3"), ("2", "3", "2025", "F3")]
    assert rc.thresholds_text() in capsys.readouterr().out
    assert not list(env.out.glob("*.tmp"))


def test_finished_rows_are_kept_on_a_re_run_even_without_the_cache(env):
    env.run("--go")
    before = env.rows()
    env.cache.unlink()
    env.epmc.queries.clear()
    assert env.run("--go") == 0
    assert env.epmc.queries == [] and env.rows() == before


def test_unavailable_rows_are_retried_and_finished_ones_are_not(env):
    good = env.epmc.count_for
    env.epmc.count_for = lambda q: (httpx.Response(500) if "Lone" in q and "2025" in q
                                    else good(q))
    assert env.run("--go") == 0
    bad = env.rows()[5]
    assert (bad["strict"], bad["strict_outcome"], bad["flag_unavailable"]) \
        == ("", "unavailable", "yes")
    assert bad["flag_zero"] == "not checked"
    env.epmc.count_for = good
    env.epmc.queries.clear()
    assert env.run("--go") == 0
    assert len(env.epmc.queries) == 1 and "Lone" in env.epmc.queries[0]
    assert env.rows()[5]["strict"] == "30"


def test_a_failed_baseline_is_not_asked_again_for_every_row(env):
    good = env.epmc.count_for
    env.epmc.count_for = lambda q: httpx.Response(500) if "flow cytometry" in q else good(q)
    assert env.run("--go") == 0
    assert sum("flow cytometry" in q for q in env.epmc.queries) == 3
    assert {r["flag_very_large"] for r in env.rows()} == {"not checked"}


def test_changed_registry_row_is_redone(env):
    env.run("--go")
    env.write((*DEFAULT_ROWS[:2], sheet_row("Lone 5", "Lone Five", launch="2025")))
    env.epmc.queries.clear()
    env.run("--go")
    assert len(env.epmc.queries) == 3 and all("Lone Five" in q for q in env.epmc.queries)


def test_rejected_row_sends_no_request(env):
    long_name = " ".join(["Verylongword"] * 12)
    env.write((sheet_row(long_name),))
    assert env.run("--go") == 0
    assert all("flow cytometry" in q for q in env.epmc.queries)
    assert {(r["strict_outcome"], r["flag_rejected"], r["strict"]) for r in env.rows()} \
        == {("rejected", "yes", "")}


def test_rows_that_are_not_ready_or_not_instrument_are_left_out(env):
    env.write((*DEFAULT_ROWS, sheet_row("Nope 1", ready="N"), sheet_row("Beads 2", ptype="Module")))
    env.run("--go")
    assert {r["row"] for r in env.rows()} == {"2", "3", "4"}


def test_no_call_starts_after_the_time_limit_and_finished_rows_stay(env, monkeypatch):
    class Clock:
        now = 0.0

        def __call__(self):
            return self.now
    clock = Clock()
    monkeypatch.setattr(runner._load(), "monotonic", clock)
    answer = env.epmc.count_for

    def slow(q):
        clock.now += 10
        return answer(q)
    env.epmc.count_for = slow
    assert env.run("--go", "--limit-min", "1") == 2   # 60 s: six calls of 10 s
    assert len(env.epmc.queries) == 6
    rows = env.rows()
    assert len(rows) == 3 and all(r["strict"] == "30" for r in rows)
    env.epmc.queries.clear()
    env.epmc.count_for = answer
    assert env.run("--go") == 0
    assert len(env.epmc.queries) == DEFAULT_CALLS - 6 and len(env.rows()) == 7


def test_hung_call_becomes_unavailable_and_the_run_goes_on(env, monkeypatch):
    monkeypatch.setattr(runner._load(), "CALL_LIMIT_S", 0.3)
    answer = env.epmc.count_for

    def hang(q):
        if "Blip Max" in q and "2024" in q and "AND METHODS" not in q and ") AND (" not in q:
            time.sleep(20)
        return answer(q)
    env.epmc.count_for = hang
    start = time.monotonic()
    assert env.run("--go") == 0
    assert time.monotonic() - start < 10
    bad = env.rows()[2]
    assert bad["strict_outcome"] == "unavailable" and "call limit of 0.3 s" in bad["strict_reason"]
    assert env.rows()[3]["strict"] == "30"


def test_default_call_limit():
    assert runner.CALL_LIMIT_S == 130


def test_ctrl_c_keeps_finished_rows_and_exits_2(env):
    answer = env.epmc.count_for

    def interrupt(q):
        if len(env.epmc.queries) == 6:
            raise KeyboardInterrupt
        return answer(q)
    env.epmc.count_for = interrupt
    assert env.run("--go") == 2
    assert [(r["row"], r["year"]) for r in env.rows()] == [("2", "2024"), ("2", "2025")]
    assert len(env.rows("overlap")) == 2


def test_locked_cache_is_unavailable_with_that_reason(env, monkeypatch):
    real = Cache.set
    failed = []

    def locked_once(self, key, value, ttl):
        if "Lone" in key and not failed:
            failed.append(key)
            raise sqlite3.OperationalError("database is locked")
        return real(self, key, value, ttl)
    monkeypatch.setattr(Cache, "set", locked_once)
    assert env.run("--go") == 0
    rows = env.rows()
    assert "database is locked" in rows[4]["strict_reason"]
    assert rows[4]["strict_outcome"] == "unavailable" and rows[5]["strict"] == "30"


def test_a_stop_during_a_write_leaves_the_old_file_whole(env, monkeypatch):
    env.run("--go")
    path = next(p for p in env.out.glob("*.csv") if "_overlap" not in p.stem)
    before = path.read_bytes()

    def boom(*a):
        raise KeyboardInterrupt
    monkeypatch.setattr(runner._load().os, "replace", boom)
    with pytest.raises(KeyboardInterrupt):
        runner.write_csv(path, rc.ROW_COLUMNS, [])
    assert path.read_bytes() == before


def test_setup_errors_exit_1(env, monkeypatch, capsys):
    assert env.run("--go", "--limit-min", "0") == 1
    assert env.run("--go", "--years", "2024,2099") == 1
    assert env.run("--go", "--years", "abc") == 1
    with pytest.raises(SystemExit) as e:
        env.run("--nonsense")
    assert e.value.code == 1
    with monkeypatch.context() as m:
        m.setattr(rc._load(), "VERY_LARGE_SHARE", None)
        assert env.run("--go") == 1
        assert "threshold" in capsys.readouterr().err
    monkeypatch.delenv("INSTRUMENT_REGISTRY_CSV", raising=False)
    assert runner.main(["--go"], out_dir=env.out, http_factory=env.http) == 1
    assert env.epmc.queries == []


def test_unreadable_output_file_is_refused_not_overwritten(env):
    env.run("--go")
    path = next(p for p in env.out.glob("*.csv") if "_overlap" not in p.stem)
    path.write_text("something,else\n1,2\n", encoding="utf-8")
    assert env.run("--go") == 1
    assert path.read_text("utf-8") == "something,else\n1,2\n"


def test_watchdog_ends_a_process_that_ignores_the_alarm(env, tmp_path):
    """A child process whose request blocks the alarm signal, as a stuck DNS lookup would."""
    child = tmp_path / "child.py"
    child.write_text(textwrap.dedent(f"""
        import datetime as dt, importlib.util, signal, sys, time
        from pathlib import Path
        import httpx
        from lstools_common.http import HttpClient
        spec = importlib.util.spec_from_file_location("check_ready_rows", {str(RUNNER)!r})
        m = importlib.util.module_from_spec(spec); sys.modules["check_ready_rows"] = m
        spec.loader.exec_module(m)
        n = 0
        def answer(request):
            global n
            n += 1
            if n > 5:
                signal.pthread_sigmask(signal.SIG_BLOCK, {{signal.SIGALRM}})
                time.sleep(60)
            return httpx.Response(200, json={{"hitCount": 30}})
        sys.exit(m.main(["--go", "--limit-min", "0.03"], out_dir=Path({str(env.out)!r}), grace_s=0.5,
                        http_factory=lambda: HttpClient(transport=httpx.MockTransport(answer),
                                                        rate_per_sec=1000),
                        today=lambda: dt.date(2026, 12, 2)))
    """), encoding="utf-8")
    start = time.monotonic()
    done = subprocess.run([sys.executable, str(child)], env=dict(os.environ), timeout=30,
                          capture_output=True, text=True)
    assert done.returncode == 2, done.stderr
    assert time.monotonic() - start < 20
    assert "watchdog" in done.stdout
    assert len(env.rows()) == 2  # 3 baselines, then two finished rows


# ---- README ---------------------------------------------------------------------------------

def test_readme_release_check_and_retry_after():
    text = " ".join((ROOT / "README.md").read_text("utf-8").split())
    assert "## Release check" in text
    assert "scripts/check_ready_rows.py --go --limit-min 60" in text
    assert "can take up to about two minutes with retries)" not in text
    assert "`Retry-After`" in text and "three and a half minutes" in text
