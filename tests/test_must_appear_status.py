"""excluded.must_appear_missing says whether the must-appear check was applied (decided 7 Dec).

status is "applied" only when at least one record reached the check (the row is
Ambiguous = Y with a filled "Must appear with" cell); only then is must_appear_with listed.
Otherwise one of three "not applied: ..." strings; the row-level reason (not ambiguous, no
term listed) wins over "no record reached this check". Where the excluded block is absent
it stays absent. count and award_ids are unchanged, and so are counts, classes and kept
records (the invariance test pins them on the code before the change).

Also the wording that replaces the sheet's "Ambiguous = Y" in terms_not_sent[].why and in
the all-bare rejection reason, the same with the publisher set or unset.

The Ambiguous = N row with a filled cell is row 84 (Aurora Evo, "Cytek") of
conftest.price_products (in memory) and, for the tool, a separate Registry written here;
no shared fixture that feeds a golden gets a row.
"""

from __future__ import annotations

import json

import httpx
import pytest

from instrument_adoption.registry import Product, load_registry
from lstools_common.cache import Cache
from price_evidence.evidence import price_evidence
from price_evidence.usaspending import USAspending

from . import test_price_tool as price_t
from .conftest import FakeClock, FakeUSAspending, detail_body, make_http, search_row
from .test_price_evidence import NOW, PRODUCTS, TODAY, details_for, run
from .test_publisher import publisher
from .test_registry import HEADERS, write_csv

APPLIED = "applied"
NOT_AMBIGUOUS = "not applied: the name is not ambiguous"
NO_TERM = "not applied: no must-appear term is listed for this ambiguous name"
NO_RECORD = "not applied: no record reached this check"
WHY_BARE = ("ambiguous name: the product name and one-word variants are not searched on "
            "their own")
ALL_BARE = ("rejected (local check): no term to search; every name of this product is an "
            "ambiguous name, which is not searched on its own")
GROUPS = ("contracts", "grants")

# Ambiguous = Y with an empty "Must appear with" cell (not in conftest.price_products).
HALO = Product(name="Halo", company="Co", variants=("Halo Flow",), ambiguous=True,
               row_number=98, product_type="Instrument", as_of_date="2026-10-15")


def must(out: dict, group: str) -> dict:
    return out[group]["excluded"]["must_appear_missing"]


def run_product(product: Product, awards: dict, details=None) -> dict:
    fake = FakeUSAspending(awards, details)
    f = USAspending(make_http(fake, FakeClock(), max_retries=0), Cache(None),
                    clock=lambda: NOW)
    out = price_evidence(product, [*PRODUCTS, product], f, today=TODAY)
    json.dumps(out)
    return out


def strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in (k, *strings(v))]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return []


# ---- 1. Ambiguous = N with a filled cell: not applied, no must_appear_with --------------

E1 = search_row("E1", "AURORA EVO SPECTRAL FLOW CYTOMETER")   # no "Cytek"
E2 = search_row("E2", "CYTEK AURORA EVO 5L")
EVO = {"Aurora Evo": {"contracts": [E1, E2]}}


def test_not_ambiguous_with_filled_cell_is_not_applied():
    assert PRODUCTS[[p.row_number for p in PRODUCTS].index(84)].must_appear_with == ("Cytek",)
    out, _ = run(84, EVO, details_for([E1, E2]))
    assert [r["award_id"] for r in out["contracts"]["records"]] == ["E1", "E2"]  # E1 kept
    for g in GROUPS:
        assert must(out, g) == {"status": NOT_AMBIGUOUS, "count": 0, "award_ids": []}, g


# ---- 2. applied: at least one record reached the check ----------------------------------

def test_applied_when_a_record_is_excluded():
    b1 = search_row("B1", "BOREALIS CYTOMETER PURCHASE")
    b2 = search_row("B2", "CYTEK BOREALIS CYTOMETER")
    out, _ = run(5, {"Borealis Cytometer": {"contracts": [b1]},
                     "Cytek Borealis": {"contracts": [b2]}}, details_for([b1, b2]))
    assert must(out, "contracts") == {"status": APPLIED, "count": 1, "award_ids": ["B1"],
                                      "must_appear_with": ["Cytek"]}


