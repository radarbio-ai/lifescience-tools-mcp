"""Fix B: with the publisher contactable (name and contact set), no Registry details reach
the user. Offline.

Hidden: the Registry block (file, is_sample, product and Ready row counts, label), every
row number (lookup matches and product, family members / member_of / basis, price
registry_row, siblings, sibling labels, class reasons), Checked-by initials and As-of dates,
and Registry warnings (logged to stderr instead). The words "row"/"rows" never appear, in
text or key names; "Registry" (any case) only in the tool name lookup_registry_product.
Status codes: not_in_list, several_matches. Shown instead: "names checked by <name>" when
the row's Checked by cell is filled. Kept: queries (templates and per-cell with detail), the
evidence query, price terms_searched, matches[].ready.
With the publisher unset or name only, output is unchanged (the golden files).
"""

from __future__ import annotations

import csv
import dataclasses
import json
import logging
import re
from pathlib import Path

import pytest
from mcp import Client

from adoption_mcp.server import build_server
from instrument_adoption import settings

from . import test_price_tool as price_t
from .company_fakes import DESCRIPTION_PUBLIC as COMPANY_DESCRIPTION_PUBLIC
from .company_fakes import TITLE as COMPANY_TITLE
from .conftest import FakeUSAspending, detail_body, search_row
from .test_mcp_server import (  # noqa: F401 (env_dirs: fixture)
    call,
    env_dirs,
    make_deps,
    registry_rows,
    save_sample_json,
    text,
    write_verdicts,
)
from .test_product_type import typed_dirs  # noqa: F401 (fixture)
from .test_publisher import C, NAME, NOT_IN, NOT_YET, PUBLIC_SERVER_TEXT, msg, publisher
from .test_publisher_relay import RELAY
from .test_registry import HEADERS, write_csv

ROOT = Path(__file__).resolve().parent.parent
CHECKED = f"names checked by {NAME}"
PLIST = f"{NAME}'s product list"
CHECKED_LIST = f"{NAME}'s checked product list"

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ---- fixtures -----------------------------------------------------------------------------

@pytest.fixture
def fam_dirs(env_dirs):
    """The server tests' Registry plus CytoFLEX S (CytoFLEX is its family row)."""
    reg = env_dirs[0]
    write_csv(reg, registry_rows() + [
        {"Platform / product name": "CytoFLEX S", "Company (owner today)": "Beckman Coulter",
         "Launch year": "2017", "Ready for server 1? - formula": "Y"}])
    return env_dirs


def no_id_grant() -> dict:
    """A search result without generated_internal_id (counted, never listed)."""
    return {k: v for k, v in search_row("NOID1", "CYTEK AURORA 3 LASER").items()
            if k != "generated_internal_id"}


def price_deps(tmp_path, registry=None, grants=()):
    """The price tests' Registry plus Aurora CS (a sibling; Ready, Checked by empty); the
    "Cytek Aurora" contracts name the sibling (excluded) and ID7000 (bundled); grants: the
    "Cytek Aurora" grant results."""
    reg = registry or write_csv(tmp_path / "price.csv", price_t.rows() + [
        {"Platform / product name": "Aurora CS", "Company (owner today)": "Cytek Biosciences",
         "Name variant 1": "Cytek Aurora CS", "Ambiguous name? (Y/N)": "Y",
         "Must appear with (for ambiguous names)": '"Cytek"',
         "Ready for server 1? - formula": "Y", "Product Type": "Instrument"}],
        headers=price_t.WITH_TYPE)
    sib = search_row("SIB1", "CYTEK AURORA CS 5L CELL SORTER")
    oth = search_row("OTH1", "CYTEK AURORA 4 LASER AND ID7000 SPECTRAL ANALYZER")
    fake = FakeUSAspending(
        {"Cytek Aurora": {"contracts": [price_t.AURORA_ROW, sib, oth], "grants": list(grants)},
         "Cytek Aurora CS": {"contracts": [sib]}},
        {price_t.AURORA_GID: detail_body(price_t.AURORA_GID, 247248.34),
         oth["generated_internal_id"]: detail_body(oth["generated_internal_id"], 300000.0),
         sib["generated_internal_id"]: detail_body(sib["generated_internal_id"], 400000.0)})
    deps, _ = price_t.make_deps(tmp_path, registry=reg, fake=fake)
    return publisher(deps)


async def out_of(deps, tool, args):
    r = await call(deps, tool, args)
    assert not r.is_error, text(r)
    return r.structured_content


