"""The MCP wrapper (adoption_mcp), through the SDK's in-memory client. Offline:
Europe PMC is a fake httpx transport and sockets are blocked (conftest)."""

from __future__ import annotations

import csv
import datetime as dt
import json
import re

import httpx
import pytest
from mcp import Client

from adoption_mcp import deps as deps_mod
from adoption_mcp.budget import Budget
from adoption_mcp.deps import Deps
from adoption_mcp.server import build_server, main
from instrument_adoption import accuracy
from instrument_adoption.counts import count_adoption
from instrument_adoption.europepmc import EuropePMC
from instrument_adoption.registry import RegistryError
from lstools_common.cache import Cache
from lstools_common.config import ConfigError

from .conftest import FakeClock, make_http
from .test_coverage_lookup_saved import coverage_counts
from .test_registry import write_csv

TODAY = dt.date(2026, 11, 24)
CANARY = "CANARY-HAND-PASTED-SENTENCE"
XML = ("<article><body><sec sec-type='methods'><title>Methods</title>"
       "<p>Cells were acquired on a Cytek Aurora spectral analyzer.</p></sec></body></article>")

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ---- fixtures ---------------------------------------------------------------------------

def registry_rows():
    ready = {"Ready for server 1? - formula": "Y"}
    return [
        {"Platform / product name": "Aurora", "Company (owner today)": "Cytek Biosciences",
         "Name variant 1": "Cytek Aurora", "Ambiguous name? (Y/N)": "Y",
         "Must appear with (for ambiguous names)": '"Cytek"', "Launch year": "2017",
         "Checked by": "SP", "As-of date": "2026-11-23", **ready},
        {"Platform / product name": "Aurora CS", "Company (owner today)": "Cytek Biosciences",
         "Name variant 1": "Cytek Aurora CS", "Ambiguous name? (Y/N)": "Y",
         "Must appear with (for ambiguous names)": '"Cytek"', "Launch year": "2021", **ready},
        {"Platform / product name": "CytoFLEX", "Company (owner today)": "Beckman Coulter",
         "Launch year": "2015", **ready},
        {"Platform / product name": "ID7000", "Company (owner today)": "Sony",
         "Launch year": "2019", "Ready for server 1? - formula": "N"},
        {"Platform / product name": "Twin A", "Company (owner today)": "X",
         "Name variant 1": "Twin", **ready},
        {"Platform / product name": "Twin B", "Company (owner today)": "X",
         "Name variant 1": "Twin", **ready},
        {"Platform / product name": "Long One", "Company (owner today)": "X",
         "Name variant 1": "Long " + "word " * 80, "Launch year": "2015", **ready},
    ]


def save_sample_json(folder, stem, product, which, seed, ids, method="1.1", size=100,
                     years=None):
    rec = {"format_version": 1, "product": product, "set": which, "seed": seed,
           "date": "2026-11-23", "set_size": size,
           "papers": [{"source": "MED", "id": i, "pmcid": f"PMC{i}"} for i in ids],
           "query": "Q", "years_searched": years, "n_requested": len(ids), "notes": [],
           "method_version": method}
    (folder / f"{stem}.json").write_text(json.dumps(rec), encoding="utf-8")


def write_verdicts(path, verdicts):
    """A full hand-check CSV; the sentence column holds a canary that must never leak."""
    cols = ["row", "set", "source", "id", "pmcid", "year", "title", "journal",
            "europepmc_url", "doi_url", "open_access", "sentence", "note", "metadata_call",
            "fulltext_call", "flag", "verdict", "run_status"]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for n, (paper_id, verdict) in enumerate(verdicts, start=1):
            w.writerow({"row": n, "id": paper_id, "verdict": verdict,
                        "sentence": f"{CANARY} {paper_id}", "title": f"{CANARY} title"})