def test_applied_when_a_record_reaches_the_check_and_is_kept():
    a1 = search_row("A1", "CYTEK AURORA 5 LASER FLOW CYTOMETER")
    out, _ = run(3, {"Cytek Aurora": {"contracts": [a1]}}, details_for([a1]))
    assert must(out, "contracts") == {"status": APPLIED, "count": 0, "award_ids": [],
                                      "must_appear_with": ["Cytek"]}
    assert must(out, "grants") == {"status": NO_RECORD, "count": 0, "award_ids": []}


# ---- 3. Ambiguous = N with an empty cell ------------------------------------------------

@pytest.mark.parametrize("row,term,desc", [
    (40, "FACSymphony A5", "BD FACSYMPHONY A5 CELL ANALYZER"),
    (55, "CytoFLEX", "BECKMAN CYTOFLEX FLOW CYTOMETER")])
def test_not_ambiguous_with_empty_cell_is_not_applied(row, term, desc):
    rec = search_row("R1", desc)
    out, _ = run(row, {term: {"contracts": [rec]}}, details_for([rec]))
    assert out["contracts"]["kept"] == 1
    for g in GROUPS:
        assert must(out, g) == {"status": NOT_AMBIGUOUS, "count": 0, "award_ids": []}, g


# ---- 4. Ambiguous = Y with an empty cell ------------------------------------------------

def test_ambiguous_with_empty_cell_is_not_applied():
    rec = search_row("H1", "HALO FLOW CYTOMETER")
    out = run_product(HALO, {"Halo Flow": {"contracts": [rec]}}, details_for([rec]))
    assert out["terms_searched"] == ["Halo Flow"] and out["contracts"]["kept"] == 1
    for g in GROUPS:
        assert must(out, g) == {"status": NO_TERM, "count": 0, "award_ids": []}, g


# ---- zero records reached the check (row is Ambiguous = Y, cell filled) ------------------

def test_nothing_found_is_no_record_reached():
    out, _ = run(3, {})
    for g in GROUPS:
        assert out[g]["status"] == "nothing_found"
        assert must(out, g) == {"status": NO_RECORD, "count": 0, "award_ids": []}, g


def test_all_prefix_only_is_no_record_reached():
    p1 = search_row("P1", "CYTEK AURORAS FOR THE LAB")
    out, _ = run(3, {"Cytek Aurora": {"contracts": [p1]}})
    c = out["contracts"]
    assert c["status"] == "found" and c["excluded"]["prefix_only"]["award_ids"] == ["P1"]
    assert must(out, "contracts") == {"status": NO_RECORD, "count": 0, "award_ids": []}


def test_only_rows_without_an_award_id_is_no_record_reached():
    no_id = {**search_row("N1", "CYTEK AURORA 5 LASER"), "generated_internal_id": None}
    out, _ = run(3, {"Cytek Aurora": {"contracts": [no_id]}})
    c = out["contracts"]
    assert c["status"] == "found" and c["rows_without_id"] == 1 and c["complete"] is False
    assert must(out, "contracts") == {"status": NO_RECORD, "count": 0, "award_ids": []}


@pytest.mark.parametrize("product,status", [("evo", NOT_AMBIGUOUS), ("halo", NO_TERM)])
def test_row_level_reason_wins_over_no_record_reached(product, status):
    out = run(84, {})[0] if product == "evo" else run_product(HALO, {})
    for g in GROUPS:
        assert out[g]["status"] == "nothing_found"
        assert must(out, g) == {"status": status, "count": 0, "award_ids": []}, g


# ---- the excluded block stays absent where it is absent today -----------------------------

def _fail(code):
    return lambda r, b: (httpx.Response(code, json={"detail": "x"})
                         if r.url.path.endswith("_count/") else None)


@pytest.mark.parametrize("case", ["unavailable", "rejected", "over the page cap", "all bare"])
def test_excluded_block_stays_absent(case):
    a1 = search_row("A1", "CYTEK AURORA 5 LASER")
    if case == "unavailable":
        out, _ = run(3, {"Cytek Aurora": {"contracts": [a1]}}, override=_fail(500))
        groups = GROUPS
    elif case == "rejected":
        out, _ = run(3, {"Cytek Aurora": {"contracts": [a1]}}, override=_fail(400))
        groups = GROUPS
    elif case == "over the page cap":
        big = [search_row(f"B{i}", "CYTEK AURORA 5") for i in range(1001)]
        out, _ = run(3, {"Cytek Aurora": {"contracts": big}})
        groups = ("contracts",)
    else:
        out, _ = run(7, {})
        groups = GROUPS
    for g in groups:
        assert "excluded" not in out[g], (case, g)