# ---- 5. lookup ----------------------------------------------------------------------------

async def test_lookup_ready_hides_registry_details(env_dirs):
    out = await out_of(publisher(make_deps(env_dirs)), "lookup_registry_product",
                       {"name": "Aurora"})
    assert "registry" not in out and "registry_warnings" not in out
    assert out["status"] == "ready"
    assert out["message"] == f"'Aurora' is in {CHECKED_LIST}."
    assert out["matches"] == [{"name": "Aurora", "matched_on": "name", "ready": True}]
    p = out["product"]
    for key in ("registry_row", "checked_by", "as_of_date"):
        assert key not in p, key
    assert p["checked"] == CHECKED                      # Checked by "SP" is filled


@pytest.mark.parametrize("name", ["Aurora", "CytoFLEX"])   # Ambiguous = Y and N
async def test_lookup_hides_ambiguous_and_must_appear_with(env_dirs, name):
    keys = ("ambiguous", "must_appear_with")
    base = make_deps(env_dirs)
    hidden = (await out_of(publisher(base), "lookup_registry_product",
                           {"name": name}))["product"]
    assert [k for k in keys if k in hidden] == [], hidden
    for deps in (base, publisher(base, contact=None)):          # unset, name only
        shown = (await out_of(deps, "lookup_registry_product", {"name": name}))["product"]
        assert all(k in shown for k in keys), shown


async def test_lookup_ready_with_empty_checked_by_has_no_attribution(env_dirs):
    out = await out_of(publisher(make_deps(env_dirs)), "lookup_registry_product",
                       {"name": "CytoFLEX"})
    assert "checked" not in out["product"] and "checked_by" not in out["product"]


@pytest.mark.parametrize("typed", ["Cytek® Aurora", "Cytek™ Aurora", "CYTEK  AURORA"])
async def test_lookup_ignores_tm_r_symbols_case_and_spaces(env_dirs, typed):
    """What the lookup description promises: case and TM/R symbols ignored."""
    out = await out_of(publisher(make_deps(env_dirs)), "lookup_registry_product",
                       {"name": typed})
    assert out["status"] == "ready" and out["product"]["name"] == "Aurora"


@pytest.mark.parametrize("name,status", [("Smruti", "not_in_list"),
                                         ("ID7000", "not_yet_checked")])
async def test_lookup_status_codes_and_matches_without_rows(env_dirs, name, status):
    out = await out_of(publisher(make_deps(env_dirs)), "lookup_registry_product",
                       {"name": name})
    assert out["status"] == status
    assert all("row" not in m for m in out["matches"])
    if name == "ID7000":
        assert out["matches"] == [{"name": "ID7000", "matched_on": "name", "ready": False}]


async def test_lookup_not_included_matches_without_rows(typed_dirs):
    out = await out_of(publisher(make_deps(typed_dirs)), "lookup_registry_product",
                       {"name": "PT Add-on Module"})
    assert out["status"] == "not_included"
    assert out["matches"] == [{"name": "PT Add-on Module", "matched_on": "name",
                               "ready": True, "product_type": "Module"}]


async def test_lookup_several_matches(env_dirs):
    out = await out_of(publisher(make_deps(env_dirs)), "lookup_registry_product",
                       {"name": "Twin"})
    assert out["status"] == "several_matches"
    assert out["message"] == (f"'Twin' matches more than one product in {PLIST} "
                              "(Twin A, Twin B). Give the full name.")
    assert [m["name"] for m in out["matches"]] == ["Twin A", "Twin B"]
    assert all(set(m) == {"name", "matched_on", "ready"} for m in out["matches"])


# ---- 6. families --------------------------------------------------------------------------

FAMILY_NOTE = ('Some CytoFLEX S papers are also counted here: "CytoFLEX" also matches '
               '"CytoFLEX S". CytoFLEX S is also counted on its own; never add the two.')
MEMBER_NOTE = ('Some CytoFLEX S papers are also counted in CytoFLEX: "CytoFLEX" also matches '
               '"CytoFLEX S". Never add the two.')
BASIS = [{"family_name": "CytoFLEX", "member_name": "CytoFLEX S",
          "family_term": "CytoFLEX", "member_term": "CytoFLEX S"}]