class Fake:
    """Europe PMC: counts by query, metadata (lite) and full text."""

    def __init__(self, counts=None, fulltext=None, clock=None, step=0.0):
        self.counts = counts or (lambda q: coverage_counts(q) if "METHODS" not in q else 7)
        self.fulltext = fulltext or (lambda pmcid: XML)
        self.clock, self.step = clock, step
        self.queries: list[str] = []
        self.requests = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        if self.clock is not None and self.step:
            self.clock.now += self.step
        if request.url.path.endswith("/fullTextXML"):
            r = self.fulltext(request.url.path.split("/")[-2])
            return r if isinstance(r, httpx.Response) else httpx.Response(200, text=r)
        q = request.url.params["query"]
        self.queries.append(q)
        if request.url.params.get("resultType") == "lite":
            ext = re.search(r"EXT_ID:(\S+)", q).group(1)
            return httpx.Response(200, json={"hitCount": 1, "resultList": {"result": [{
                "id": ext, "source": "MED", "title": f"Paper <i>{ext}</i>", "pubYear": "2024",
                "pmcid": f"PMC{ext}", "isOpenAccess": "Y", "doi": f"10.1/{ext}",
                "journalTitle": "J"}]}})
        r = self.counts(q)
        return r if isinstance(r, httpx.Response) else httpx.Response(200, json={"hitCount": r})


@pytest.fixture
def env_dirs(tmp_path):
    reg = write_csv(tmp_path / "registry.csv", registry_rows())
    samples = tmp_path / "samples"
    samples.mkdir()
    verdicts = tmp_path / "verdicts"
    verdicts.mkdir()
    save_sample_json(samples, "Aurora_strict_seed1_2026-11-23", "Aurora", "strict", 1,
                     ["s1", "s2", "s3", "s4"], method="1.0", size=3616)
    save_sample_json(samples, "Aurora_broad_only_seed2_2026-11-23", "Aurora", "broad_only", 2,
                     ["b1", "b2", "s4"], size=1409)  # s4 is in both samples
    write_verdicts(verdicts / "handcheck_aurora_verdicts_2026-11-23.csv",
                   [("s1", "Y"), ("s2", "y"), ("s3", "CS"), ("s4", "?")])
    write_verdicts(verdicts / "handcheck_aurora_seed2_verdicts_2026-11-24.csv",
                   [("b1", "y"), ("b2", "n"), ("s4", "Y")])
    return reg, samples, verdicts


def make_deps(env_dirs, fake=None, clock=None, cache=None, **kw):
    reg, samples, verdicts = env_dirs
    clock = clock or FakeClock()
    fake = fake or Fake()
    epmc = EuropePMC(make_http(fake, clock, max_retries=0), cache or Cache(None))
    return Deps(epmc=epmc, registry_path=reg, samples_dir=kw.get("samples", samples),
                verdicts_dir=kw.get("verdicts", verdicts), today=lambda: TODAY,
                monotonic=clock)


async def call(deps, tool, args, **kw):
    async with Client(build_server(deps)) as c:
        return await c.call_tool(tool, args, **kw)


def text(result) -> str:
    return " ".join(getattr(b, "text", "") for b in result.content)


# ---- tools/list ---------------------------------------------------------------------------

async def test_tools_listed_with_title_and_read_only(env_dirs):
    async with Client(build_server(make_deps(env_dirs))) as c:
        listed = (await c.list_tools()).tools
    by_name = {t.name: t for t in listed}
    assert set(by_name) == {"lookup_registry_product", "count_platform_adoption",
                            "get_adoption_evidence", "compare_platforms", "get_price_evidence",
                            "get_company_reported_results"}
    for t in listed:
        assert len(t.name) <= 64
        assert t.title and t.description
        wire = t.annotations.model_dump(by_alias=True, exclude_none=True)
        assert wire["readOnlyHint"] is True
    assert by_name["lookup_registry_product"].annotations.open_world_hint is False
    assert by_name["count_platform_adoption"].annotations.open_world_hint is True


# ---- lookup -------------------------------------------------------------------------------

@pytest.mark.parametrize("name,status,message", [
    ("aurora", "ready", "in Registry, checked"),
    ("Cytek® Aurora", "ready", "in Registry, checked"),
    ("Aurora C", "not_in_registry", "not in Registry"),
    ("ID7000", "not_yet_checked", "in Registry, not yet checked"),
    ("Twin", "several_rows", "in Registry more than once; not choosing one"),
])
async def test_lookup_statuses(env_dirs, name, status, message):
    r = await call(make_deps(env_dirs), "lookup_registry_product", {"name": name})
    assert not r.is_error
    out = r.structured_content
    assert (out["status"], out["message"]) == (status, message)
    assert out["registry"]["file"] == "registry.csv"
    if status == "ready":
        assert out["product"]["label"] == "Aurora family (incl. CS, Evo)"
        assert any("never add" in n for n in out["product"]["notes"])
        assert sorted(out["saved_sample_ids"]) == ["Aurora_broad_only_seed2_2026-11-23",
                                                   "Aurora_strict_seed1_2026-11-23"]
    else:
        assert out["product"] is None
    if status == "several_rows":
        assert [m["name"] for m in out["matches"]] == ["Twin A", "Twin B"]