# ---- 5. the loader keeps the cell whatever the Ambiguous value (the fix is in output) -----

def test_loader_keeps_must_appear_with_for_a_row_not_ambiguous(tmp_path):
    reg = write_csv(tmp_path / "registry.csv", [
        {"Platform / product name": "Aurora Evo", "Company (owner today)": "Cytek Biosciences",
         "Name variant 1": "Cytek Aurora Evo", "Ambiguous name? (Y/N)": "N",
         "Must appear with (for ambiguous names)": '"Cytek"',
         "Ready for server 1? - formula": "Y"}])
    (p,) = load_registry(reg).products
    assert (p.ambiguous, p.must_appear_with) == (False, ("Cytek",))


# ---- 6. invariance: kept records, classes and exclusions (pinned on the unchanged code) --

def _c(aid, desc):
    return search_row(aid, desc)


def _g(aid, desc):
    return search_row(aid, desc, grant=True)


INVARIANCE_AWARDS = {
    3: {"Cytek Aurora": {
        "contracts": [_c("A1", "CYTEK AURORA 5 LASER FLOW CYTOMETER"),
                      _c("A2", "CYTEK AURORAS FOR THE LAB"),
                      _c("A3", "6-MOS SVC CYTEK AURORA-CS 5-LASER"),
                      _c("A4", "SERVICE CONTRACT CYTEK AURORA"),
                      _c("A5", "CYTEK AURORA 4 LASER AND ID7000 SPECTRAL ANALYZER")],
        "grants": [_g("G1", "CYTEK AURORA SPECTRAL FLOW CYTOMETER - PROJECT SUMMARY WE REQUEST"),
                   _g("G2", "FULL SPECTRUM FLOW CYTOMETER - WE REQUEST A CYTEK AURORA")]}},
    4: {"Cytek Aurora CS": {"contracts": [_c("C1", "CYTEK AURORA CS 5L CELL SORTER"),
                                          _c("C2", "CYTEK AURORA CS5-LASER SORTER SERVICE")]},
        "Cytek Aurora Cell Sorter": {"contracts": [_c("C3", "CYTEK AURORA CELL SORTERS")]}},
    5: {"Borealis Cytometer": {"contracts": [_c("B1", "BOREALIS CYTOMETER PURCHASE")]},
        "Cytek Borealis": {"contracts": [_c("B2", "CYTEK BOREALIS CYTOMETER")]}},
    6: {"Cytek Northern Lights": {"contracts": [
        _c("N1", "CYTEK NORTHERN LIGHTS FLOW CYTOMETER"),
        _c("N2", "CYTEK NORTHERN LIGHTS-CLC ANALYZER")]}},
    40: {"FACSymphony A5": {"contracts": [_c("F1", "BD FACSYMPHONY A5 CELL ANALYZER"),
                                          _c("F2", "BD FACSYMPHONY A5 SE ANALYZER"),
                                          _c("F3", "FACSYMPHONY A50 PARTS")]},
         "Symphony A5": {"contracts": [_c("F4", "SYMPHONY A5 SERVICE AGREEMENT")]}},
    55: {"CytoFLEX": {"contracts": [_c("X1", "BECKMAN CYTOFLEX FLOW CYTOMETER"),
                                    _c("X2", "CYTOFLEX LX UPGRADE"),
                                    _c("X3", "CYTOFLEX S FLOW CYTOMETER")],
                      "grants": [_g("XG1", "CYTOFLEX FOR CORE - THE CYTOFLEX WILL")]}},
    84: {"Aurora Evo": {"contracts": [_c("E1", "AURORA EVO SPECTRAL FLOW CYTOMETER"),
                                      _c("E2", "CYTEK AURORA EVO 5L")]}},
}
CLASS_ORDER = ("instrument only", "bundled", "service", "accessory / consumable", "unclear")
NONE_EXCLUDED = {"sibling_model": (0, []), "prefix_only": (0, []),
                 "must_appear_missing": (0, []), "named_in_abstract_only": (0, [])}
EMPTY = ([], (0, 0, 0, 0, 0), NONE_EXCLUDED)


def _ex(**kw):
    return {**NONE_EXCLUDED, **kw}