async def test_family_fields_and_notes_without_rows(fam_dirs):
    deps = publisher(make_deps(fam_dirs))
    look = await out_of(deps, "lookup_registry_product", {"name": "CytoFLEX"})
    fam = {"members": [{"name": "CytoFLEX S"}], "member_of": [], "basis": BASIS}
    assert look["product"]["family"] == fam
    assert look["product"]["notes"] == [FAMILY_NOTE]
    yr = {"start_year": 2024, "end_year": 2024}
    fam_count = await out_of(deps, "count_platform_adoption", {"product": "CytoFLEX", **yr})
    assert fam_count["family"] == fam and FAMILY_NOTE in fam_count["notes"]
    mem_count = await out_of(deps, "count_platform_adoption", {"product": "CytoFLEX S", **yr})
    assert mem_count["family"] == {"members": [], "member_of": [{"name": "CytoFLEX"}],
                                   "basis": BASIS}
    assert MEMBER_NOTE in mem_count["notes"]
    cmp = await out_of(deps, "compare_platforms", {"products": ["CytoFLEX", "CytoFLEX S"], **yr})
    assert cmp["notes"] == ["Some CytoFLEX S papers are also counted in CytoFLEX; never add "
                            "the CytoFLEX and CytoFLEX S counts."]


async def test_aurora_hand_written_notes_without_rows_or_registry(env_dirs):
    deps = publisher(make_deps(env_dirs))
    yr = {"start_year": 2024, "end_year": 2024}
    aurora = await out_of(deps, "count_platform_adoption", {"product": "Aurora", **yr})
    assert aurora["notes"][:2] == [
        'Counts include Aurora CS papers ("Cytek Aurora" also matches "Cytek Aurora CS"). '
        "Aurora CS is also counted on its own; never add the two.",
        'Counts include Aurora Evo papers ("Cytek Aurora" also matches "Cytek Aurora Evo"). '
        "Aurora Evo is also counted on its own; never add the two."]
    cs = await out_of(deps, "count_platform_adoption", {"product": "Aurora CS", **yr})
    assert cs["notes"][0] == ('Aurora CS papers are also counted in the Aurora family '
                              '("Aurora family (incl. CS, Evo)"); never add the two.')
    cmp = await out_of(deps, "compare_platforms", {"products": ["Aurora", "Aurora CS"], **yr})
    assert cmp["notes"] == ["Aurora family (incl. CS, Evo) already includes Aurora CS papers; "
                            "never add the Aurora and Aurora CS counts."]


# ---- count / compare provenance -----------------------------------------------------------

async def test_count_and_compare_drop_registry_block(env_dirs):
    deps = publisher(make_deps(env_dirs))
    yr = {"start_year": 2024, "end_year": 2024}
    count = await out_of(deps, "count_platform_adoption", {"product": "Aurora", **yr})
    assert "registry" not in count and count["checked"] == CHECKED
    cs = await out_of(deps, "count_platform_adoption", {"product": "Aurora CS", **yr})
    assert "registry" not in cs and "checked" not in cs    # Checked by empty
    cmp = await out_of(deps, "compare_platforms", {"products": ["Aurora", "Aurora CS"], **yr})
    assert ["registry" in p for p in cmp["products"]] == [False, False]
    assert [p.get("checked") for p in cmp["products"]] == [CHECKED, None]


# ---- 7. price -----------------------------------------------------------------------------

async def test_price_hides_rows_and_registry(tmp_path):
    deps = price_deps(tmp_path)
    out = (await price_t.call(deps, {"product": "Aurora"})).structured_content
    assert "registry" not in out and "registry_row" not in out
    assert out["names_status"] == CHECKED                      # Ready, Checked by "SP"
    assert out["siblings"] == [{"name": "Aurora CS", "product_type": "Instrument"}]
    c = out["contracts"]
    assert c["excluded"]["sibling_model"]["siblings"] == ["Aurora CS"]
    reasons = [r["class_reasons"] for r in c["records"]]
    assert ["another listed product named: ID7000"] in reasons
    for g in ("contracts", "grants"):
        assert "rows_without_id" not in out[g] and out[g]["records_without_id"] == 0


async def test_price_names_status_attribution(tmp_path):
    deps = price_deps(tmp_path)
    not_ready = (await price_t.call(deps, {"product": "ID7000"})).structured_content
    assert not_ready["names_status"] == "names not yet checked"
    empty = (await price_t.call(deps, {"product": "Aurora CS"})).structured_content
    assert empty["names_status"] == "names checked"            # Ready, Checked by empty


