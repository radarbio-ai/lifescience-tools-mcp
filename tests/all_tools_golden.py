"""Golden output of all five tools with the publisher UNSET, captured from the code before
the publisher change that hides Registry details (file name, row and Ready counts, row
numbers, Checked by, As-of date). That change must leave every output here unchanged.

Covers every success and error path listed in CASES, the "family" key included, plus
tools/list (name, title, description, input schema of each tool) and the server
instructions.

Built offline: fake Europe PMC and USAspending (httpx MockTransport; tests block sockets),
fixed dates and fixed clocks, so fetched_at and run_started_at are kept, not dropped. Each
case gets fresh Deps and an empty in-memory cache. Paths never appear in the file: the
capture refuses to write if the temporary folder's path shows up in any output.

Success results are stored as structured content (their text block is the same JSON);
error results as their text (structured content is None).

Regenerate (only when a change to unset output is intended; without --write it refuses
and writes nothing):
    uv run python -m tests.all_tools_golden --write

Before regenerating for get_company_reported_results (Part 4), check that the new output only
ADDS to the golden file (every case identical, tools/list and instructions grown by the
company tool and text only); prints three results and writes nothing:
    uv run python -m tests.all_tools_golden --check-additions
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

import anyio

GOLDEN = Path(__file__).resolve().parent / "all_tools_unset_golden.json"
EPMC_NOW = dt.datetime(2026, 11, 24, 9, 30, tzinfo=dt.timezone.utc)


# ---- Registries and folders ---------------------------------------------------------------

def _adoption_dirs(root: Path):
    """The server tests' Registry plus CytoFLEX S (a derived family with CytoFLEX), their two
    Aurora samples and verdicts, and samples of a product not in the Registry (Ghost) and of
    a name on two rows (Twin)."""
    from .test_mcp_server import registry_rows, save_sample_json, write_verdicts
    from .test_registry import write_csv

    root.mkdir()
    rows = registry_rows() + [
        {"Platform / product name": "CytoFLEX S", "Company (owner today)": "Beckman Coulter",
         "Launch year": "2017", "Ready for server 1? - formula": "Y"}]
    reg = write_csv(root / "registry.csv", rows)
    samples = root / "samples"
    samples.mkdir()
    verdicts = root / "verdicts"
    verdicts.mkdir()
    save_sample_json(samples, "Aurora_strict_seed1_2026-11-23", "Aurora", "strict", 1,
                     ["s1", "s2", "s3", "s4"], method="1.0", size=3616)
    save_sample_json(samples, "Aurora_broad_only_seed2_2026-11-23", "Aurora", "broad_only", 2,
                     ["b1", "b2", "s4"], size=1409)
    save_sample_json(samples, "Ghost_strict_seed1", "Ghost", "strict", 1, ["g1"])
    save_sample_json(samples, "Twin_strict_seed1", "Twin", "strict", 1, ["t1"])
    write_verdicts(verdicts / "handcheck_aurora_verdicts_2026-11-23.csv",
                   [("s1", "Y"), ("s2", "y"), ("s3", "CS"), ("s4", "?")])
    write_verdicts(verdicts / "handcheck_aurora_seed2_verdicts_2026-11-24.csv",
                   [("b1", "y"), ("b2", "n"), ("s4", "Y")])
    return reg, samples, verdicts


def _typed_dirs(root: Path):
    """The Product Type tests' Registry (with loader warnings) and a Bead reader sample."""
    from .test_mcp_server import save_sample_json
    from .test_product_type import write_typed

    root.mkdir()
    reg = write_typed(root)
    samples = root / "samples"
    samples.mkdir()
    verdicts = root / "verdicts"
    verdicts.mkdir()
    save_sample_json(samples, "PT_Bead_Box_strict_seed1", "PT Bead Box", "strict", 1, ["b1"])
    return reg, samples, verdicts


def _price_registry(root: Path) -> Path:
    """The price tool tests' Registry plus Aurora CS (a sibling of Aurora)."""
    from .test_price_tool import WITH_TYPE, rows
    from .test_registry import write_csv

    root.mkdir()
    return write_csv(root / "registry.csv", rows() + [
        {"Platform / product name": "Aurora CS", "Company (owner today)": "Cytek Biosciences",
         "Name variant 1": "Cytek Aurora CS", "Ambiguous name? (Y/N)": "Y",
         "Must appear with (for ambiguous names)": '"Cytek"',
         "Ready for server 1? - formula": "Y", "Product Type": "Instrument"}],
        headers=WITH_TYPE)


# ---- Deps (fresh per case) ----------------------------------------------------------------

def _adoption_deps(dirs):
    from adoption_mcp.deps import Deps
    from instrument_adoption.europepmc import EuropePMC
    from lstools_common.cache import Cache

    from .conftest import FakeClock, make_http
    from .test_mcp_server import TODAY, Fake

    reg, samples, verdicts = dirs
    clock = FakeClock()
    epmc = EuropePMC(make_http(Fake(), clock, max_retries=0), Cache(None),
                     clock=lambda: EPMC_NOW)
    return Deps(epmc=epmc, registry_path=reg, samples_dir=samples, verdicts_dir=verdicts,
                today=lambda: TODAY, monotonic=clock)


