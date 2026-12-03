"""Product families derived from the Registry: a row whose name or variant is contained, as
whole words, in another row's name or variant counts that row's papers too. Instrument rows
only (when the Registry has a Product Type column). Aurora keeps its hand-written label and
notes; its output is pinned by tests/aurora_golden.json. Offline."""

from __future__ import annotations

import pytest

from instrument_adoption import settings
from instrument_adoption.families import (
    compare_notes,
    derive_families,
    family_dict,
    family_notes,
)
from instrument_adoption.registry import SAMPLE_REGISTRY, Product, load_registry
from instrument_adoption.settings import is_instrument_type
from price_evidence.siblings import find_siblings

from .conftest import price_products
from .test_mcp_server import call, env_dirs, make_deps  # noqa: F401 (env_dirs: fixture)
from .test_registry import write_csv

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def pairs(links):
    out: dict[int, list[int]] = {}
    for link in links:
        out.setdefault(link.family_row, []).append(link.member_row)
    return out


def instrument_rows(products):
    return [p for p in products if is_instrument_type(p.product_type)]


def x(row, name, *variants, ptype="Instrument"):
    return Product(name=name, company="X", variants=variants, row_number=row, product_type=ptype)


# ---- 1. derived from the Registry, Instrument rows only ------------------------------------

def test_families_from_the_price_fixture():
    links = derive_families(price_products(), product_types=True)
    assert pairs(links) == {3: [4, 84], 6: [85], 40: [41], 55: [56, 57, 58, 60]}


def test_basis_prefers_a_searched_term_and_the_shortest_member_name():
    links = {(l.family_row, l.member_row): l for l in
             derive_families(price_products(), product_types=True)}
    basis = {k: (l.family_term, l.member_term) for k, l in links.items()}
    assert basis[(3, 4)] == ("Cytek Aurora", "Cytek Aurora CS")     # not the bare "Aurora"
    assert basis[(3, 84)] == ("Cytek Aurora", "Cytek Aurora Evo")
    assert basis[(6, 85)] == ("Cytek Northern Lights", "Cytek Northern Lights-CLC")
    assert basis[(40, 41)] == ("Symphony A5", "Symphony A5 SE")
    assert basis[(55, 56)] == ("CytoFLEX", "CytoFLEX S")
    assert basis[(55, 60)] == ("CytoFLEX", "CytoFLEX SRT")


# ---- 2. same rule as price siblings --------------------------------------------------------

def test_parity_with_price_siblings_on_the_price_fixture():
    inst = instrument_rows(price_products())
    fams = pairs(derive_families(price_products(), product_types=True))
    for p in inst:
        assert fams.get(p.row_number, []) == sorted({s.row for s in find_siblings(p, inst)}), (
            p.name)


# ---- 3. non-Instrument rows --------------------------------------------------------------

def test_non_instrument_rows_are_never_in_a_family():
    links = derive_families(price_products(), product_types=True)
    rows = {r for l in links for r in (l.family_row, l.member_row)}
    assert 59 not in rows and 70 not in rows      # CytoFLEX mosaic (Module), Cytek Reagents


def test_non_instrument_family_row_is_left_out():
    products = [x(1, "Foo", ptype="Module"), x(2, "Foo Pro")]
    assert derive_families(products, product_types=True) == []


# ---- 4. Registry without a Product Type column -------------------------------------------

def test_without_product_type_column_every_row_is_eligible():
    products = [x(1, "Foo", ptype=""), x(2, "Foo Pro", ptype="")]
    assert pairs(derive_families(products, product_types=False)) == {1: [2]}
    assert derive_families(products, product_types=True) == []


# ---- 5. shared term: the only known difference from price siblings ------------------------

def test_shared_term_makes_no_family_unlike_price_siblings():
    # Twin A and Twin B both have the variant "Twin", which is inside "Twin A" and "Twin B".
    # Price siblings see each as the other's sibling; a term both rows contain cannot make
    # one of them the family row, so there is no family.
    a = x(1, "Twin A", "Twin")
    b = x(2, "Twin B", "Twin")
    assert [s.row for s in find_siblings(a, [a, b])] == [2]
    assert derive_families([a, b], product_types=True) == []


# ---- 6. several families, nesting: listed, never merged ----------------------------------