async def test_price_records_without_id_reason_says_records(tmp_path):
    deps = price_deps(tmp_path, grants=[no_id_grant()])
    out = (await price_t.call(deps, {"product": "Aurora"})).structured_content
    g = out["grants"]
    assert g["records_without_id"] == 1
    assert "record(s) without generated_internal_id not listed" in g["incomplete_reason"]
    assert "row" not in json.dumps(g)


async def test_price_without_product_type_column(env_dirs, tmp_path):
    deps = price_deps(tmp_path, registry=env_dirs[0])
    r = await price_t.call(deps, {"product": "Aurora"})
    assert r.is_error and msg(r) == (f"{PLIST} cannot show which products are instruments, so "
                                     "no price evidence is given.")
    assert C not in msg(r) and RELAY not in msg(r)


# ---- 8. several matches, dupes, evidence errors -------------------------------------------

SEVERAL = f"'Twin' matches more than one product in {PLIST} (Twin A, Twin B)"


async def test_several_matches_refusals(env_dirs, tmp_path):
    deps = publisher(make_deps(env_dirs))
    r = await call(deps, "count_platform_adoption", {"product": "Twin"})
    assert r.is_error and msg(r) == f"{SEVERAL}, so it is not counted. Give the full name."
    r = await call(deps, "compare_platforms", {"products": ["Twin", "Aurora"]})
    assert r.is_error and msg(r) == f"{SEVERAL}, so it is not counted. Give the full name."
    r = await call(deps, "compare_platforms", {"products": ["Twin", "Nope", "ID7000"]})
    assert msg(r) == (f"{SEVERAL}, so it is not counted. Give the full name. "
                      f"'Nope' {NOT_IN}, so it is not counted. "
                      f"'ID7000' {NOT_YET}, so it is not counted. {C} {RELAY}")
    save_sample_json(env_dirs[1], "Twin_strict_seed1", "Twin", "strict", 1, ["t1"])
    r = await call(deps, "get_adoption_evidence", {"sample_id": "Twin_strict_seed1"})
    assert r.is_error and msg(r) == (f"saved sample 'Twin_strict_seed1': {SEVERAL}, so this "
                                     "sample's sentences cannot be searched.")
    r = await price_t.call(price_deps(tmp_path), {"product": "Twin"})
    assert r.is_error and msg(r) == (f"{SEVERAL}, so no price evidence is given. "
                                     "Give the full name.")


async def test_same_product_twice(env_dirs):
    r = await call(publisher(make_deps(env_dirs)), "compare_platforms",
                   {"products": ["Aurora", "Cytek Aurora"]})
    assert r.is_error and msg(r) == "the same product was asked for twice: ['Aurora']"


async def test_evidence_unknown_sample_lists_no_ids(env_dirs):
    r = await call(publisher(make_deps(env_dirs)), "get_adoption_evidence",
                   {"sample_id": "nope"})
    assert r.is_error and msg(r) == ("no saved sample with ID 'nope'; take the sample ID from "
                                     "the lookup or count result for that product.")


# ---- 9. Registry warnings go to stderr, not output ----------------------------------------

async def test_registry_warnings_logged_not_returned(typed_dirs, tmp_path, caplog):
    deps = publisher(make_deps(typed_dirs))
    with caplog.at_level(logging.WARNING):
        look = await out_of(deps, "lookup_registry_product", {"name": "PT Analyzer"})
        count = await out_of(deps, "count_platform_adoption",
                             {"product": "PT Analyzer", "start_year": 2024, "end_year": 2024})
        pdeps = price_deps(tmp_path, registry=typed_dirs[0])
        price = (await price_t.call(pdeps, {"product": "PT Analyzer"})).structured_content
    assert "registry_warnings" not in look
    for out in (count, price):
        assert not [n for n in out["notes"] if "Ready = Y" in n or n.startswith("Registry:")]
    logged = [r.getMessage() for r in caplog.records]
    assert any("row 5 (PT Prep Station): Ready = Y" in m for m in logged), logged


# ---- 10. queries are kept -----------------------------------------------------------------

