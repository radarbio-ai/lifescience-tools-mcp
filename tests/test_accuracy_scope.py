"""Accuracy output for rows checked on some years only (G1), rows where STRICT = BROAD (G2),
and derived family rows. Through the MCP tools, offline (fixtures from test_mcp_server)."""

from __future__ import annotations

import pytest

from instrument_adoption import accuracy

from .test_mcp_server import CANARY, call, make_deps, save_sample_json
from .test_registry import write_csv

pytestmark = pytest.mark.anyio

ONE_QUERY_NOTE = ("Hand-checked samples, per set. STRICT and BROAD are the same query for this "
                  "product, so the STRICT check is also the BROAD check. Separate checks are "
                  "listed separately and never pooled.")
S_BASE = ("18 of 18 checked were real uses (2 unclear excluded), seed 1, method 1.1, set size "
          "1776, years 2024, 2025, drawn 2026-11-23, judged 2026-12-06")
SHEETS_COLS = ["row", "set", "source", "id", "pmcid", "year", "title", "journal",
               "europepmc_url", "doi_url", "open_access", "sentence", "note", "metadata_call",
               "fulltext_call", "flag", "s_match", "models_named", "model_checked", "verdict",
               "notes", "run_status"]


@pytest.fixture
def anyio_backend():
    return "asyncio"


def write_sheets_verdicts(path, verdicts):
    """As Google Sheets exports it: no BOM, CRLF, extra columns, pasted text in notes."""
    lines = [",".join(SHEETS_COLS)]
    for n, (paper_id, verdict) in enumerate(verdicts, start=1):
        row = {c: "" for c in SHEETS_COLS}
        row.update({"row": str(n), "set": "strict", "id": paper_id, "verdict": verdict,
                    "s_match": "S", "models_named": "none named", "model_checked": "S or LX",
                    "sentence": f"{CANARY} {paper_id}", "notes": f"{CANARY} note"})
        lines.append(",".join(row[c] for c in SHEETS_COLS))
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))


def rows():
    ready = {"Ready for server 1? - formula": "Y"}
    return [
        {"Platform / product name": "Aurora", "Company (owner today)": "Cytek Biosciences",
         "Name variant 1": "Cytek Aurora", "Ambiguous name? (Y/N)": "Y",
         "Must appear with (for ambiguous names)": '"Cytek"', "Launch year": "2017", **ready},
        {"Platform / product name": "CytoFLEX", "Company (owner today)": "Beckman Coulter",
         "Launch year": "2015", **ready},
        {"Platform / product name": "CytoFLEX S", "Company (owner today)": "Beckman Coulter",
         "Launch year": "2017", **ready},
        {"Platform / product name": "Attune NxT", "Company (owner today)": "Thermo",
         "Launch year": "2010", **ready},
    ]


S_IDS = [f"c{i}" for i in range(1, 21)]


@pytest.fixture
def dirs(tmp_path):
    reg = write_csv(tmp_path / "registry.csv", rows())
    samples, verdicts = tmp_path / "samples", tmp_path / "verdicts"
    samples.mkdir()
    verdicts.mkdir()
    save_sample_json(samples, "CytoFLEX-S_strict_seed1_2026-12-04", "CytoFLEX S", "strict", 1,
                     S_IDS, size=1776, years=[2024, 2025])
    write_sheets_verdicts(verdicts / "handcheck_row56_2024-2025_verdicts_2026-12-06.csv",
                          [(i, "?" if i in ("c3", "c9") else "Y") for i in S_IDS])
    return reg, samples, verdicts


async def count(dirs, product, start, end):
    r = await call(make_deps(dirs), "count_platform_adoption",
                   {"product": product, "start_year": start, "end_year": end})
    assert not r.is_error
    return r.structured_content


# ---- 1. a Google Sheets verdict file is read (pins current behaviour) ------------------------

def test_sheets_verdict_file_without_bom_with_extra_columns_is_read(dirs):
    _, samples, verdicts = dirs
    raw = next(verdicts.iterdir()).read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r\n" in raw
    entry = accuracy.hand_checks("CytoFLEX S", samples, verdicts).for_set("strict")[0]
    assert entry["status"] == "measured" and entry["text"] == S_BASE
    assert CANARY not in repr(entry)


# ---- G1: years the sample did not cover ---------------------------------------------------

async def test_count_covering_unsampled_years_says_so(dirs):
    acc = (await count(dirs, "CytoFLEX S", 2019, 2026))["accuracy"]
    want = (S_BASE + ". Accuracy was measured on 2024–2025 papers only; this count also covers "
            "2019–2023 and 2026, which were not sampled.")
    assert acc["STRICT"][0]["text"] == want
    assert acc["BROAD"][0]["text"] == want


async def test_no_years_note_when_count_is_within_sampled_years(dirs):
    acc = (await count(dirs, "CytoFLEX S", 2024, 2025))["accuracy"]
    assert acc["STRICT"][0]["text"] == S_BASE


