"""The bundled sample Registry (data/registry_sample.csv) carries "Product Type" (Part 3).

Product Type is the last column, as in the real export: "you fill in" on the instruction
row, "Instrument" on the 5 data rows. Price evidence therefore runs on sample rows; the
sample has no Aurora CS row, so Aurora's price evidence has no sibling to exclude.
Behaviour without the column is tested on a temporary copy with the column removed
(sample_without_product_type).
"""

from __future__ import annotations

import csv

import pytest

from instrument_adoption.registry import COL_PRODUCT_TYPE, load_registry

from .conftest import SAMPLE_CSV, FakeUSAspending, detail_body, search_row
from .test_readme import README
from .test_registry import HEADERS

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def sample_without_product_type(path):
    """A copy of the sample Registry with the "Product Type" column removed (if present)."""
    with SAMPLE_CSV.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    if COL_PRODUCT_TYPE in rows[0]:
        i = rows[0].index(COL_PRODUCT_TYPE)
        rows = [r[:i] + r[i + 1:] for r in rows]
    with path.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(rows)
    return path


def raw_rows():
    with SAMPLE_CSV.open(newline="", encoding="utf-8-sig") as fh:
        return list(csv.reader(fh))


# ---- A. the file ------------------------------------------------------------------------

def test_sample_header_is_counting_headers_then_product_type_last():
    header = raw_rows()[0]
    assert header == HEADERS + [COL_PRODUCT_TYPE]


def test_sample_product_type_cells():
    rows = raw_rows()
    assert rows[1][-1] == "you fill in"
    assert [r[-1] for r in rows[2:]] == ["Instrument"] * 5
    assert all(len(r) == len(rows[0]) for r in rows)


def test_sample_keeps_crlf_line_endings():
    data = SAMPLE_CSV.read_bytes()
    assert data.count(b"\r\n") == data.count(b"\n") == 7


def test_sample_loads_with_product_type_and_no_warnings():
    for include in (False, True):
        load = load_registry(SAMPLE_CSV, include_not_ready=include)
        assert load.has_product_type is True
        assert [p.product_type for p in load.products] == ["Instrument"] * 5
        assert load.warnings == []
        assert load.info.label == "sample Registry (registry_sample.csv): 5 rows, 5 Ready"


# ---- B. the no-column copy --------------------------------------------------------------

def test_copy_without_column_has_no_product_type(tmp_path):
    load = load_registry(sample_without_product_type(tmp_path / "no_type.csv"))
    assert load.has_product_type is False
    assert [p.name for p in load.products] == [p.name for p in load_registry(SAMPLE_CSV).products]


# ---- price evidence on the sample -------------------------------------------------------

async def test_price_evidence_runs_on_sample_aurora_without_siblings(tmp_path):
    from .test_price_tool import call, make_deps, text
    cs_row = search_row("CS-1", "CYTEK AURORA CS 4 LASER CELL SORTER")
    aurora_row = search_row("AUR-1", "CYTEK AURORA 5 LASER FLOW CYTOMETER")
    fake = FakeUSAspending(
        {"Cytek Aurora": {"contracts": [aurora_row, cs_row]}},
        {r["generated_internal_id"]: detail_body(r["generated_internal_id"], 300000.0)
         for r in (aurora_row, cs_row)})
    deps, _ = make_deps(tmp_path, registry=SAMPLE_CSV, fake=fake)
    r = await call(deps, {"product": "Aurora"})
    assert not r.is_error, text(r)
    out = r.structured_content
    assert out["names_status"] == "names checked" and out["product_type"] == "Instrument"
    assert out["siblings"] == []
    c = out["contracts"]
    assert c["excluded"]["sibling_model"]["count"] == 0
    assert "CS-1" in [rec["award_id"] for rec in c["records"]]   # not excluded as a sibling


# ---- C. README --------------------------------------------------------------------------

def test_readme_says_sample_has_product_type_and_no_aurora_cs_row():
    flat = " ".join(README.split())
    assert "refuses every row" not in flat
    assert "refuses every price call" not in flat
    assert "(such as the 5-row sample)" not in flat
    assert "no Aurora CS row" in flat
    assert "cannot exclude Aurora CS awards as siblings" in flat