async def test_queries_kept_unchanged(env_dirs, tmp_path):
    args = {"product": "Aurora", "start_year": 2024, "end_year": 2024, "detail": True}
    plain = await out_of(make_deps(env_dirs), "count_platform_adoption", args)
    pub = await out_of(publisher(make_deps(env_dirs)), "count_platform_adoption", args)
    assert pub["queries"] == plain["queries"]
    for y_pub, y_plain in zip(pub["years"], plain["years"]):
        for k in ("strict", "broad", "baseline"):
            assert y_pub[k]["query"] == y_plain[k]["query"]
        cov = "papers_whose_full_text_europe_pmc_holds"
        assert y_pub["coverage"][cov]["query"] == y_plain["coverage"][cov]["query"]
    ev = {"sample_id": "Aurora_strict_seed1_2026-11-23", "limit": 1}
    assert ((await out_of(publisher(make_deps(env_dirs)), "get_adoption_evidence", ev))["query"]
            == (await out_of(make_deps(env_dirs), "get_adoption_evidence", ev))["query"])
    pdeps = price_deps(tmp_path)
    pub_p = (await price_t.call(pdeps, {"product": "Aurora"})).structured_content
    plain_p = (await price_t.call(dataclasses.replace(pdeps, publisher_name=None,
                                                      publisher_contact=None),
                                  {"product": "Aurora"})).structured_content
    assert pub_p["terms_searched"] == plain_p["terms_searched"] == ["Cytek Aurora"]


# ---- 9 (decision). tools/list and instructions --------------------------------------------

SAMPLE_NAMES = {r["Platform / product name"] for r in
                csv.DictReader((ROOT / "data" / "registry_sample.csv").open(encoding="utf-8"))}
PRODUCT_FIELD = ("Instrument model name or name variant, e.g. \"Aurora\" or \"ID7000\". "
                 f"Must match an entry in {PLIST} exactly (case ignored).")
SAMPLE_ID_FIELD = "Saved sample ID, as listed in a lookup or count result."
DESCRIPTIONS = {
    "lookup_registry_product": (
        f"Finds a product in {PLIST} by exact name or name variant (case and TM/R symbols "
        "ignored; no partial or reordered names). Status: 'ready' (names checked; the "
        "product is returned), 'not_in_list', 'not_yet_checked' (listed, names not yet "
        "checked), 'not_included' (listed, but not an instrument) or 'several_matches' "
        "(every matching product is listed; none is chosen)."),
    "count_platform_adoption": (
        f"Counts, per year, papers whose Methods section names a product from {CHECKED_LIST} "
        "(STRICT and BROAD, side by side) and a technology baseline, with coverage (papers "
        "whose full text Europe PMC holds), the queries, method version, fetch times and "
        "hand-check accuracy. Counts not fetched within the time limit are returned as "
        "unavailable."),
    "get_adoption_evidence": (
        "Shows the papers of a saved sample by its ID: links, and the sentence naming the "
        "product from Europe PMC's full text or 'quote unavailable' with the reason. Pages "
        "through the sample with offset and limit."),
    "compare_platforms": (
        f"Shows 2 to 4 products from {CHECKED_LIST} side by side, in the order given, each "
        "with its own per-year counts, method, coverage, labels and hand-check accuracy. No "
        "totals or ranking. \"products\" is a JSON list of names, e.g. [\"Aurora\", "
        "\"CytoFLEX\"]."),
    "get_price_evidence": (
        "Lists USAspending.gov contract and grant awards (FY2019 to now, by date signed) whose "
        f"description names an instrument in {PLIST}: link, signed date, recipient, agency, "
        "the description quoted exactly, an automatic class (instrument only / bundled / "
        "service / accessory / consumable / unclear), laser configuration when stated, flags, "
        "and the award total (total obligation) for non-service records. Award totals are not "
        "prices; nothing is summed, averaged or ranked. Sibling models are excluded and "
        "counted. Lists not fetched within the time limit are unavailable, never 0."),
    "get_company_reported_results": COMPANY_DESCRIPTION_PUBLIC,
}
TITLES = {
    "lookup_registry_product": f"Look up a product in {PLIST}",
    "count_platform_adoption": "Count platform adoption per year",
    "get_adoption_evidence": "Show a saved hand-check sample",
    "compare_platforms": "Compare platforms side by side",
    "get_price_evidence": "Show USAspending award records for an instrument",
    "get_company_reported_results": COMPANY_TITLE,
}