async def test_lookup_rejects_empty_name(env_dirs):
    r = await call(make_deps(env_dirs), "lookup_registry_product", {"name": ""})
    assert r.is_error


# ---- count --------------------------------------------------------------------------------

def strict_broad(q):
    if "METHODS" not in q:
        return coverage_counts(q)
    if 'METHODS:"flow cytometry"' in q:
        return 30000
    return 939 if "AND METHODS:\"Cytek\"" in q else 691


async def test_count_aurora(env_dirs):
    deps = make_deps(env_dirs, Fake(counts=strict_broad))
    r = await call(deps, "count_platform_adoption",
                   {"product": "Aurora", "start_year": 2024, "end_year": 2025})
    assert not r.is_error, text(r)
    out = r.structured_content
    assert out["label"] == "Aurora family (incl. CS, Evo)"
    assert any("never add the two" in n for n in out["notes"])
    assert out["never_add"].startswith("STRICT and BROAD are separate")
    assert "papers whose full text Europe PMC holds" in out["coverage_wording"]
    assert out["method_version"] == "1.1"
    assert out["complete"] is True and "next_step" not in out
    assert out["registry"]["file"] == "registry.csv" and out["registry"]["checked_by"] == "SP"
    assert "{year}" in out["queries"]["strict"]
    y = out["years"][0]
    assert (y["year"], y["strict"]["count"], y["broad"]["count"], y["baseline"]["count"]) == (
        2024, 691, 939, 30000)
    assert set(y) == {"year", "partial", "pre_launch", "strict", "broad", "baseline", "coverage"}
    assert y["strict"]["status"] == "counted" and y["strict"]["fetched_at"]
    assert "query" not in y["strict"]
    assert y["coverage"]["papers_whose_full_text_europe_pmc_holds"]["count"] == 600
    assert out["years"][1]["partial"] is False   # 2025 is complete on 24 Nov 2026
    # STRICT and BROAD never added: no number in the response equals their sum
    assert str(691 + 939) not in json.dumps(out)


async def test_count_accuracy_per_set(env_dirs):
    out = (await call(make_deps(env_dirs), "count_platform_adoption",
                      {"product": "Aurora", "start_year": 2024, "end_year": 2024}
                      )).structured_content
    acc = out["accuracy"]
    strict = acc["STRICT"][0]["text"]
    assert strict == ("3 of 3 checked were real uses (incl. 1 Aurora CS) (1 unclear excluded), "
                      "seed 1, method 1.0 (counts now use method 1.1), set size 3616, "
                      "all years, drawn 2026-11-23, judged 2026-11-23")
    assert [e["set"] for e in acc["BROAD"]] == ["strict", "broad_only"]
    assert acc["BROAD"][1]["text"].startswith("2 of 3 checked were real uses (0 unclear")
    assert acc["BROAD"][1]["method_version"] == "1.1"
    assert acc["pre_launch"][0]["text"] == "not hand-checked"
    assert "never pooled" in acc["note"]


async def test_sentence_text_from_verdict_files_never_returned(env_dirs):
    deps = make_deps(env_dirs)
    outs = [await call(deps, "count_platform_adoption", {"product": "Aurora",
                                                          "start_year": 2024, "end_year": 2024}),
            await call(deps, "get_adoption_evidence",
                       {"sample_id": "Aurora_strict_seed1_2026-11-23"}),
            await call(deps, "compare_platforms", {"products": ["Aurora", "Aurora CS"],
                                                   "start_year": 2024, "end_year": 2024})]
    for r in outs:
        assert not r.is_error, text(r)
        assert CANARY not in json.dumps(r.structured_content) and CANARY not in text(r)