# (row, group): (kept award IDs, kept_by_class in CLASS_ORDER, excluded (count, award_ids))
INVARIANCE = {
    (3, "contracts"): (["A1", "A4", "A5"], (1, 1, 1, 0, 0),
                       _ex(sibling_model=(1, ["A3"]), prefix_only=(1, ["A2"]))),
    (3, "grants"): (["G1"], (1, 0, 0, 0, 0), _ex(named_in_abstract_only=(1, ["G2"]))),
    (4, "contracts"): (["C1", "C2"], (1, 0, 1, 0, 0), _ex(prefix_only=(1, ["C3"]))),
    (4, "grants"): EMPTY,
    (5, "contracts"): (["B2"], (1, 0, 0, 0, 0), _ex(must_appear_missing=(1, ["B1"]))),
    (5, "grants"): EMPTY,
    (6, "contracts"): (["N1"], (1, 0, 0, 0, 0), _ex(sibling_model=(1, ["N2"]))),
    (6, "grants"): EMPTY,
    (40, "contracts"): (["F1", "F4"], (1, 0, 1, 0, 0),
                        _ex(sibling_model=(1, ["F2"]), prefix_only=(1, ["F3"]))),
    (40, "grants"): EMPTY,
    (55, "contracts"): (["X1"], (1, 0, 0, 0, 0), _ex(sibling_model=(2, ["X2", "X3"]))),
    (55, "grants"): (["XG1"], (0, 0, 0, 0, 1), NONE_EXCLUDED),
    (84, "contracts"): (["E1", "E2"], (2, 0, 0, 0, 0), NONE_EXCLUDED),
    (84, "grants"): EMPTY,
}


def _invariance_out(row):
    awards = INVARIANCE_AWARDS[row]
    rows = [r for groups in awards.values() for lst in groups.values() for r in lst]
    return run(row, awards, details_for(rows))[0]


@pytest.mark.parametrize("row", sorted(INVARIANCE_AWARDS))
def test_kept_classes_and_exclusions_unchanged(row):
    out = _invariance_out(row)
    for g in GROUPS:
        kept, by_class, excluded = INVARIANCE[(row, g)]
        grp = out[g]
        assert [r["award_id"] for r in grp["records"]] == kept, (row, g)
        assert grp["kept"] == len(kept)
        assert tuple(grp["kept_by_class"][c] for c in CLASS_ORDER) == by_class, (row, g)
        assert {k: (v["count"], v["award_ids"]) for k, v in grp["excluded"].items()} == \
            excluded, (row, g)


# status for the same records: applied where a record reached the check
INVARIANCE_STATUS = {
    (3, "contracts"): APPLIED, (3, "grants"): APPLIED,       # G2 reaches it (abstract later)
    (4, "contracts"): APPLIED, (4, "grants"): NO_RECORD,
    (5, "contracts"): APPLIED, (5, "grants"): NO_RECORD,
    (6, "contracts"): APPLIED, (6, "grants"): NO_RECORD,     # N2 reaches it (sibling later)
    **{(r, g): NOT_AMBIGUOUS for r in (40, 55, 84) for g in GROUPS},
}


@pytest.mark.parametrize("row", sorted(INVARIANCE_AWARDS))
def test_status_for_the_invariance_records(row):
    out = _invariance_out(row)
    for g in GROUPS:
        m = must(out, g)
        assert m["status"] == INVARIANCE_STATUS[(row, g)], (row, g)
        assert ("must_appear_with" in m) == (m["status"] == APPLIED), (row, g)


# ---- 7. wording: no "Ambiguous = Y" (the sheet's column wording) ---------------------------

def test_bare_name_why_wording():
    assert run(3, {})[0]["terms_not_sent"] == [{"term": "Aurora", "why": WHY_BARE}]
    # a product name of two words is bare too: "only multi-word terms" was false for it
    assert run(6, {})[0]["terms_not_sent"] == [{"term": "Northern Lights", "why": WHY_BARE}]


def test_all_bare_reason_wording():
    out, _ = run(7, {})
    assert out["terms_not_sent"] == [{"term": "Solo", "why": WHY_BARE}]
    for g in GROUPS:
        assert out[g]["status"] == "rejected" and out[g]["reason"] == ALL_BARE


@pytest.mark.parametrize("row", [3, 6, 7])
def test_no_sheet_wording_in_core_output(row):
    out, _ = run(row, {})
    assert not [s for s in strings(out) if "Ambiguous = Y" in s], row


# ---- 8. through the tool, publisher unset and set, separate Registry -----------------------

@pytest.fixture
def anyio_backend():
    return "asyncio"