async def test_tools_list_reworded_when_contactable(env_dirs):
    async with Client(build_server(publisher(make_deps(env_dirs)))) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        instructions = c.instructions
    assert set(tools) == set(DESCRIPTIONS)                       # names unchanged
    assert {n: t.description for n, t in tools.items()} == DESCRIPTIONS
    assert {n: t.title for n, t in tools.items()} == TITLES
    for n in ("lookup_registry_product", "count_platform_adoption", "get_price_evidence"):
        field = "name" if n == "lookup_registry_product" else "product"
        assert tools[n].input_schema["properties"][field]["description"] == PRODUCT_FIELD
    products = tools["compare_platforms"].input_schema["properties"]["products"]
    assert products["description"] == (f"JSON list of 2 to 4 product names from {CHECKED_LIST}, "
                                       "e.g. [\"Aurora\", \"CytoFLEX\"]")
    assert products["items"]["description"] == PRODUCT_FIELD
    sample_id = tools["get_adoption_evidence"].input_schema["properties"]["sample_id"]
    assert sample_id["description"] == SAMPLE_ID_FIELD
    assert instructions.startswith(PUBLIC_SERVER_TEXT + " ")


async def test_tools_list_examples_exist_in_the_sample_registry(env_dirs):
    async with Client(build_server(publisher(make_deps(env_dirs)))) as c:
        listed = json.dumps([t.model_dump(by_alias=True) for t in (await c.list_tools()).tools])
    examples = set(re.findall(r'\[\\"([^\\]+)\\", \\"([^\\]+)\\"\]', listed))
    assert examples, "no example list found"
    for pair in examples:
        assert set(pair) <= SAMPLE_NAMES, pair
    field = set(re.findall(r'e\.g\. \\"([^\\]+)\\" or \\"([^\\]+)\\"', listed))
    assert field == {("Aurora", "ID7000")}
    assert {"Aurora", "ID7000"} <= SAMPLE_NAMES


# ---- 11. canary ---------------------------------------------------------------------------

CANARY_FILE = "CANARYREG_x.csv"
CANARY_NOTYPE = "CANARYREG_notype.csv"
INITIALS, AS_OF = "ZQXW", "1999-12-31"
ROW_WORD = re.compile(r"(?i)(?<![a-z])rows?(?![a-z])")    # "row", "rows", "row_x", "x_rows"
REGISTRY_WORD = re.compile(r"(?i)registry")
CAPITAL_READY = re.compile(r"\bReady\b")
ROW_OR_READY_COUNT = re.compile(r"(?i)\d+\s+(?:rows?|ready)\b")
HIDDEN_KEYS = {"registry", "registry_row", "row", "family_row", "member_row", "checked_by",
               "as_of_date", "is_sample", "product_rows", "ready_rows", "registry_warnings",
               "rows_without_id", "file"}
TOOL_NAME = "lookup_registry_product"
# What sampling.registry_provenance writes into a saved sample, with the canary values.
CANARY_PROVENANCE = {"file": CANARY_FILE, "is_sample": False, "product_rows": 12,
                     "ready_rows": 9, "label": f"{CANARY_FILE}: 12 rows, 9 Ready", "row": 3,
                     "checked_by": INITIALS, "as_of_date": AS_OF}


def _canary_rows():
    def row(name, ptype="Instrument", ready=True, checked=True, **extra):
        r = {"Platform / product name": name, "Company (owner today)": "Canary Co",
             "Launch year": "2015", "Product Type": ptype,
             "Ready for server 1? - formula": "Y" if ready else "N"}
        if checked:
            r.update({"Checked by": INITIALS, "As-of date": AS_OF})
        r.update(extra)
        return r
    cytek = {"Ambiguous name? (Y/N)": "Y", "Must appear with (for ambiguous names)": '"Cytek"'}
    return [
        row("Aurora", **{"Name variant 1": "Cytek Aurora", "Launch year": "2017", **cytek}),
        row("Aurora CS", **{"Name variant 1": "Cytek Aurora CS", "Launch year": "2021",
                            **cytek}),
        row("CytoFLEX"),
        row("CytoFLEX S", checked=False),
        row("ID7000", ready=False),
        row("Twin A", **{"Name variant 1": "Twin"}),
        row("Twin B", **{"Name variant 1": "Twin"}),
        row("Add-on Module", ptype="Module"),                      # Ready, not Instrument
        row("Reagent Kit", ptype="Consumable", ready=False),
        row("Mystery", ptype="Gadget", ready=False),               # unknown type warning
        row("Bad Year", **{"Launch year": "20x5"}),                # launch year warning
        row("Solo", **{"Ambiguous name? (Y/N)": "Y", "Name variant 1": "Solo Flow"}),
    ]