def test_no_row_in_two_families_and_no_nesting_on_the_fixture():
    links = derive_families(price_products(), product_types=True)
    members = [l.member_row for l in links]
    assert len(members) == len(set(members))
    assert not set(members) & {l.family_row for l in links}


def test_a_row_in_two_families_is_listed_under_both():
    products = [x(1, "Foo"), x(2, "Bar"), x(3, "Foo Bar")]
    links = derive_families(products, product_types=True)
    assert pairs(links) == {1: [3], 2: [3]}
    assert family_dict(3, links)["member_of"] == [{"row": 1, "name": "Foo"},
                                                  {"row": 2, "name": "Bar"}]


def test_nested_families_are_listed_as_they_are():
    products = [x(1, "Foo"), x(2, "Foo X"), x(3, "Foo X Y")]
    links = derive_families(products, product_types=True)
    assert pairs(links) == {1: [2, 3], 2: [3]}
    assert family_dict(2, links)["members"] == [{"row": 3, "name": "Foo X Y"}]
    assert family_dict(2, links)["member_of"] == [{"row": 1, "name": "Foo"}]


# ---- shape and wording -------------------------------------------------------------------

CYTOFLEX = "CytoFlex Flow Cytometer"
MEMBERS = [(56, "CytoFlex S Flow Cytometer", "CytoFLEX S"),
           (57, "CytoFlex LX Flow Cytometer", "CytoFLEX LX"),
           (58, "CytoFlex nano Flow Cytometer", "CytoFLEX nano"),
           (60, "CytoFlex SRT Benchtop Cell Sorter", "CytoFLEX SRT")]
CYTOFLEX_FAMILY = {
    "members": [{"row": r, "name": n} for r, n, _ in MEMBERS],
    "member_of": [],
    "basis": [{"family_row": 55, "member_row": r, "family_term": "CytoFLEX", "member_term": t}
              for r, _, t in MEMBERS],
}
CYTOFLEX_NOTES = [f"Some {n} papers are also counted here: \"CytoFLEX\" also matches \"{t}\". "
                  f"{n} has its own Registry row (row {r}); never add the two."
                  for r, n, t in MEMBERS]
S_NOTE = (f"Some CytoFlex S Flow Cytometer papers are also counted in the {CYTOFLEX} row "
          "(row 55): \"CytoFLEX\" also matches \"CytoFLEX S\". Never add the two.")
BOREALIS_NOTE = (
    "BROAD for Borealis also matches papers that write 'Cytek Aurora Borealis', a name some labs "
    "use for the Cytek Aurora; those are Aurora papers and are counted in the Aurora row. Checked "
    "by hand on 2 Dec 2026: 2 of the BROAD papers from 2024 (before Borealis launched in 2026) "
    "were read, and both were Aurora papers. BROAD papers from 2025 and 2026 were not checked.")
COMPARE_NOTE = (f"Some CytoFlex S Flow Cytometer papers are also counted in {CYTOFLEX}; never "
                f"add the {CYTOFLEX} and CytoFlex S Flow Cytometer rows.")


def test_family_dict_shape():
    links = derive_families(price_products(), product_types=True)
    assert family_dict(55, links) == CYTOFLEX_FAMILY
    assert family_dict(56, links) == {
        "members": [], "member_of": [{"row": 55, "name": CYTOFLEX}],
        "basis": [CYTOFLEX_FAMILY["basis"][0]]}
    assert family_dict(5, links) is None           # Borealis: no family


def test_note_wording():
    products = price_products()
    row = {p.row_number: p for p in products}
    links = derive_families(products, product_types=True)
    assert family_notes(row[55], links) == CYTOFLEX_NOTES
    assert family_notes(row[56], links) == [S_NOTE]
    assert family_notes(row[5], links) == []
    assert compare_notes([row[55], row[56]], links) == [COMPARE_NOTE]
    assert compare_notes([row[56], row[57]], links) == []


def test_aurora_rows_get_no_derived_notes():
    products = price_products()
    row = {p.row_number: p for p in products}
    links = derive_families(products, product_types=True)
    for r in (3, 4, 84):
        assert family_notes(row[r], links) == []
    assert compare_notes([row[3], row[4]], links) == []      # the hand-written note covers it


# ---- 7. the tools, on a Registry with the fixture's rows at their real row numbers -------