def _price_deps(registry: Path):
    """USAspending answers "Cytek Aurora" with three contracts: an instrument, one naming the
    sibling Aurora CS (excluded) and one also naming ID7000 (bundled)."""
    from .conftest import FakeUSAspending, detail_body, search_row
    from .test_price_tool import AURORA_GID, AURORA_ROW, make_deps

    sibling = search_row("SIB1", "CYTEK AURORA CS 5L CELL SORTER")
    other = search_row("OTH1", "CYTEK AURORA 4 LASER AND ID7000 SPECTRAL ANALYZER")
    fake = FakeUSAspending(
        {"Cytek Aurora": {"contracts": [AURORA_ROW, sibling, other]}},
        {AURORA_GID: detail_body(AURORA_GID, 247248.34),
         other["generated_internal_id"]: detail_body(other["generated_internal_id"], 300000.0)})
    deps, _ = make_deps(registry.parent, registry=registry, fake=fake)
    return deps


# ---- cases --------------------------------------------------------------------------------

A, T, P, NO_TYPE = "adoption", "typed", "price", "price_no_product_type"

CASES = [
    # lookup: every status, name forms, warnings, empty name
    ("lookup Aurora", A, "lookup_registry_product", {"name": "Aurora"}),
    ("lookup CytoFLEX (family row)", A, "lookup_registry_product", {"name": "CytoFLEX"}),
    ("lookup CytoFLEX S (member row)", A, "lookup_registry_product", {"name": "CytoFLEX S"}),
    ("lookup Smruti (not in Registry)", A, "lookup_registry_product", {"name": "Smruti"}),
    ("lookup ID7000 (not yet checked)", A, "lookup_registry_product", {"name": "ID7000"}),
    ("lookup Twin (several rows)", A, "lookup_registry_product", {"name": "Twin"}),
    ("lookup Cytek Aurora", A, "lookup_registry_product", {"name": "Cytek Aurora"}),
    ("lookup cytek aurora", A, "lookup_registry_product", {"name": "cytek aurora"}),
    ("lookup Aurora by Cytek", A, "lookup_registry_product", {"name": "Aurora by Cytek"}),
    ("lookup empty name", A, "lookup_registry_product", {"name": " "}),
    ("lookup PT Add-on Module (not included)", T, "lookup_registry_product",
     {"name": "PT Add-on Module"}),
    # count: refusals, then results with and without detail, family rows
    ("count Smruti (not in Registry)", A, "count_platform_adoption", {"product": "Smruti"}),
    ("count Twin (several rows)", A, "count_platform_adoption", {"product": "Twin"}),
    ("count ID7000 (not yet checked)", A, "count_platform_adoption", {"product": "ID7000"}),
    ("count future years", A, "count_platform_adoption",
     {"product": "Aurora", "start_year": 2030, "end_year": 2031}),
    ("count PT Add-on Module (not included)", T, "count_platform_adoption",
     {"product": "PT Add-on Module"}),
    ("count Aurora 2024", A, "count_platform_adoption",
     {"product": "Aurora", "start_year": 2024, "end_year": 2024}),
    ("count Aurora 2024 detail", A, "count_platform_adoption",
     {"product": "Aurora", "start_year": 2024, "end_year": 2024, "detail": True}),
    ("count CytoFLEX 2024 (family row)", A, "count_platform_adoption",
     {"product": "CytoFLEX", "start_year": 2024, "end_year": 2024}),
    ("count CytoFLEX S 2024 (member row)", A, "count_platform_adoption",
     {"product": "CytoFLEX S", "start_year": 2024, "end_year": 2024}),
    # compare
    ("compare same row twice", A, "compare_platforms", {"products": ["Aurora", "Cytek Aurora"]}),
    ("compare Twin, Nope, ID7000 (mixed refusals)", A, "compare_platforms",
     {"products": ["Twin", "Nope", "ID7000"]}),
    ("compare CytoFLEX, CytoFLEX S 2024", A, "compare_platforms",
     {"products": ["CytoFLEX", "CytoFLEX S"], "start_year": 2024, "end_year": 2024}),
    # evidence
    ("evidence Aurora strict, limit 1", A, "get_adoption_evidence",
     {"sample_id": "Aurora_strict_seed1_2026-11-23", "limit": 1}),
    ("evidence Ghost (not in Registry)", A, "get_adoption_evidence",
     {"sample_id": "Ghost_strict_seed1"}),
    ("evidence Twin (several rows)", A, "get_adoption_evidence",
     {"sample_id": "Twin_strict_seed1"}),
    ("evidence unknown sample ID", A, "get_adoption_evidence", {"sample_id": "nope"}),
    ("evidence PT Bead Box (not included)", T, "get_adoption_evidence",
     {"sample_id": "PT_Bead_Box_strict_seed1"}),
    # price
    ("price Aurora (sibling and other product named)", P, "get_price_evidence",
     {"product": "Aurora"}),
    ("price ID7000 (names not yet checked)", P, "get_price_evidence", {"product": "ID7000"}),
    ("price Twin (several rows)", P, "get_price_evidence", {"product": "Twin"}),
    ("price Zorblax (not in Registry)", P, "get_price_evidence", {"product": "Zorblax"}),
    ("price Cytek Reagents (not an instrument)", P, "get_price_evidence",
     {"product": "Cytek Reagents"}),
    ("price Aurora, Registry without Product Type", NO_TYPE, "get_price_evidence",
     {"product": "Aurora"}),
]


