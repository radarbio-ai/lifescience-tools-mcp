"""Hand-check sheet for one Registry row: text columns (instrument_adoption/row_handcheck.py) and
the runner (scripts/handcheck_row.py). Fake rows and a fake Europe PMC; offline.

Modules are imported on first use, so that each test fails on its own when one is missing.
"""

from __future__ import annotations

import csv
import datetime as dt
import importlib
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest

from instrument_adoption.accuracy import hand_checks
from instrument_adoption.handcheck import CSV_COLUMNS
from instrument_adoption.registry import Product

from .conftest import make_http
from .test_release_check import HEADER, sheet_row

ROOT = Path(__file__).resolve().parent.parent
TODAY = dt.date(2026, 12, 2)


class _Lazy:
    def __init__(self, name):
        self.__dict__["_name"] = name

    def _load(self):
        scripts = str(ROOT / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        return importlib.import_module(self._name)

    def __getattr__(self, name):
        return getattr(self._load(), name)


rh = _Lazy("instrument_adoption.row_handcheck")
runner = _Lazy("handcheck_row")

ID7000 = Product("ID7000 Spectral Cell Analyzer", "Sony", variants=("Sony ID7000", "ID7000"))
FLEX = Product("CytoFlex Flow Cytometer", "BC", variants=("CytoFLEX", "Beckman CytoFLEX"))
FLEX_S = Product("CytoFlex S Flow Cytometer", "BC", variants=("CytoFLEX S", "Beckman CytoFLEX S"))
A5 = Product("BD FACSymphony A5", "BD", variants=("FACSymphony A5", "Symphony A5"))
A5_SE = Product("BD FACSymphony A5 SE", "BD", variants=("FACSymphony A5 SE", "Symphony A5 SE"))


def article(*paragraphs, title="Methods"):
    return (f"<article><body><sec><title>{title}</title>"
            + "".join(f"<p>{p}</p>" for p in paragraphs) + "</sec></body></article>")


# ---- columns --------------------------------------------------------------------------------

def test_columns_per_row():
    base = tuple(c for c in CSV_COLUMNS if c != "verdict")
    tail = ("verdict", "notes", "run_status")
    assert rh.columns(ID7000) == (*base, *tail)
    assert rh.columns(A5_SE) == (*base, *tail)
    assert rh.columns(FLEX_S) == (*base, "s_match", *tail)
    assert rh.columns(FLEX) == rh.columns(A5) == (*base, "models_named", "model_checked", *tail)


# ---- s_match --------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("on a CytoFLEX S cytometer", "S"),
    ("on a CytoFLEX™ S (Beckman)", "S"),
    ("on a Cytoflex S.", "S"),
    ("the CytoFLEX's software", "'s straight"),
    ("the CytoFLEX’s software", "’s curly"),
    ("the CytoFLEX®’s software", "’s curly"),
    ("the CytoFLEX's lasers and CytoFLEX’s software", "'s straight; ’s curly"),
    ("a CytoFLEX S; the CytoFLEX’s software", "S + possessive"),
    ("a CytoFLEX-S", "S other"),
    ("on a CytoFLEX. S. aureus was grown", "S other"),
    ("a CytoFLEX-S; the CytoFLEX's software", "'s straight; S other"),
    ("a CytoFLEX LX", "none"),
    ("a CytoFLEX SRT", "none"),
    ("a CytoFLEX system", "none"),
    ("a FACSCanto", "none"),
])
def test_s_match(text, expected):
    assert rh.extra_cells(FLEX_S, article(text)) == {"s_match": expected}


def test_s_match_reads_every_matching_paragraph_not_only_the_sentences_shown():
    many = ["Read on a CytoFLEX S."] * 6 + ["The CytoFLEX’s software."]
    assert rh.extra_cells(FLEX_S, article(*many)) == {"s_match": "S + possessive"}


def test_text_outside_methods_is_used_only_when_methods_do_not_name_it():
    body = ("<article><body><sec><title>Results</title><p>A CytoFLEX S.</p></sec>"
            "<sec><title>Methods</title><p>{}</p></sec></body></article>")
    assert rh.extra_cells(FLEX_S, body.format("The CytoFLEX's lasers.")) == {"s_match": "'s straight"}
    assert rh.extra_cells(FLEX_S, body.format("Nothing.")) == {"s_match": "S"}