@pytest.fixture
def canary(tmp_path):
    headers = HEADERS + ["Product Type"]
    reg = write_csv(tmp_path / CANARY_FILE, _canary_rows(), headers=headers)
    notype = write_csv(tmp_path / CANARY_NOTYPE,
                       [{k: v for k, v in r.items() if k != "Product Type"}
                        for r in _canary_rows()])
    samples, verdicts = tmp_path / "samples", tmp_path / "verdicts"
    samples.mkdir()
    verdicts.mkdir()
    save_sample_json(samples, "Aurora_strict_seed1_2026-11-23", "Aurora", "strict", 1,
                     ["s1", "s2", "s3", "s4"], method="1.0", size=3616)
    save_sample_json(samples, "Aurora_broad_only_seed2_2026-11-23", "Aurora", "broad_only", 2,
                     ["b1", "b2", "s4"], size=1409, years=[2024])
    save_sample_json(samples, "CytoFLEX_strict_seed1_2026-11-23", "CytoFLEX", "strict", 1,
                     ["c1", "c2"])
    save_sample_json(samples, "ID7000_strict_seed1_2026-11-23", "ID7000", "strict", 1, ["i1"])
    save_sample_json(samples, "Ghost_strict_seed1", "Ghost", "strict", 1, ["g1"])
    save_sample_json(samples, "Twin_strict_seed1", "Twin", "strict", 1, ["t1"])
    save_sample_json(samples, "Reagent_Kit_strict_seed1", "Reagent Kit", "strict", 1, ["r1"])
    for path in samples.glob("*.json"):        # as saved by the sampler: with provenance
        rec = json.loads(path.read_text(encoding="utf-8"))
        rec["registry"] = CANARY_PROVENANCE
        path.write_text(json.dumps(rec), encoding="utf-8")
    write_verdicts(verdicts / "handcheck_aurora_verdicts_2026-11-23.csv",
                   [("s1", "Y"), ("s2", "y"), ("s3", "CS"), ("s4", "?")])
    write_verdicts(verdicts / "handcheck_aurora_seed2_verdicts_2026-11-24.csv",
                   [("b1", "y"), ("b2", "n"), ("s4", "Y")])
    write_verdicts(verdicts / "handcheck_cytoflex_verdicts_2026-11-25.csv",   # "CS": rejected
                   [("c1", "Y"), ("c2", "CS")])
    return reg, notype, samples, verdicts


def _canary_price_deps(tmp_path, registry):
    sib = search_row("SIB1", "CYTEK AURORA CS 5L CELL SORTER")
    oth = search_row("OTH1", "CYTEK AURORA 4 LASER AND ID7000 SPECTRAL ANALYZER")
    fake = FakeUSAspending(
        {"Cytek Aurora": {"contracts": [price_t.AURORA_ROW, sib, oth],
                          "grants": [no_id_grant()]}},
        {price_t.AURORA_GID: detail_body(price_t.AURORA_GID, 247248.34),
         oth["generated_internal_id"]: detail_body(oth["generated_internal_id"], 300000.0)})
    deps, _ = price_t.make_deps(tmp_path, registry=registry, fake=fake)
    return publisher(deps)


YR = {"start_year": 2024, "end_year": 2024}
CANARY_CASES = [
    *[("lookup_registry_product", {"name": n}) for n in (
        "Aurora", "Cytek Aurora", "aurora", "Aurora CS", "CytoFLEX", "CytoFLEX S", "ID7000",
        "Twin", "Nope", "Add-on Module", "Reagent Kit", "Solo", "Bad Year", " ")],
    *[("count_platform_adoption", {"product": n, **YR}) for n in (
        "Aurora", "Aurora CS", "CytoFLEX", "CytoFLEX S", "Solo", "Bad Year", "Twin", "ID7000",
        "Nope", "Add-on Module", "Reagent Kit")],
    ("count_platform_adoption", {"product": "Aurora", "detail": True, **YR}),
    ("count_platform_adoption", {"product": "Aurora", "start_year": 2030, "end_year": 2031}),
    ("compare_platforms", {"products": ["Aurora", "Aurora CS"], **YR}),
    ("compare_platforms", {"products": ["CytoFLEX", "CytoFLEX S"], **YR}),
    ("compare_platforms", {"products": ["Aurora", "Cytek Aurora"]}),
    ("compare_platforms", {"products": ["Twin", "Nope", "ID7000"]}),
    ("compare_platforms", {"products": ["Twin", "Aurora"]}),
    ("compare_platforms", {"products": ["Add-on Module", "Aurora"]}),
    *[("get_adoption_evidence", {"sample_id": s, "limit": 1}) for s in (
        "Aurora_strict_seed1_2026-11-23", "CytoFLEX_strict_seed1_2026-11-23",
        "ID7000_strict_seed1_2026-11-23", "Ghost_strict_seed1", "Twin_strict_seed1",
        "Reagent_Kit_strict_seed1", "nope")],
    *[("get_price_evidence", {"product": n}) for n in (
        "Aurora", "Aurora CS", "ID7000", "Twin", "Nope", "Reagent Kit", "Add-on Module")],
    ("get_price_evidence:notype", {"product": "Aurora"}),
]