async def test_count_rejections_are_specific(env_dirs):
    deps = make_deps(env_dirs)
    cases = {
        "ID7000": "in Registry, not yet checked (row 6",
        "Nope": "not in Registry (registry.csv",
        "Twin": "in Registry more than once (row 7 (Twin A",
    }
    for name, msg in cases.items():
        r = await call(deps, "count_platform_adoption", {"product": name})
        assert r.is_error and msg in text(r), text(r)
    r = await call(deps, "count_platform_adoption", {"product": "Aurora", "end_year": 2027})
    assert r.is_error and "after the current year 2026" in text(r)
    r = await call(deps, "count_platform_adoption",
                   {"product": "Aurora", "start_year": 2025, "end_year": 2020})
    assert r.is_error and "start year 2025 is after end year 2020" in text(r)
    r = await call(deps, "count_platform_adoption", {"product": "Aurora", "time_limit_seconds": 1})
    assert r.is_error


async def test_failures_are_none_with_reason_never_zero(env_dirs):
    def counts(q):
        if "METHODS" not in q:
            return coverage_counts(q)
        return httpx.Response(500) if "Cytek" in q and "AND METHODS" in q else 5
    out = (await call(make_deps(env_dirs, Fake(counts=counts)), "count_platform_adoption",
                      {"product": "Aurora", "start_year": 2024, "end_year": 2024}
                      )).structured_content
    broad = out["years"][0]["broad"]
    assert broad == {"count": None, "status": "unavailable", "reason": "http 500",
                     "fetched_at": broad["fetched_at"]}
    assert out["years"][0]["strict"]["count"] == 5
    assert any("2024 broad: unavailable (http 500)" in n for n in out["notes"])


async def test_rejected_query_kept_separate(env_dirs):
    out = (await call(make_deps(env_dirs), "count_platform_adoption",
                      {"product": "Long One", "start_year": 2024, "end_year": 2024}
                      )).structured_content
    s = out["years"][0]["strict"]
    assert s["status"] == "rejected" and s["count"] is None
    assert s["reason"].startswith("rejected (local check): query is")
    assert out["years"][0]["baseline"]["status"] == "counted"


async def test_time_limit_gives_marked_partial_result_then_cache(env_dirs):
    clock = FakeClock()
    fake = Fake(clock=clock, step=10.0)
    deps = make_deps(env_dirs, fake, clock=clock)
    args = {"product": "CytoFLEX", "start_year": 2023, "end_year": 2025, "time_limit_seconds": 25}
    out = (await call(deps, "count_platform_adoption", args)).structured_content
    assert out["complete"] is False and "Call again" in out["next_step"]
    cells = [y[k] for y in out["years"] for k in ("strict", "baseline")]
    skipped = [c for c in cells if c["status"] == "unavailable"]
    assert skipped and all(c["count"] is None for c in skipped)
    assert all(c["reason"] == "not attempted: time limit of 25 s reached" for c in skipped)
    assert any(c["status"] == "counted" for c in cells)
    assert "not 0" in out["notes"][0]
    # each call gets a new limit; counts fetched before come from the cache
    for _ in range(10):
        out = (await call(deps, "count_platform_adoption", args)).structured_content
        if out["complete"]:
            break
    assert out["complete"] is True
    assert out["years"][0]["strict"]["from_cache"] is True


async def test_progress_is_reported(env_dirs):
    seen = []

    async def progress(p, total, message):
        seen.append((p, message))
    await call(make_deps(env_dirs), "count_platform_adoption",
               {"product": "CytoFLEX", "start_year": 2024, "end_year": 2024},
               progress_callback=progress)
    assert seen and seen[0] == (1, "Europe PMC request 1")


async def test_no_verdict_folder_says_so(env_dirs):
    deps = make_deps(env_dirs, verdicts=None)
    out = (await call(deps, "count_platform_adoption", {"product": "Aurora",
                                                         "start_year": 2024, "end_year": 2024})
           ).structured_content
    assert out["accuracy"]["STRICT"][0]["text"] == (
        "not hand-checked (no verdict folder: INSTRUMENT_VERDICTS_DIR is not set)")


# ---- evidence -----------------------------------------------------------------------------