def _sorted_ids(value):
    if isinstance(value, dict):
        out = {k: _sorted_ids(v) for k, v in value.items()}
        if isinstance(out.get("saved_sample_ids"), list):
            out["saved_sample_ids"] = sorted(out["saved_sample_ids"])
        return out
    if isinstance(value, list):
        return [_sorted_ids(v) for v in value]
    return value


async def capture(root: Path) -> dict:
    """Every case, tools/list and the instructions, from files written under root (an empty
    folder). Raises if root's path appears in any output."""
    from mcp import Client

    from adoption_mcp.server import build_server

    adirs = _adoption_dirs(root / "adoption")
    tdirs = _typed_dirs(root / "typed")
    preg = _price_registry(root / "price")
    deps_for = {A: lambda: _adoption_deps(adirs), T: lambda: _adoption_deps(tdirs),
                P: lambda: _price_deps(preg), NO_TYPE: lambda: _price_deps(adirs[0])}

    cases = {}
    for key, kind, tool, args in CASES:
        async with Client(build_server(deps_for[kind]())) as c:
            r = await c.call_tool(tool, args)
        entry = {"tool": tool, "args": args, "is_error": r.is_error}
        if r.is_error:
            entry["text"] = " ".join(getattr(b, "text", "") for b in r.content)
        else:
            entry["structured"] = _sorted_ids(r.structured_content)
        cases[key] = entry

    async with Client(build_server(deps_for[A]())) as c:
        instructions = c.instructions
        tools = [{"name": t.name, "title": t.title, "description": t.description,
                  "input_schema": t.input_schema}
                 for t in sorted((await c.list_tools()).tools, key=lambda t: t.name)]

    out = {"instructions": instructions, "tools_list": tools, "cases": cases}
    dumped = json.dumps(out, ensure_ascii=False)
    for path in {str(root), str(root.resolve())}:
        if path in dumped:
            raise AssertionError(f"a local path appears in the output: {path}")
    return out


def dumps(result: dict) -> str:
    return json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def _block_sockets() -> None:
    """As conftest does for tests: --write runs outside pytest, so it blocks sockets itself."""
    import socket

    def blocked(*args, **kwargs):
        raise RuntimeError("Network access is blocked while capturing the golden file.")

    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked


COMPANY_TOOL = "get_company_reported_results"


def additions_only(old: dict, new: dict, company_text: str) -> dict[str, bool]:
    """The three checks that new differs from old only by the company tool and its text."""
    return {
        "cases identical": new["cases"] == old["cases"],
        "tools_list without the company tool == old tools_list":
            [t for t in new["tools_list"] if t["name"] != COMPANY_TOOL] == old["tools_list"],
        "instructions without the company text == old instructions":
            new["instructions"].replace(" " + company_text, "", 1) == old["instructions"],
    }


def check_additions() -> int:
    from .company_fakes import COMPANY_TEXT_UNSET

    _block_sockets()
    old = json.loads(GOLDEN.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        new = anyio.run(capture, Path(tmp))
    results = additions_only(old, new, COMPANY_TEXT_UNSET)
    for check, ok in results.items():
        print(f"{'PASS' if ok else 'FAIL'}  {check}")
    print(f"(company tool listed now: {any(t['name'] == COMPANY_TOOL for t in new['tools_list'])};"
          f" company text in instructions now: {COMPANY_TEXT_UNSET in new['instructions']})")
    return 0 if all(results.values()) else 1


def main(argv: list[str]) -> int:
    if argv == ["--check-additions"]:
        return check_additions()
    if argv != ["--write"]:
        print(f"refusing to overwrite {GOLDEN.name}: run with --write (only when a change to "
              "unset output is intended)", file=sys.stderr)
        return 2
    _block_sockets()
    with tempfile.TemporaryDirectory() as tmp:
        result = anyio.run(capture, Path(tmp))
    GOLDEN.write_text(dumps(result), encoding="utf-8")
    print(f"wrote {GOLDEN.name}: {len(result['cases'])} cases, "
          f"{len(result['tools_list'])} tools")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