def _leaks(blob: str, keys: list[str]) -> list[str]:
    found = []
    scrubbed = blob.replace(TOOL_NAME, "")
    for label, hit in (("file", "CANARYREG" in blob), ("initials", INITIALS in blob),
                       ("as-of date", AS_OF in blob),
                       ("Registry", bool(REGISTRY_WORD.search(scrubbed))),
                       ("row", bool(ROW_WORD.search(scrubbed))),
                       ("row/Ready count", bool(ROW_OR_READY_COUNT.search(blob))),
                       ("Ready", bool(CAPITAL_READY.search(blob)))):
        if hit:
            found.append(label)
    bad_keys = sorted({k for k in keys if k in HIDDEN_KEYS or ROW_WORD.search(k)
                       or REGISTRY_WORD.search(k)})
    if bad_keys:
        found.append(f"keys {bad_keys}")
    return found


def _keys(value) -> list[str]:
    if isinstance(value, dict):
        return [*value, *(k for v in value.values() for k in _keys(v))]
    if isinstance(value, list):
        return [k for v in value for k in _keys(v)]
    return []


async def test_canary_no_registry_details_anywhere(canary, tmp_path):
    reg, notype, samples, verdicts = canary
    base = make_deps((reg, samples, verdicts))
    deps = publisher(base)
    leaks = {}
    for tool, args in CANARY_CASES:
        if tool == "get_price_evidence:notype":
            r = await price_t.call(_canary_price_deps(tmp_path / "pn", notype), args)
        elif tool == "get_price_evidence":
            r = await price_t.call(_canary_price_deps(tmp_path / "p", reg), args)
        else:
            r = await call(deps, tool, args)
        blob = text(r) + " " + json.dumps(r.structured_content, ensure_ascii=False)
        found = _leaks(blob, _keys(r.structured_content))
        if found:
            leaks[f"{tool} {json.dumps(args)}"] = (found, blob[:300])
    async with Client(build_server(deps)) as c:
        listed = [t.model_dump(by_alias=True) for t in (await c.list_tools()).tools]
        blob = json.dumps(listed, ensure_ascii=False) + " " + c.instructions
    found = _leaks(blob, [])
    if found:
        leaks["tools/list + instructions"] = (found, "")
    assert not leaks, json.dumps(leaks, indent=1)


def test_canary_fixture_really_holds_the_canaries(canary):
    """The canary only proves something if the values are in the Registry the tools read."""
    body = canary[0].read_text(encoding="utf-8")
    assert INITIALS in body and AS_OF in body and canary[0].name == CANARY_FILE
    from instrument_adoption.saved_samples import read_sample
    for path in canary[2].glob("*.json"):
        assert read_sample(path).registry == CANARY_PROVENANCE, path.name


@pytest.mark.parametrize("name", sorted(settings.PRODUCT_NOTES))
def test_public_product_notes_carry_no_canary_words(name):
    """Every hand-written note shown with the publisher contactable is free of the canary
    words (registry, row/rows, Ready, row or Ready counts)."""
    notes = settings.product_notes(name, public=True)
    for note in notes:
        found = [p.pattern for p in (REGISTRY_WORD, ROW_WORD, CAPITAL_READY, ROW_OR_READY_COUNT)
                 if p.search(note)]
        assert not found, f"{name}: {found}: {note}"


def test_public_borealis_note_differs_from_the_original_only_in_one_phrase():
    """Keeps the two Borealis notes in step when the note's facts are updated."""
    old, new = "are counted in the Aurora row", "are counted under Aurora"
    original = settings.PRODUCT_NOTES["Borealis"]
    assert all(n.count(old) == 1 for n in original), original
    assert settings.PUBLIC_PRODUCT_NOTES["Borealis"] == tuple(
        n.replace(old, new) for n in original)