async def test_evidence_by_id(env_dirs):
    def ft(pmcid):
        return httpx.Response(500) if pmcid == "PMCs2" else XML
    deps = make_deps(env_dirs, Fake(fulltext=ft))
    r = await call(deps, "get_adoption_evidence",
                   {"sample_id": "Aurora_strict_seed1_2026-11-23", "limit": 2})
    assert not r.is_error, text(r)
    out = r.structured_content
    assert (out["set"], out["seed"], out["method_version"], out["set_size"]) == (
        "strict", 1, "1.0", 3616)
    assert out["returned"] == 2 and out["next_offset"] == 2 and out["papers_in_sample"] == 4
    p1, p2 = out["papers"]
    assert p1["quote"] == "Cells were acquired on a Cytek Aurora spectral analyzer."
    assert p1["title"] == "Paper s1" and p1["europepmc_url"].endswith("/MED/s1")
    assert p2["quote"] == "quote unavailable" and "http 500" in p2["quote_note"]
    assert any("drawn under method 1.0" in n for n in out["notes"])
    assert out["hand_check"][0].startswith("3 of 3 checked were real uses")


async def test_evidence_rejections(env_dirs):
    deps = make_deps(env_dirs)
    r = await call(deps, "get_adoption_evidence", {"sample_id": "../registry"})
    assert r.is_error and "is not a sample ID" in text(r)
    r = await call(deps, "get_adoption_evidence", {"sample_id": "nope"})
    assert r.is_error and "no saved sample with ID 'nope'" in text(r)
    assert "Aurora_strict_seed1_2026-11-23" in text(r)
    r = await call(deps, "get_adoption_evidence",
                   {"sample_id": "Aurora_strict_seed1_2026-11-23", "offset": 9})
    assert r.is_error and "offset 9 is past the end" in text(r)
    r = await call(make_deps(env_dirs, samples=None), "get_adoption_evidence",
                   {"sample_id": "x"})
    assert r.is_error and "INSTRUMENT_SAMPLES_DIR is not set" in text(r)


PMID_URL = "https://europepmc.org/article/MED/27895316"
MAC_HOME = "/" + "Users/"  # macOS home prefix, built so this file never contains it
LEAKY_NOTES = ["IDs recovered from local/handcheck_aurora.prev.md",
               "copied from /home/someone/local/samples/old.json.",
               "see ~/notes/aurora.csv and draft_v2.md",
               f"source: {PMID_URL}"]


def leaky_dirs(env_dirs):
    """Samples and verdicts whose notes, file names and faults could leak into output."""
    reg, samples, verdicts = env_dirs
    save_sample_json(samples, "Aurora_strict_seed5_2026-11-23", "Aurora", "strict", 5,
                     ["s1", "s2"])
    rec = json.loads((samples / "Aurora_strict_seed5_2026-11-23.json").read_text())
    rec["notes"] = LEAKY_NOTES
    (samples / "Aurora_strict_seed5_2026-11-23.json").write_text(json.dumps(rec))
    (samples / "broken.json").write_text("{}")             # not a saved sample
    (samples / "garbled.json").write_text("{not json")     # not readable as JSON
    save_sample_json(samples, "Aurora_broad_only_seed6_2026-11-23", "Aurora", "broad_only", 6,
                     ["r1", "r2"])
    write_verdicts(verdicts / "rej_secret_verdicts_2026-11-25.csv",     # used, rejected
                   [("r1", "maybe"), ("r2", "Y")])
    write_verdicts(verdicts / "unused_secret_verdicts_2026-11-26_2.csv",  # not used, faulty
                   [("zz1", ""), ("", "Y")])
    write_verdicts(verdicts / "nodate_secret_verdicts_.csv", [("zz2", "Y")])
    return env_dirs


