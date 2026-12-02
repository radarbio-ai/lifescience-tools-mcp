"""Product Type in the adoption tools (Part 2, Dec 01 Registry).

Only rows whose Product Type is Instrument (case-insensitive, trimmed) are covered by
count_platform_adoption, compare_platforms, lookup_registry_product and
get_adoption_evidence; other rows are refused by name even when Ready = Y. The loader
warns about unknown values and about Ready rows that are not Instrument. All of this
applies only when the "Product Type" column exists. Test rows are named for what they
test; row numbers come from this file's own fixture, never from the real export.
"""

from __future__ import annotations

import pytest

from instrument_adoption import settings
from instrument_adoption.registry import load_registry

from .test_mcp_server import (
    Fake,
    call,
    env_dirs,  # noqa: F401  (fixture: the server tests' Registry, no Product Type column)
    make_deps,
    save_sample_json,
    text,
)
from .test_registry import HEADERS, write_csv

WITH_TYPE = HEADERS + ["Product Type"]
READY = {"Ready for server 1? - formula": "Y"}
NOT_READY = {"Ready for server 1? - formula": "N"}
COVERED = "only Instrument rows are covered"

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def typed_rows():
    def row(name, ptype, ready):
        return {"Platform / product name": name, "Company (owner today)": "PT Co",
                "Launch year": "2015", "Product Type": ptype, **(READY if ready else NOT_READY)}
    return [
        row("PT Analyzer", "Instrument", True),
        row("PT Analyzer Spaced", "  instrument ", True),
        row("PT Prep Station", "Sample Prep instrument", True),
        row("PT Bead Box", "Bead reader", False),
        row("PT Add-on Module", "Module", True),
        row("PT Software Suite", "Software", False),
        row("PT Reagent Kit", "Consumable", False),
        row("PT Blank Type", "", True),
        row("PT Mystery", "Gadget", False),
        row("PT Mystery Ready", "gadget", True),
        row("PT Bead Shouting", " BEAD READER ", False),
    ]


# Spreadsheet row of each test row: header = 1, instruction row = 2, data from 3.
ROW = {r["Platform / product name"]: i for i, r in enumerate(typed_rows(), start=3)}


def write_typed(tmp_path, rows=None):
    return write_csv(tmp_path / "typed.csv", rows or typed_rows(), headers=WITH_TYPE)


@pytest.fixture
def typed_dirs(tmp_path):
    reg = write_typed(tmp_path)
    samples = tmp_path / "samples"
    samples.mkdir()
    verdicts = tmp_path / "verdicts"
    verdicts.mkdir()
    save_sample_json(samples, "PT_Prep_Station_strict_seed1", "PT Prep Station", "strict", 1,
                     ["p1", "p2"])
    save_sample_json(samples, "PT_Bead_Box_strict_seed1", "PT Bead Box", "strict", 1, ["b1"])
    save_sample_json(samples, "PT_Analyzer_strict_seed1", "PT Analyzer", "strict", 1, ["a1"])
    return reg, samples, verdicts


def not_included(ptype: str) -> str:
    return f"in Registry, not included: Product Type is {ptype!r}; {COVERED}"


# ---- A. known values --------------------------------------------------------------------

def test_known_product_types_constant():
    assert settings.PRODUCT_TYPES == ("Instrument", "Module", "Software", "Consumable",
                                      "Sample Prep instrument", "Bead reader")


# ---- B. loader warnings -----------------------------------------------------------------

def warnings_for(tmp_path, **kw):
    return load_registry(write_typed(tmp_path), **kw).warnings


def test_unknown_value_warned_with_row_and_value(tmp_path):
    w = warnings_for(tmp_path, include_not_ready=True)
    unknown = [x for x in w if "not a known Product Type" in x]
    assert any(f"row {ROW['PT Mystery']} (PT Mystery)" in x and "'Gadget'" in x
               for x in unknown)
    assert any(f"row {ROW['PT Mystery Ready']} (PT Mystery Ready)" in x and "'gadget'" in x
               for x in unknown)
    assert len(unknown) == 2   # known values in any case/spacing, and empty cells, are not


def test_unknown_value_warned_even_for_rows_not_loaded(tmp_path):
    # Ready = N rows are dropped by default, but the sheet value is still checked.
    w = warnings_for(tmp_path)
    assert any(f"row {ROW['PT Mystery']} (PT Mystery)" in x and "not a known Product Type" in x
               for x in w)


def test_ready_row_not_instrument_warned(tmp_path):
    w = warnings_for(tmp_path, include_not_ready=True)
    ready_not = [x for x in w if "Ready = Y but Product Type" in x]
    for name, shown in (("PT Prep Station", "is 'Sample Prep instrument'"),
                        ("PT Add-on Module", "is 'Module'"),
                        ("PT Blank Type", "is empty"),
                        ("PT Mystery Ready", "is 'gadget'")):
        assert any(f"row {ROW[name]} ({name})" in x and shown in x for x in ready_not), name
    assert len(ready_not) == 4   # not the Instrument rows, not the Ready = N rows


def test_warnings_are_not_errors(tmp_path):
    load = load_registry(write_typed(tmp_path), include_not_ready=True)
    assert [p.name for p in load.products] == [r["Platform / product name"]
                                               for r in typed_rows()]


def test_no_column_no_new_warnings(tmp_path):
    rows = [{k: v for k, v in r.items() if k != "Product Type"} for r in typed_rows()]
    load = load_registry(write_csv(tmp_path / "plain.csv", rows), include_not_ready=True)
    assert load.has_product_type is False
    assert not [x for x in load.warnings if "Product Type" in x]


# ---- C/D. lookup_registry_product -------------------------------------------------------