@pytest.mark.parametrize("xml", [None, "<not xml"])
def test_no_readable_full_text_leaves_the_cells_empty(xml):
    assert rh.extra_cells(FLEX_S, xml) == {"s_match": ""}
    assert rh.extra_cells(FLEX, xml) == {"models_named": "", "model_checked": ""}
    assert rh.extra_cells(ID7000, xml) == {}


# ---- models_named ---------------------------------------------------------------------------

@pytest.mark.parametrize("product, text, expected", [
    (FLEX, "a CytoFLEX flow cytometer", "none named"),
    (FLEX, "a CytoFLEX S", "S"),
    (FLEX, "a CytoFLEX-LX", "LX"),
    (FLEX, "a CytoFLEX™ nano", "nano"),
    (FLEX, "a CytoFLEX SRT sorter", "SRT"),
    (FLEX, "a CytoFLEX mosaic module", "mosaic"),
    (FLEX, "a CytoFLEX SRT, a CytoFLEX LX and a CytoFLEX S", "S; LX; SRT"),
    (FLEX, "the CytoFLEX's software", "none named"),
    (FLEX, "a CytoFLEX. S. aureus was grown", "none named"),
    (A5, "a BD FACSymphony A5", "A5"),
    (A5, "a BD FACSymphony™ A5 SE", "A5 SE"),
    (A5, "a FACSymphony A5-SE", "A5 SE"),
    (A5, "a Symphony A5 (SE)", "A5 SE"),
    (A5, "a Symphony A5 and a Symphony A5 SE", "A5; A5 SE"),
    (A5, "a Symphony A5 sequence", "A5"),
    (A5, "a Symphony A3", "none named"),
])
def test_models_named(product, text, expected):
    assert rh.extra_cells(product, article(text)) == {"models_named": expected,
                                                      "model_checked": ""}


# ---- sentence search ------------------------------------------------------------------------

def test_only_the_cytoflex_s_sentence_search_is_widened():
    assert rh.sentence_product(FLEX_S).all_names == (*FLEX_S.all_names, "CytoFLEX")
    for p in (FLEX, A5, ID7000):
        assert rh.sentence_product(p) is p


# ---- runner ---------------------------------------------------------------------------------

ROWS = (sheet_row("ID7000 Spectral Cell Analyzer", "Sony ID7000", "ID7000"),   # row 2
        sheet_row("CytoFlex S Flow Cytometer", "CytoFLEX S"),                  # row 3
        sheet_row("CytoFlex Flow Cytometer", "CytoFLEX"),                      # row 4
        sheet_row("Nope 1", ready="N"),                                        # row 5
        sheet_row("Beads 2", ptype="Module"))                                  # row 6


class API:
    """Europe PMC id pages, metadata and full text; `fail(kind, id)` may replace an answer."""

    def __init__(self, n=50):
        self.ids = [str(1000 + i) for i in range(n)]
        self.calls: list[tuple[str, str]] = []
        self.queries: list[str] = []
        self.fail = lambda kind, ext_id: None
        self.text = "Read on an ID7000 and the CytoFLEX’s software."
        self.open_access = "Y"

    def __call__(self, request):
        path, q = request.url.path, request.url.params
        if path.endswith("/fullTextXML"):
            kind, ext_id = "fulltext", path.split("/")[-2].removeprefix("PMC")
        elif q["resultType"] == "lite":
            kind, ext_id = "metadata", q["query"].split()[0].split(":")[1]
        else:
            kind, ext_id = "ids", q["cursorMark"]
            self.queries.append(q["query"])
        self.calls.append((kind, ext_id))
        bad = self.fail(kind, ext_id)
        if bad is not None:
            return bad
        if kind == "fulltext":
            return httpx.Response(200, text=article(self.text))
        if kind == "metadata":
            return httpx.Response(200, json={"hitCount": 1, "resultList": {"result": [{
                "id": ext_id, "source": "MED", "title": f"Paper {ext_id}", "pubYear": "2024",
                "journalTitle": "J", "pmcid": f"PMC{ext_id}", "isOpenAccess": self.open_access}]}})
        page = self.ids if ext_id == "*" else []
        return httpx.Response(200, json={
            "hitCount": len(self.ids), "nextCursorMark": "end",
            "resultList": {"result": [{"id": i, "source": "MED", "pmcid": f"PMC{i}"}
                                      for i in page]}})

    def of(self, kind):
        return [i for k, i in self.calls if k == kind]