def _tool_registry(tmp_path):
    y = {"Ready for server 1? - formula": "Y", "Product Type": "Instrument", "Checked by": "SP"}
    cytek = {"Must appear with (for ambiguous names)": '"Cytek"'}
    return write_csv(tmp_path / "evo.csv", [
        {"Platform / product name": "Aurora", "Company (owner today)": "Cytek Biosciences",
         "Name variant 1": "Cytek Aurora", "Ambiguous name? (Y/N)": "Y", **cytek, **y},
        {"Platform / product name": "Aurora Evo", "Company (owner today)": "Cytek Biosciences",
         "Name variant 1": "Cytek Aurora Evo", "Ambiguous name? (Y/N)": "N", **cytek, **y},
        {"Platform / product name": "CytoFLEX", "Company (owner today)": "Beckman Coulter",
         "Ambiguous name? (Y/N)": "N", **y},
        {"Platform / product name": "Solo", "Company (owner today)": "Solo Inc",
         "Ambiguous name? (Y/N)": "Y",
         "Must appear with (for ambiguous names)": '"Solo Inc"', **y},
    ], headers=HEADERS + ["Product Type"])


def _tool_deps(tmp_path, public):
    a1 = search_row("A1", "CYTEK AURORA 5 LASER FLOW CYTOMETER")
    c1 = search_row("C1", "BECKMAN CYTOFLEX FLOW CYTOMETER")
    fake = FakeUSAspending(
        {"Cytek Aurora": {"contracts": [a1]}, "Aurora Evo": {"contracts": [E1, E2]},
         "CytoFLEX": {"contracts": [c1]}},
        {r["generated_internal_id"]: detail_body(r["generated_internal_id"], 250000.0)
         for r in (a1, E1, E2, c1)})
    deps, _ = price_t.make_deps(tmp_path, registry=_tool_registry(tmp_path), fake=fake)
    return publisher(deps) if public else deps


TOOL_STATUS = {  # (contracts, grants)
    "Aurora": (APPLIED, NO_RECORD),
    "Aurora Evo": (NOT_AMBIGUOUS, NOT_AMBIGUOUS),
    "CytoFLEX": (NOT_AMBIGUOUS, NOT_AMBIGUOUS),
}


@pytest.mark.anyio
@pytest.mark.parametrize("public", [False, True], ids=["unset", "publisher set"])
@pytest.mark.parametrize("name", sorted(TOOL_STATUS))
async def test_tool_must_appear_status(tmp_path, public, name):
    out = (await price_t.call(_tool_deps(tmp_path, public), {"product": name})
           ).structured_content
    for g, status in zip(GROUPS, TOOL_STATUS[name]):
        m = out[g]["excluded"]["must_appear_missing"]
        assert m["status"] == status, (name, g)
        if status == APPLIED:
            assert m["must_appear_with"] == ["Cytek"], (name, g)   # kept with the publisher set
        else:
            assert "must_appear_with" not in m, (name, g)
    if name == "Aurora Evo":
        assert [r["award_id"] for r in out["contracts"]["records"]] == ["E1", "E2"]


@pytest.mark.anyio
@pytest.mark.parametrize("public", [False, True], ids=["unset", "publisher set"])
@pytest.mark.parametrize("name", ["Aurora", "Solo"])
async def test_tool_wording_same_with_publisher_set_or_unset(tmp_path, public, name):
    out = (await price_t.call(_tool_deps(tmp_path, public), {"product": name})
           ).structured_content
    assert out["terms_not_sent"] == [{"term": name, "why": WHY_BARE}]
    if name == "Solo":
        assert [out[g]["reason"] for g in GROUPS] == [ALL_BARE, ALL_BARE]
    assert not [s for s in strings(out) if "Ambiguous = Y" in s]


@pytest.mark.parametrize("text", [APPLIED, NOT_AMBIGUOUS, NO_TERM, NO_RECORD, WHY_BARE,
                                  ALL_BARE])
def test_new_wording_has_no_canary_words(text):
    """With the publisher set the canary forbids Registry, row and Ready in any output."""
    from .test_publisher_hide import CAPITAL_READY, REGISTRY_WORD, ROW_WORD
    assert not (REGISTRY_WORD.search(text) or ROW_WORD.search(text)
                or CAPITAL_READY.search(text)), text


def test_halo_is_not_in_the_shared_products():
    """HALO is built here only; conftest.price_products (and so no golden) is unchanged."""
    assert "Halo" not in {p.name for p in PRODUCTS}