async def test_lookup_instrument_ready_shows_product_type(typed_dirs):
    out = (await call(make_deps(typed_dirs), "lookup_registry_product",
                      {"name": "PT Analyzer Spaced"})).structured_content
    assert (out["status"], out["message"]) == ("ready", "in Registry, checked")
    assert out["product"]["product_type"] == "instrument"   # as written, cleaned


@pytest.mark.parametrize("name,ptype", [
    ("PT Prep Station", "Sample Prep instrument"),   # Ready = Y
    ("PT Bead Box", "Bead reader"),                  # Ready = N: takes precedence
    ("PT Add-on Module", "Module"),
    ("PT Mystery Ready", "gadget"),
])
async def test_lookup_not_instrument_is_not_included(typed_dirs, name, ptype):
    r = await call(make_deps(typed_dirs), "lookup_registry_product", {"name": name})
    assert not r.is_error, text(r)
    out = r.structured_content
    assert out["status"] == "not_included"
    assert out["message"] == not_included(ptype)
    assert "not yet checked" not in out["message"]
    assert out["product"] is None
    assert out["matches"][0]["row"] == ROW[name]
    assert out["matches"][0]["product_type"] == ptype


async def test_lookup_empty_product_type_is_not_included(typed_dirs):
    out = (await call(make_deps(typed_dirs), "lookup_registry_product",
                      {"name": "PT Blank Type"})).structured_content
    assert out["status"] == "not_included"
    assert out["message"] == f"in Registry, not included: Product Type is empty; {COVERED}"


async def test_lookup_without_column_has_no_product_type(env_dirs):
    out = (await call(make_deps(env_dirs), "lookup_registry_product",
                      {"name": "Aurora"})).structured_content
    assert out["status"] == "ready"
    assert "product_type" not in out["product"]
    assert all("product_type" not in m for m in out["matches"])
    out = (await call(make_deps(env_dirs), "lookup_registry_product",
                      {"name": "ID7000"})).structured_content
    assert (out["status"], out["message"]) == ("not_yet_checked", "in Registry, not yet checked")


# ---- C. count_platform_adoption ---------------------------------------------------------

async def test_count_instrument_row_is_counted(typed_dirs):
    for name in ("PT Analyzer", "PT Analyzer Spaced"):
        r = await call(make_deps(typed_dirs), "count_platform_adoption",
                       {"product": name, "start_year": 2024, "end_year": 2024})
        assert not r.is_error, text(r)
        assert r.structured_content["product"] == name


@pytest.mark.parametrize("name,ptype", [
    ("PT Prep Station", "Sample Prep instrument"),
    ("PT Bead Box", "Bead reader"),
    ("PT Add-on Module", "Module"),
])
async def test_count_refuses_not_instrument(typed_dirs, name, ptype):
    fake = Fake()
    r = await call(make_deps(typed_dirs, fake), "count_platform_adoption",
                   {"product": name, "start_year": 2024, "end_year": 2024})
    assert r.is_error
    assert not_included(ptype) in text(r)
    assert f"row {ROW[name]}" in text(r)
    assert "not yet checked" not in text(r)
    assert fake.requests == 0


async def test_count_refuses_empty_product_type(typed_dirs):
    r = await call(make_deps(typed_dirs), "count_platform_adoption",
                   {"product": "PT Blank Type", "start_year": 2024, "end_year": 2024})
    assert r.is_error and "Product Type is empty" in text(r) and COVERED in text(r)


async def test_count_without_column_unchanged(env_dirs):
    r = await call(make_deps(env_dirs), "count_platform_adoption",
                   {"product": "CytoFLEX", "start_year": 2024, "end_year": 2024})
    assert not r.is_error, text(r)
    r = await call(make_deps(env_dirs), "count_platform_adoption",
                   {"product": "ID7000", "start_year": 2024, "end_year": 2024})
    assert r.is_error and "in Registry, not yet checked" in text(r)


# ---- C. compare_platforms ---------------------------------------------------------------

async def test_compare_refuses_not_instrument(typed_dirs):
    fake = Fake()
    r = await call(make_deps(typed_dirs, fake), "compare_platforms",
                   {"products": ["PT Analyzer", "PT Prep Station", "PT Bead Box"],
                    "start_year": 2024, "end_year": 2024})
    assert r.is_error
    assert f"'PT Prep Station': {not_included('Sample Prep instrument')}" in text(r)
    assert f"'PT Bead Box': {not_included('Bead reader')}" in text(r)
    assert "not yet checked" not in text(r)
    assert fake.requests == 0


async def test_compare_two_instruments_still_works(typed_dirs):
    r = await call(make_deps(typed_dirs), "compare_platforms",
                   {"products": ["PT Analyzer", "PT Analyzer Spaced"],
                    "start_year": 2024, "end_year": 2024})
    assert not r.is_error, text(r)


# ---- C. get_adoption_evidence -----------------------------------------------------------

@pytest.mark.parametrize("sample_id,ptype", [
    ("PT_Prep_Station_strict_seed1", "Sample Prep instrument"),
    ("PT_Bead_Box_strict_seed1", "Bead reader"),
])
async def test_evidence_refuses_not_instrument(typed_dirs, sample_id, ptype):
    fake = Fake()
    r = await call(make_deps(typed_dirs, fake), "get_adoption_evidence",
                   {"sample_id": sample_id})
    assert r.is_error
    assert not_included(ptype) in text(r)
    assert "not yet checked" not in text(r)
    assert fake.requests == 0


async def test_evidence_instrument_row_still_served(typed_dirs):
    r = await call(make_deps(typed_dirs), "get_adoption_evidence",
                   {"sample_id": "PT_Analyzer_strict_seed1"})
    assert not r.is_error, text(r)