class Env:
    def __init__(self, tmp_path, monkeypatch):
        self.out, self.samples = tmp_path / "out", tmp_path / "samples"
        self.registry = tmp_path / "Registry_Test.csv"
        self.write(ROWS)
        monkeypatch.setenv("INSTRUMENT_REGISTRY_CSV", str(self.registry))
        monkeypatch.setenv("INSTRUMENT_SAMPLES_DIR", str(self.samples))
        self.api = API()
        self.http_made = 0

    def write(self, rows):
        with self.registry.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows([HEADER, *rows])

    def http(self):
        self.http_made += 1
        return make_http(self.api, max_retries=0)

    def run(self, *argv):
        return runner.main(list(argv), out_dir=self.out, http_factory=self.http,
                           today=lambda: TODAY)

    def path(self, row=2):
        return self.out / f"handcheck_row{row}_2024-2025.csv"

    def rows(self, row=2):
        with self.path(row).open(newline="", encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))

    def edit(self, change, row=2):
        """What a person does in a spreadsheet: change(rows), then save."""
        rows = self.rows(row)
        fields = list(rows[0])
        rows = change(rows) or rows
        with self.path(row).open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fields)
            w.writeheader()
            w.writerows(rows)

    def sample_files(self):
        return sorted(self.samples.glob("*.json")) if self.samples.exists() else []


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, monkeypatch)


def test_plan_only_sends_and_writes_nothing(env, capsys):
    assert env.run("2") == 0
    out = capsys.readouterr().out
    assert env.http_made == 0 and env.api.calls == []
    assert not env.out.exists() and not env.samples.exists()
    assert "row 2: ID7000 Spectral Cell Analyzer" in out
    assert "years 2024, 2025" in out and "seed 1" in out and "20 papers" in out
    assert "handcheck_row2_2024-2025.csv" in out
    assert "Plan only: nothing was sent or written" in out


def test_plan_gives_cached_set_sizes_without_a_request(env, capsys, tmp_path, monkeypatch):
    from instrument_adoption.queries import build_clauses, for_year
    from instrument_adoption.europepmc import EuropePMC
    from lstools_common.cache import Cache

    path = tmp_path / "cache.sqlite"
    monkeypatch.setenv("LSTOOLS_CACHE_DB", str(path))
    cache = Cache(str(path))
    for year, n in ((2024, 85), (2025, 1139)):
        cache.set(EuropePMC.cache_key(for_year(build_clauses(ID7000).strict, year)),
                  {"count": n, "fetched_at": "x"}, 3600)
    cache.close()
    assert env.run("2") == 0
    out = capsys.readouterr().out
    assert "2024: 85" in out and "2025: 1139" in out
    assert "ID pages: 2 to 3" in out


def test_full_run(env, capsys):
    assert env.run("2", "--go") == 0
    rows = env.rows()
    assert len(rows) == 20 and [r["row"] for r in rows] == [str(i) for i in range(1, 21)]
    assert {r["run_status"] for r in rows} == {"loaded"}
    assert {r["verdict"] + r["notes"] for r in rows} == {""}
    assert rows[0]["sentence"] == "Read on an ID7000 and the CytoFLEX’s software."
    assert tuple(rows[0]) == rh.columns(ID7000)
    assert len(env.api.calls) == 2 + 20 + 20
    assert env.api.queries[0].endswith("(PUB_YEAR:2024 OR PUB_YEAR:2025) AND NOT SRC:PPR")
    [sample] = env.sample_files()
    rec = json.loads(sample.read_text("utf-8"))
    assert (rec["seed"], rec["set"], rec["years_searched"], rec["set_size"]) \
        == (1, "strict", [2024, 2025], 50)
    assert [p["id"] for p in rec["papers"]] == [r["id"] for r in rows]
    out = capsys.readouterr().out
    assert out.count("call ") >= 42 and "row 20 of 20" in out
    assert not list(env.out.glob("*.tmp"))


def test_ids_and_an_all_rows_csv_are_saved_before_any_paper_is_fetched(env):
    def stop(kind, ext_id):
        if kind == "metadata":
            raise KeyboardInterrupt
    env.api.fail = stop
    assert env.run("2", "--go") == 2
    assert len(env.sample_files()) == 1
    assert [r["run_status"] for r in env.rows()] == ["not loaded"] * 20