async def test_no_local_file_names_in_tool_output(env_dirs):
    reg, samples, verdicts = leaky_dirs(env_dirs)
    deps = make_deps(env_dirs)
    calls = [
        ("lookup_registry_product", {"name": "Aurora"}),
        ("count_platform_adoption", {"product": "Aurora", "start_year": 2024, "end_year": 2025}),
        ("compare_platforms", {"products": ["Aurora", "Aurora CS"], "start_year": 2024,
                               "end_year": 2025}),
        ("get_adoption_evidence", {"sample_id": "Aurora_strict_seed5_2026-11-23", "limit": 1}),
        ("get_adoption_evidence", {"sample_id": "broken"}),
    ]
    outputs = {}
    for tool, args in calls:
        r = await call(deps, tool, args)
        outputs[(tool, json.dumps(args))] = (
            r.is_error, text(r) + " " + json.dumps(r.structured_content))
    banned = [str(env_dirs[0].parent), MAC_HOME, "/home/", "local/", ".prev.md", "~/", "old.json",
              "aurora.csv", "draft_v2.md", "_secret_", "_verdicts_2026", "broken.json",
              "garbled.json", "Aurora_strict_seed5_2026-11-23.json", "verdict_file"]
    for key, (_, out) in outputs.items():
        found = [b for b in banned if b in out]
        assert not found, f"{key} leaks {found}"
    # the faults are still reported, by date or in neutral words
    count_out = outputs[("count_platform_adoption", json.dumps(calls[1][1]))][1]
    assert "verdict file judged 2026-11-25 (id r1): unknown verdict 'maybe'" in count_out
    assert "verdict file not used: verdict file judged 2026-11-26 (#2) line 2" in count_out
    assert "a verdict file: no _verdicts_YYYY-MM-DD date in the file name" in count_out
    assert "a saved sample file is not readable as JSON" in count_out
    assert "a saved sample file is not a saved sample (missing" in count_out
    is_error, broken_out = outputs[("get_adoption_evidence", json.dumps(calls[4][1]))]
    assert is_error and "saved sample 'broken' cannot be read: not a saved sample" in broken_out


async def test_saved_notes_scrubbed_but_urls_ids_and_links_kept(env_dirs):
    leaky_dirs(env_dirs)
    r = await call(make_deps(env_dirs), "get_adoption_evidence",
                   {"sample_id": "Aurora_strict_seed5_2026-11-23", "limit": 1})
    assert not r.is_error, text(r)
    out = r.structured_content
    assert out["notes"][:4] == ["IDs recovered from a local file",
                                "copied from a local file.",
                                "see a local file and a local file",
                                f"source: {PMID_URL}"]
    assert out["sample_id"] == "Aurora_strict_seed5_2026-11-23"
    p = out["papers"][0]
    assert p["id"] == "s1" and p["europepmc_url"].endswith("/MED/s1")
    assert p["doi_url"].endswith("10.1/s1")
    assert p["quote"] == "Cells were acquired on a Cytek Aurora spectral analyzer."


def test_scrub_paths_keeps_urls_intact():
    from adoption_mcp.tools import _scrub_paths
    for url in (PMID_URL, "https://www.ebi.ac.uk/europepmc/webservices/rest/search?format=json",
                "https://example.org/files/handcheck.csv"):
        assert _scrub_paths(f"see {url} and local/x.md") == f"see {url} and a local file"
    assert _scrub_paths("method 1.0; STRICT/BROAD; 3 of 4; e.g. Aurora CS") == (
        "method 1.0; STRICT/BROAD; 3 of 4; e.g. Aurora CS")


async def test_internal_error_never_shows_a_path(env_dirs, monkeypatch):
    from adoption_mcp import tools as tools_mod

    def boom(*a, **k):
        raise FileNotFoundError(2, "No such file or directory", "/home/someone/local/x.json")
    monkeypatch.setattr(tools_mod, "lookup_registry_product", boom)
    monkeypatch.setattr(tools_mod, "count_platform_adoption", boom)
    deps = make_deps(env_dirs)
    for tool, args in (("lookup_registry_product", {"name": "Aurora"}),
                       ("count_platform_adoption", {"product": "Aurora"})):
        r = await call(deps, tool, args)
        assert r.is_error, tool
        # the SDK may prefix "Error executing tool <name>: "
        assert text(r).endswith("internal error (FileNotFoundError): No such file or directory")
        assert MAC_HOME not in text(r) and "/home/" not in text(r) and "x.json" not in text(r)