def family_registry(tmp_path):
    from .test_registry import HEADERS
    by_row = {p.row_number: p for p in price_products()}
    rows = []
    for n in range(3, max(by_row) + 1):            # spreadsheet row 3 = first data row
        p = by_row.get(n)
        if p is None:
            rows.append({})                         # blank line: skipped, still numbered
            continue
        rows.append({
            "Platform / product name": p.name, "Company (owner today)": p.company,
            **{f"Name variant {i}": v for i, v in enumerate(p.variants, start=1)},
            "Ambiguous name? (Y/N)": "Y" if p.ambiguous else "N",
            "Must appear with (for ambiguous names)": " OR ".join(f'"{m}"'
                                                                  for m in p.must_appear_with),
            "Launch year": "2015", "Checked by": "SP", "As-of date": "2026-11-30",
            "Ready for server 1? - formula": "Y" if is_instrument_type(p.product_type) else "N",
            "Product Type": p.product_type,
        })
    reg = write_csv(tmp_path / "families.csv", rows, headers=HEADERS + ["Product Type"])
    (tmp_path / "samples").mkdir()
    (tmp_path / "verdicts").mkdir()
    return reg, tmp_path / "samples", tmp_path / "verdicts"


def test_family_registry_rows_are_at_their_real_numbers(tmp_path):
    load = load_registry(family_registry(tmp_path)[0], include_not_ready=True)
    assert {p.row_number for p in load.products} == {p.row_number for p in price_products()}


async def test_lookup_family_row(tmp_path):
    out = (await call(make_deps(family_registry(tmp_path)), "lookup_registry_product",
                      {"name": "CytoFLEX"})).structured_content
    assert out["product"]["family"] == CYTOFLEX_FAMILY
    assert out["product"]["notes"] == CYTOFLEX_NOTES
    assert out["product"]["label"] == CYTOFLEX


async def test_lookup_member_row(tmp_path):
    out = (await call(make_deps(family_registry(tmp_path)), "lookup_registry_product",
                      {"name": "CytoFLEX S"})).structured_content
    assert out["product"]["family"]["member_of"] == [{"row": 55, "name": CYTOFLEX}]
    assert out["product"]["notes"] == [S_NOTE]


async def test_lookup_no_family(tmp_path):
    out = (await call(make_deps(family_registry(tmp_path)), "lookup_registry_product",
                      {"name": "Borealis"})).structured_content
    assert out["product"]["family"] is None
    assert out["product"]["notes"] == [BOREALIS_NOTE]


async def test_count_family_row_and_member(tmp_path):
    deps = make_deps(family_registry(tmp_path))
    fam = (await call(deps, "count_platform_adoption",
                      {"product": "CytoFLEX", "start_year": 2024, "end_year": 2024})
           ).structured_content
    assert fam["family"] == CYTOFLEX_FAMILY
    assert fam["notes"][:4] == CYTOFLEX_NOTES
    mem = (await call(deps, "count_platform_adoption",
                      {"product": "CytoFLEX S", "start_year": 2024, "end_year": 2024})
           ).structured_content
    assert mem["notes"][0] == S_NOTE


async def test_compare_derived_note(tmp_path):
    out = (await call(make_deps(family_registry(tmp_path)), "compare_platforms",
                      {"products": ["CytoFLEX", "CytoFLEX S", "CytoFLEX LX"],
                       "start_year": 2024, "end_year": 2024})).structured_content
    lx = ("Some CytoFlex LX Flow Cytometer papers are also counted in CytoFlex Flow Cytometer; "
          "never add the CytoFlex Flow Cytometer and CytoFlex LX Flow Cytometer rows.")
    assert out["notes"] == [COMPARE_NOTE, lx]          # no S/LX note: neither is the other's family
    assert [p["family"] is not None for p in out["products"]] == [True, True, True]


# ---- 8. Aurora: hand-written label and notes, family from the Registry --------------------

async def test_aurora_family_is_row_3_to_rows_4_and_84(tmp_path):
    deps = make_deps(family_registry(tmp_path))
    out = (await call(deps, "lookup_registry_product", {"name": "Aurora"})).structured_content
    fam = out["product"]["family"]
    assert fam["members"] == [{"row": 4, "name": "Aurora CS"}, {"row": 84, "name": "Aurora Evo"}]
    assert fam["member_of"] == []
    assert [(b["family_row"], b["member_row"]) for b in fam["basis"]] == [(3, 4), (3, 84)]
    assert out["product"]["notes"] == list(settings.PRODUCT_NOTES["Aurora"])
    assert out["product"]["label"] == "Aurora family (incl. CS, Evo)"
    for name in ("Aurora CS", "Aurora Evo"):
        m = (await call(deps, "lookup_registry_product", {"name": name})).structured_content
        assert m["product"]["family"]["member_of"] == [{"row": 3, "name": "Aurora"}]
        assert m["product"]["notes"] == list(settings.PRODUCT_NOTES[name])