def test_resume_by_saved_ids_never_redraws(env):
    def stop(kind, ext_id):
        if kind == "fulltext" and len(env.api.of("fulltext")) == 6:
            raise KeyboardInterrupt
    env.api.fail = stop
    assert env.run("2", "--go") == 2
    before = env.rows()
    assert [r["run_status"] for r in before].count("loaded") == 5
    env.api.calls.clear()
    env.api.fail = lambda *a: None
    env.api.ids = [str(5000 + i) for i in range(80)]   # the set has changed since
    assert env.run("2", "--go") == 0
    assert env.api.of("ids") == [] and len(env.api.of("metadata")) == 15
    after = env.rows()
    assert [r["id"] for r in after] == [r["id"] for r in before] and after[:5] == before[:5]
    assert len(env.sample_files()) == 1
    env.api.calls.clear()
    assert env.run("2", "--go") == 0 and env.api.calls == [] and env.rows() == after


def test_a_lost_csv_is_rebuilt_from_the_saved_ids(env):
    env.run("2", "--go")
    ids = [r["id"] for r in env.rows()]
    env.path().unlink()
    env.api.calls.clear()
    assert env.run("2", "--go") == 0
    assert env.api.of("ids") == [] and [r["id"] for r in env.rows()] == ids


def test_rows_a_person_has_touched_are_never_changed(env):
    env.api.fail = lambda kind, i: httpx.Response(503) if kind == "fulltext" else None
    assert env.run("2", "--go") == 0
    assert all(r["run_status"].startswith("retry") for r in env.rows())

    def fill(rows):
        rows[0]["verdict"] = "Y"
        rows[1]["notes"] = "look again"
        rows[2]["sentence"] = "pasted by hand"
    env.edit(fill)
    kept = env.rows()[:3]
    env.api.fail = lambda *a: None
    env.api.calls.clear()
    assert env.run("2", "--go") == 0
    assert env.rows()[:3] == kept
    assert len(env.api.of("metadata")) == 17
    assert {r["run_status"] for r in env.rows()[3:]} == {"loaded"}


def test_a_verdict_saved_while_the_run_is_going_is_kept(env):
    def fill_during_run(kind, ext_id):
        if kind == "fulltext" and len(env.api.of("fulltext")) == 4:
            def fill(rows):
                rows[3]["verdict"] = "N"    # the row being fetched right now
                rows[0]["verdict"] = "Y"    # a finished row
            env.edit(fill)
    env.api.fail = fill_during_run
    assert env.run("2", "--go") == 0
    rows = env.rows()
    assert (rows[0]["verdict"], rows[3]["verdict"]) == ("Y", "N")
    assert rows[0]["run_status"] == "loaded" and rows[3]["run_status"] == "not loaded"
    assert {r["run_status"] for r in rows[4:]} == {"loaded"}


def test_rows_are_found_by_id_when_the_sheet_was_sorted(env):
    env.api.fail = lambda kind, i: httpx.Response(503) if kind == "fulltext" else None
    env.run("2", "--go")
    env.edit(lambda rows: rows[::-1])
    order = [r["id"] for r in env.rows()]
    env.api.fail = lambda *a: None
    assert env.run("2", "--go") == 0
    assert [r["id"] for r in env.rows()] == order
    assert all(r["title"] == f"Paper {r['id']}" for r in env.rows())


def test_failed_calls_are_retried_on_the_next_run_but_not_for_closed_papers(env):
    env.api.fail = lambda kind, i: httpx.Response(500) if kind == "fulltext" else None
    env.api.open_access = "N"
    assert env.run("2", "--go") == 0
    assert {r["run_status"] for r in env.rows()} == {"loaded"}
    assert all("not open access" in r["note"] and r["sentence"] == "" for r in env.rows())
    env.api.calls.clear()
    assert env.run("2", "--go") == 0 and env.api.calls == []


def test_full_text_that_does_not_exist_is_not_retried(env):
    env.api.fail = lambda kind, i: httpx.Response(404) if kind == "fulltext" else None
    env.run("2", "--go")
    assert {r["run_status"] for r in env.rows()} == {"loaded"}