async def test_evidence_time_limit_marks_unloaded_papers(env_dirs):
    clock = FakeClock()
    deps = make_deps(env_dirs, Fake(clock=clock, step=10.0), clock=clock)
    out = (await call(deps, "get_adoption_evidence",
                      {"sample_id": "Aurora_strict_seed1_2026-11-23",
                       "time_limit_seconds": 15})).structured_content
    assert out["complete"] is False
    last = out["papers"][-1]
    assert last["quote"] == "quote unavailable"
    assert "not loaded: not attempted: time limit of 15 s reached; call again with offset=" in (
        last["quote_note"])


# ---- compare ------------------------------------------------------------------------------

async def test_compare_side_by_side(env_dirs):
    out = (await call(make_deps(env_dirs), "compare_platforms",
                      {"products": ["CytoFLEX", "Aurora CS", "Aurora"],
                       "start_year": 2024, "end_year": 2024})).structured_content
    assert [p["product"] for p in out["products"]] == ["CytoFLEX", "Aurora CS", "Aurora"]
    assert out["notes"] == ["Aurora family (incl. CS, Evo) already includes Aurora CS papers; "
                            "never add the Aurora and Aurora CS rows."]
    assert "Never sum them, rank them" in out["never_combine"]
    assert not {"total", "sum", "rank", "trend"} & set(out)
    for p in out["products"]:
        assert p["method_version"] and p["coverage_wording"] and p["accuracy"]
    cs = out["products"][1]
    assert any("also counted in the Aurora family row" in n for n in cs["notes"])
    assert cs["accuracy"]["STRICT"][0]["text"] == "not hand-checked"


async def test_compare_rejections(env_dirs):
    deps = make_deps(env_dirs)
    r = await call(deps, "compare_platforms", {"products": ["Aurora"]})
    assert r.is_error
    r = await call(deps, "compare_platforms", {"products": ["Aurora"] * 5})
    assert r.is_error
    r = await call(deps, "compare_platforms", {"products": ["Aurora", "Cytek Aurora"]})
    assert r.is_error and "same Registry row was asked for twice" in text(r)
    r = await call(deps, "compare_platforms", {"products": ["Aurora", "ID7000", "Nope"]})
    assert r.is_error and "'ID7000': in Registry, not yet checked" in text(r)
    assert "'Nope': not in Registry" in text(r)


# ---- start-up -----------------------------------------------------------------------------

def test_server_refuses_to_start_without_registry(monkeypatch, capsys):
    with pytest.raises(ConfigError, match="INSTRUMENT_REGISTRY_CSV is not set"):
        deps_mod.from_env()
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert "cannot start: INSTRUMENT_REGISTRY_CSV is not set" in capsys.readouterr().err


def test_server_refuses_unreadable_registry(monkeypatch, tmp_path):
    monkeypatch.setenv("INSTRUMENT_REGISTRY_CSV", str(tmp_path / "missing.csv"))
    with pytest.raises(RegistryError, match="not found"):
        deps_mod.from_env()


def test_env_paths_used_from_any_folder(monkeypatch, env_dirs, tmp_path):
    reg, samples, verdicts = env_dirs
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setenv("INSTRUMENT_REGISTRY_CSV", str(reg))
    monkeypatch.setenv("INSTRUMENT_SAMPLES_DIR", str(samples))
    monkeypatch.setenv("INSTRUMENT_VERDICTS_DIR", str(verdicts))
    monkeypatch.setenv("LSTOOLS_CACHE_DB", str(tmp_path / "c" / "cache.sqlite"))
    d = deps_mod.from_env()
    assert (d.registry_path, d.samples_dir, d.verdicts_dir) == (reg, samples, verdicts)
    assert d.cache_is_persistent and (tmp_path / "c" / "cache.sqlite").exists()


# ---- core: before_call hook, years, accuracy reader ----------------------------------------

def test_before_call_skips_without_sending_and_never_caches(aurora, memory_cache):
    fake = Fake()
    epmc = EuropePMC(make_http(fake, max_retries=0), memory_cache)
    o = epmc.count("Q", ttl_seconds=100, before_call=lambda q: "not attempted: test")
    assert (o.status, o.count, o.reason, o.fetched_at) == (
        "unavailable", None, "not attempted: test", None)
    assert fake.requests == 0
    assert epmc.count("Q", ttl_seconds=100).count == 1000
    called = []
    o = epmc.count("Q", ttl_seconds=100, before_call=lambda q: called.append(q))
    assert o.from_cache and called == []  # cached counts need no request and no check