async def test_no_years_note_for_a_sample_of_all_years(dirs):
    _, samples, verdicts = dirs
    save_sample_json(samples, "Aurora_strict_seed1_2026-11-23", "Aurora", "strict", 1,
                     ["a1", "a2"], years=None)
    write_sheets_verdicts(verdicts / "aurora_verdicts_2026-11-23.csv", [("a1", "Y"), ("a2", "N")])
    acc = (await count(dirs, "Aurora", 2019, 2026))["accuracy"]
    assert acc["STRICT"][0]["text"].endswith("all years, drawn 2026-11-23, judged 2026-11-23")


async def test_compare_gives_each_product_its_own_years_note(dirs):
    _, samples, verdicts = dirs
    save_sample_json(samples, "CytoFLEX_strict_seed1_2026-12-03", "CytoFLEX", "strict", 1,
                     ["f1", "f2"], size=7803, years=[2025])
    write_sheets_verdicts(verdicts / "row55_verdicts_2026-12-05.csv", [("f1", "Y"), ("f2", "Y")])
    r = await call(make_deps(dirs), "compare_platforms",
                   {"products": ["CytoFLEX", "CytoFLEX S"], "start_year": 2019, "end_year": 2026})
    assert not r.is_error
    family, member = r.structured_content["products"]
    assert family["accuracy"]["STRICT"][0]["text"].endswith(
        "judged 2026-12-05. Accuracy was measured on 2025 papers only; this count also covers "
        "2019–2024 and 2026, which were not sampled.")
    assert member["accuracy"]["STRICT"][0]["text"].endswith(
        "judged 2026-12-06. Accuracy was measured on 2024–2025 papers only; this count also "
        "covers 2019–2023 and 2026, which were not sampled.")


async def test_pre_launch_compared_only_with_count_years_before_launch(dirs):
    _, samples, verdicts = dirs
    save_sample_json(samples, "Aurora_pre_launch_seed1_2026-11-23", "Aurora", "pre_launch", 1,
                     ["p1"], size=1, years=[2016])
    write_sheets_verdicts(verdicts / "pre_verdicts_2026-11-23.csv", [("p1", "N")])
    base = ("0 of 1 checked were real uses (0 unclear excluded), seed 1, method 1.1, set size 1, "
            "years 2016, drawn 2026-11-23, judged 2026-11-23")
    # no year before launch (2017) in the count: no note
    assert (await count(dirs, "Aurora", 2024, 2025))["accuracy"]["pre_launch"][0]["text"] == base
    # 2016 is the only pre-launch year counted: no note
    assert (await count(dirs, "Aurora", 2016, 2025))["accuracy"]["pre_launch"][0]["text"] == base
    # 2015 is before launch and not sampled; 2017-2025 are not pre-launch years
    assert (await count(dirs, "Aurora", 2015, 2025))["accuracy"]["pre_launch"][0]["text"] == (
        base + ". Accuracy was measured on 2016 papers only; this count also covers 2015, "
        "which was not sampled.")


@pytest.mark.parametrize("counted,tail", [
    ([2026], "covers 2026, which was not sampled."),
    ([2023, 2026], "covers 2023 and 2026, which were not sampled."),
    ([2022, 2023], "covers 2022–2023, which were not sampled."),
])
def test_years_note_one_year_was_more_years_were(counted, tail):
    assert accuracy.years_note([2024, 2025], counted).endswith(tail)


# ---- G2: STRICT = BROAD -------------------------------------------------------------------

async def test_strict_equals_broad_shows_the_strict_check_for_broad(dirs):
    out = await count(dirs, "CytoFLEX S", 2024, 2025)
    assert out["strict_equals_broad"] is True
    acc = out["accuracy"]
    assert acc["BROAD"] == acc["STRICT"]
    assert [e["set"] for e in acc["BROAD"]] == ["strict"]
    assert not any(e["status"] == "not_hand_checked" for e in acc["BROAD"])
    assert acc["note"] == ONE_QUERY_NOTE
    assert "no single accuracy figure" not in acc["note"]


async def test_strict_equals_broad_without_checks_says_not_hand_checked_once(dirs):
    acc = (await count(dirs, "Attune NxT", 2024, 2025))["accuracy"]
    assert acc["BROAD"] == acc["STRICT"] == [{
        "set": "strict", "measures": "papers matched by STRICT",
        "status": "not_hand_checked", "text": "not hand-checked"}]
    assert acc["note"] == ONE_QUERY_NOTE


# ---- derived family rows -----------------------------------------------------------------

async def test_family_row_note_names_its_members(dirs):
    acc = (await count(dirs, "CytoFLEX", 2024, 2025))["accuracy"]
    assert acc["note"] == (ONE_QUERY_NOTE + " A real use here means any model of this family "
                           "(members: CytoFLEX S).")


async def test_member_row_and_hand_written_family_get_no_family_note(dirs):
    assert (await count(dirs, "CytoFLEX S", 2024, 2025))["accuracy"]["note"] == ONE_QUERY_NOTE
    note = (await count(dirs, "Aurora", 2024, 2025))["accuracy"]["note"]
    assert "any model of this family" not in note and "no single accuracy figure" in note