def test_a_worse_second_try_does_not_replace_the_first(env):
    env.api.fail = lambda kind, i: httpx.Response(503) if kind == "fulltext" else None
    env.run("2", "--go")
    before = env.rows()
    env.api.fail = lambda kind, i: httpx.Response(503)
    assert env.run("2", "--go") == 0
    assert env.rows() == before and before[0]["title"]


def test_extra_columns_and_wider_sentence_search_for_the_s_row(env):
    assert env.run("3", "--go") == 0
    r = env.rows(3)[0]
    assert r["s_match"] == "’s curly" and "CytoFLEX’s software" in r["sentence"]
    assert 'METHODS:"CytoFLEX"' not in env.api.queries[0]   # the count query is unchanged
    assert env.run("4", "--go") == 0
    assert env.rows(4)[0]["models_named"] == "none named"
    assert env.rows(4)[0]["model_checked"] == ""


def test_finished_sheet_gives_n_of_m(env, tmp_path):
    env.run("2", "--go")

    def fill(rows):
        for i, r in enumerate(rows):
            r["verdict"] = "N" if i == 0 else "?" if i == 1 else "Y"
    env.edit(fill)
    verdicts = tmp_path / "verdicts"
    verdicts.mkdir()
    (verdicts / f"{env.path().stem}_verdicts_2026-12-03.csv").write_bytes(env.path().read_bytes())
    text = hand_checks(ROWS[0][0], env.samples, verdicts).for_set("strict")[0]["text"]
    assert text.startswith("18 of 19 checked were real uses (1 unclear excluded), seed 1")
    assert "years 2024, 2025" in text


# ---- limits ---------------------------------------------------------------------------------

def test_default_limit_is_20_minutes_and_call_limit_is_shared():
    assert runner.DEFAULT_LIMIT_MIN == 20
    assert runner.CALL_LIMIT_S == importlib.import_module("check_ready_rows").CALL_LIMIT_S == 130


def test_no_call_starts_after_the_time_limit_and_a_half_loaded_row_is_not_written(env, monkeypatch):
    class Clock:
        now = 0.0

        def __call__(self):
            return self.now
    clock = Clock()
    monkeypatch.setattr(runner._load(), "monotonic", clock)

    def slow(kind, ext_id):
        clock.now += 10
    env.api.fail = slow
    assert env.run("2", "--go", "--limit-min", "1.1") == 2   # 66 s: seven calls of 10 s
    assert len(env.api.calls) == 7                           # 2 id pages, 2 papers, 1 metadata
    assert [r["run_status"] for r in env.rows()] == ["loaded"] * 2 + ["not loaded"] * 18
    env.api.fail = lambda *a: None
    assert env.run("2", "--go") == 0
    assert {r["run_status"] for r in env.rows()} == {"loaded"}


def test_a_stop_while_listing_ids_saves_nothing(env, monkeypatch):
    class Clock:
        now = 0.0

        def __call__(self):
            return self.now
    clock = Clock()
    monkeypatch.setattr(runner._load(), "monotonic", clock)

    def slow(kind, ext_id):
        clock.now += 100
    env.api.fail = slow
    assert env.run("2", "--go", "--limit-min", "1") == 2
    assert env.sample_files() == [] and not env.path().exists()


def test_failed_id_list_exits_1_and_saves_nothing(env):
    env.api.fail = lambda kind, i: httpx.Response(500)
    assert env.run("2", "--go") == 1
    assert env.sample_files() == [] and not env.path().exists()


def test_hung_call_is_ended_and_the_run_goes_on(env, monkeypatch):
    monkeypatch.setattr(runner._load(), "CALL_LIMIT_S", 0.3)

    def hang(kind, ext_id):
        if kind == "fulltext" and len(env.api.of("fulltext")) == 1:
            time.sleep(20)
    env.api.fail = hang
    start = time.monotonic()
    assert env.run("2", "--go") == 0
    assert time.monotonic() - start < 10
    rows = env.rows()
    assert rows[0]["run_status"].startswith("retry") and "call limit of 0.3 s" in rows[0]["note"]
    assert {r["run_status"] for r in rows[1:]} == {"loaded"}