async def test_aurora_compare_keeps_only_the_hand_written_note(tmp_path):
    out = (await call(make_deps(family_registry(tmp_path)), "compare_platforms",
                      {"products": ["Aurora", "Aurora Evo"], "start_year": 2024,
                       "end_year": 2024})).structured_content
    assert out["notes"] == ["Aurora family (incl. CS, Evo) already includes Aurora Evo papers; "
                            "never add the Aurora and Aurora Evo rows."]


async def test_twin_rows_have_no_family(env_dirs):
    out = (await call(make_deps(env_dirs), "lookup_registry_product",
                      {"name": "Twin A"})).structured_content
    assert out["product"]["family"] is None


# ---- Borealis: a hand-written note, no family ---------------------------------------------

def test_only_these_rows_have_hand_written_notes():
    assert set(settings.PRODUCT_NOTES) == {"Aurora", "Aurora CS", "Aurora Evo", "Borealis"}
    assert settings.PRODUCT_NOTES["Borealis"] == (BOREALIS_NOTE,)


async def test_borealis_note_in_lookup_by_variant(tmp_path):
    out = (await call(make_deps(family_registry(tmp_path)), "lookup_registry_product",
                      {"name": "Cytek Borealis"})).structured_content
    assert out["product"]["name"] == "Borealis"
    assert out["product"]["notes"] == [BOREALIS_NOTE]


async def test_borealis_note_comes_first_and_once_in_count(tmp_path):
    out = (await call(make_deps(family_registry(tmp_path)), "count_platform_adoption",
                      {"product": "Borealis", "start_year": 2024, "end_year": 2024})
           ).structured_content
    assert out["notes"][0] == BOREALIS_NOTE and out["notes"].count(BOREALIS_NOTE) == 1


async def test_borealis_note_stays_with_borealis_in_compare(tmp_path):
    out = (await call(make_deps(family_registry(tmp_path)), "compare_platforms",
                      {"products": ["Aurora", "Borealis"], "start_year": 2024,
                       "end_year": 2024})).structured_content
    aurora, borealis = out["products"]
    assert borealis["notes"][0] == BOREALIS_NOTE
    assert aurora["notes"][:2] == list(settings.PRODUCT_NOTES["Aurora"])
    assert not any("Borealis" in n for n in aurora["notes"])
    assert out["notes"] == []


def test_readme_says_the_borealis_note_is_keyed_by_the_row_name():
    from .test_readme import README
    text = " ".join(README.split())
    assert 'keyed by the row name "Borealis"' in text and "renaming the row switches it off" in text


# ---- 9. the sample Registry -------------------------------------------------------------

async def test_sample_registry_has_no_families_but_keeps_aurora_notes(tmp_path):
    load = load_registry(SAMPLE_REGISTRY, include_not_ready=True)
    assert derive_families(load.products, product_types=load.has_product_type) == []
    (tmp_path / "s").mkdir()
    (tmp_path / "v").mkdir()
    out = (await call(make_deps((SAMPLE_REGISTRY, tmp_path / "s", tmp_path / "v")),
                      "lookup_registry_product", {"name": "Aurora"})).structured_content
    assert out["product"]["family"] is None
    assert out["product"]["notes"] == list(settings.PRODUCT_NOTES["Aurora"])


# ---- 10. normalize and phrase_in moved, price code sees the same functions ---------------

def test_textmatch_reuses_the_moved_functions():
    from instrument_adoption import names
    from price_evidence import textmatch
    assert textmatch.normalize is names.normalize
    assert textmatch.phrase_in is names.phrase_in


# ---- README -----------------------------------------------------------------------------

def test_readme_lists_not_included_and_describes_families():
    from .test_readme import README
    line = next(l for l in README.splitlines() if l.startswith("| `lookup_registry_product`"))
    assert "in Registry, not included" in line
    assert "`family`" in README and "are also counted here" in README