def test_count_adoption_rejects_future_and_reversed_years(aurora):
    epmc = EuropePMC(make_http(Fake(), max_retries=0))
    with pytest.raises(ValueError, match="after the current year"):
        count_adoption(aurora, epmc, today=lambda: TODAY, start_year=2026, end_year=2027)
    with pytest.raises(ValueError, match="is after end year"):
        count_adoption(aurora, epmc, today=lambda: TODAY, start_year=2025, end_year=2024)


def test_budget_counts_calls_and_skips():
    clock = FakeClock()
    b = Budget(10, clock=clock)
    assert b.before_call() is None
    clock.now += 10
    assert b.before_call() == "not attempted: time limit of 10 s reached"
    assert (b.calls_made, b.calls_skipped, b.complete) == (1, 1, False)


def test_verdict_reader_keeps_only_id_and_verdict(tmp_path):
    path = tmp_path / "x_verdicts_2026-11-23.csv"
    write_verdicts(path, [("a", "Y"), ("b", "?")])
    vf = accuracy.read_verdict_file(path)
    assert vf.verdicts == {"a": "Y", "b": "?"} and vf.judged == "2026-11-23"
    assert CANARY not in repr(vf)


@pytest.mark.parametrize("label,msg", [
    ("maybe", "unknown verdict 'maybe' (allowed: Y, y, N, n, ?, CS)"),
    ("", "verdict is empty"),
    (CANARY * 3, "unknown verdict '" + CANARY[:20] + "…'"),
])
def test_bad_verdict_label_rejects_file(env_dirs, label, msg):
    reg, samples, verdicts = env_dirs
    write_verdicts(verdicts / "handcheck_aurora_verdicts_2026-11-23.csv",
                   [("s1", "Y"), ("s2", label), ("s3", "Y"), ("s4", "Y")])
    entry = accuracy.hand_checks("Aurora", samples, verdicts).for_set("strict")[0]
    assert entry["status"] == "rejected"
    assert entry["text"].startswith("hand-check file rejected: ") and msg in entry["text"]
    assert CANARY not in entry["text"].replace(CANARY[:20], "")


def test_cs_label_only_for_family_row(env_dirs):
    reg, samples, verdicts = env_dirs
    save_sample_json(samples, "Aurora-CS_strict_seed1_2026-11-23", "Aurora CS", "strict", 1,
                     ["c1", "c2"])
    write_verdicts(verdicts / "cs_verdicts_2026-11-24.csv", [("c1", "Y"), ("c2", "CS")])
    entry = accuracy.hand_checks("Aurora CS", samples, verdicts).for_set("strict")[0]
    assert entry["status"] == "rejected"
    assert "only allowed for the Aurora family row" in entry["text"]


def test_verdicts_linked_by_whole_sample_not_single_id(env_dirs):
    reg, samples, verdicts = env_dirs
    r = accuracy.hand_checks("Aurora", samples, verdicts)
    # s4 is in both samples and judged in both files; each file is linked only
    # to the sample it holds in full
    assert [(e.sample_id, e.verdict_file) for e in r.by_set["strict"]] == [
        ("Aurora_strict_seed1_2026-11-23", "handcheck_aurora_verdicts_2026-11-23.csv")]
    assert [(e.sample_id, e.verdict_file) for e in r.by_set["broad_only"]] == [
        ("Aurora_broad_only_seed2_2026-11-23", "handcheck_aurora_seed2_verdicts_2026-11-24.csv")]


def test_separate_checks_of_one_set_are_not_pooled(env_dirs):
    reg, samples, verdicts = env_dirs
    save_sample_json(samples, "Aurora_broad_only_seed1_2026-11-23", "Aurora", "broad_only", 1,
                     ["x1", "x2"], method="1.0", size=1714)
    write_verdicts(verdicts / "seed1b_verdicts_2026-11-23.csv", [("x1", "Y"), ("x2", "N")])
    entries = accuracy.hand_checks("Aurora", samples, verdicts).for_set("broad_only")
    assert [e["text"].split(",")[0] for e in entries] == [
        "1 of 2 checked were real uses (0 unclear excluded)",
        "2 of 3 checked were real uses (0 unclear excluded)"]