def test_watchdog_ends_a_process_that_ignores_the_alarm(env, tmp_path):
    child = tmp_path / "child.py"
    child.write_text(textwrap.dedent(f"""
        import datetime as dt, signal, sys, time
        from pathlib import Path
        sys.path[:0] = [{str(ROOT / "scripts")!r}, {str(ROOT)!r}]
        import httpx
        import handcheck_row as m
        from lstools_common.http import HttpClient
        from tests.test_row_handcheck import API
        api = API()
        def block(kind, ext_id):
            if len(api.calls) > 6:
                signal.pthread_sigmask(signal.SIG_BLOCK, {{signal.SIGALRM}})
                time.sleep(60)
        api.fail = block
        sys.exit(m.main(["2", "--go", "--limit-min", "0.03"], out_dir=Path({str(env.out)!r}),
                        grace_s=0.5, today=lambda: dt.date(2026, 12, 2),
                        http_factory=lambda: HttpClient(transport=httpx.MockTransport(api),
                                                        rate_per_sec=1000)))
    """), encoding="utf-8")
    start = time.monotonic()
    done = subprocess.run([sys.executable, str(child)], env=dict(os.environ), timeout=30,
                          capture_output=True, text=True)
    assert done.returncode == 2, done.stderr
    assert time.monotonic() - start < 20
    assert "watchdog" in done.stdout
    assert [r["run_status"] for r in env.rows()].count("loaded") == 2


# ---- refusals -------------------------------------------------------------------------------

@pytest.mark.parametrize("argv, message", [
    (["5"], "not Ready"), (["6"], "Product Type"), (["99"], "no product in row 99"),
    (["2", "--limit-min", "0"], "--limit-min"),
])
def test_bad_requests_exit_1(env, capsys, argv, message):
    assert env.run(*argv, "--go") == 1
    assert message in capsys.readouterr().err and env.api.calls == []


def test_missing_settings_exit_1(env, monkeypatch, capsys):
    monkeypatch.delenv("INSTRUMENT_SAMPLES_DIR")
    assert env.run("2", "--go") == 1
    assert "INSTRUMENT_SAMPLES_DIR" in capsys.readouterr().err and env.api.calls == []


def refused_unchanged(env, capsys, message):
    before = env.path().read_bytes()
    env.api.calls.clear()
    assert env.run("2", "--go") == 1
    assert message in capsys.readouterr().err
    assert env.path().read_bytes() == before and env.api.calls == []


def test_csv_without_its_saved_ids_is_refused_not_redrawn(env, capsys):
    env.run("2", "--go")
    env.sample_files()[0].unlink()
    refused_unchanged(env, capsys, "saved sample")
    assert env.sample_files() == []


def test_renamed_registry_row_is_refused_not_redrawn(env, capsys):
    env.run("2", "--go")
    env.write((sheet_row("ID7000", "Sony ID7000"), *ROWS[1:]))
    refused_unchanged(env, capsys, "saved sample")


def test_unreadable_saved_sample_is_refused_not_redrawn(env, capsys):
    env.run("2", "--go")
    env.sample_files()[0].write_text("{", encoding="utf-8")
    refused_unchanged(env, capsys, "could not be read")


def test_two_saved_samples_are_refused(env, capsys):
    env.run("2", "--go")
    [one] = env.sample_files()
    one.with_name(one.stem + "_2.json").write_bytes(one.read_bytes())
    refused_unchanged(env, capsys, "2 saved samples")


def test_csv_with_other_ids_or_columns_is_refused(env, capsys):
    env.run("2", "--go")
    env.edit(lambda rows: rows[1:])
    refused_unchanged(env, capsys, "IDs")
    env.path().write_text("something,else\n1,2\n", encoding="utf-8")
    refused_unchanged(env, capsys, "columns")


def test_changed_names_are_reported_and_the_saved_ids_are_kept(env, capsys):
    env.run("2", "--go")
    env.write((sheet_row(ROWS[0][0], "Sony ID7000"), *ROWS[1:]))
    capsys.readouterr()
    assert env.run("2") == 0
    assert "query has changed since" in capsys.readouterr().out


# ---- README ---------------------------------------------------------------------------------

def test_readme_describes_the_runner():
    text = " ".join((ROOT / "README.md").read_text("utf-8").split())
    assert "## Hand-check sheets" in text and "scripts/handcheck_row.py 16 --go" in text
    for word in ("s_match", "models_named", "model_checked", "_verdicts_YYYY-MM-DD.csv"):
        assert word in text, word
