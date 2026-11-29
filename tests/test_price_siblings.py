"""Siblings come from the Registry: another row whose name or variant contains this
row's term as whole words."""

import pytest

from instrument_adoption.registry import Product
from price_evidence.siblings import find_siblings, siblings_named
from price_evidence import textmatch
from price_evidence.textmatch import phrase_in

from .conftest import price_products

PRODUCTS = price_products()
ROW = {p.row_number: p for p in PRODUCTS}


def rows_of(sibs):
    return sorted({s.row for s in sibs})


def test_cytoflex_siblings():
    assert rows_of(find_siblings(ROW[55], PRODUCTS)) == [56, 57, 58, 59, 60]


def test_aurora_siblings():
    assert rows_of(find_siblings(ROW[3], PRODUCTS)) == [4, 84]


def test_borealis_has_none():
    assert find_siblings(ROW[5], PRODUCTS) == []


def test_a5_sibling_is_a5_se():
    assert rows_of(find_siblings(ROW[40], PRODUCTS)) == [41]


def test_northern_lights_sibling_through_hyphen():
    assert rows_of(find_siblings(ROW[6], PRODUCTS)) == [85]


def test_s_is_not_a_sibling_of_srt():
    assert find_siblings(ROW[56], PRODUCTS) == []


def test_module_row_counts_as_sibling_and_says_its_type():
    mosaic = [s for s in find_siblings(ROW[55], PRODUCTS) if s.row == 59]
    assert mosaic and all(s.product_type == "Module" for s in mosaic)
    assert all(s.name == "CytoFlex mosaic Spectral Detection Module" for s in mosaic)


def test_siblings_named_in_a_description():
    sibs = find_siblings(ROW[3], PRODUCTS)
    assert rows_of(siblings_named("6-MOS SVC CYTEK AURORA-CS 5-LASER", sibs)) == [4]
    assert siblings_named("CYTEK AURORA 5 LASER FLOW CYTOMETER", sibs) == []
    assert rows_of(siblings_named("CYTEK AURORA EVO SPECTRAL ANALYZER", sibs)) == [84]


def test_letter_digit_join_names_a_sibling():
    # 75N93024P00630: "CS5" is CS + 5 lasers
    sibs = find_siblings(ROW[3], PRODUCTS)
    d = "PRORATED (9-MONTH) SERVICE AGREEMENT FOR CYTEK AURORA CS5-LASER INSTRUMENT SYSTEM"
    assert rows_of(siblings_named(d, sibs)) == [4]


def test_full_letter_digit_split_is_only_inside_siblings_named():
    # phrase_in keeps "cs5" whole; the own-name re-check (phrase_in_digits) only lets a
    # term ending in a letter run on into digits, it does not split "A5SE" or "ID7000S".
    assert phrase_in("Cytek Aurora CS", "CYTEK AURORA CS5-LASER") is False
    assert textmatch.phrase_in_digits("Cytek Aurora CS", "CYTEK AURORA CS5-LASER") is True
    assert textmatch.phrase_in_digits("FACSymphony A5", "FACSYMPHONY A5SE") is False


@pytest.mark.parametrize("desc", [
    "CYTEK AURORA CYTOMETER SYSTEM ANNUAL SERVICE",                       # 75N93021P00892
    "CYTEK AURORA CYTOMETRY SYSTEM//S/A CORRECTED COMPLETION AND ULTIMATE COMPLETION DATE "
    "IV&V FY19 Q4//",                                                     # HU000119PT088
])
def test_words_with_the_initials_c_s_are_not_aurora_cs(desc):
    assert siblings_named(desc, find_siblings(ROW[3], PRODUCTS)) == []


def test_identical_term_in_two_rows_is_not_a_sibling_term():
    a = Product(name="Twin A", company="X", variants=("Twin",), row_number=1)
    b = Product(name="Twin B", company="X", variants=("Twin",), row_number=2)
    sibs = find_siblings(a, [a, b])
    assert [s.term for s in sibs] == ["Twin B"]  # "Twin" itself is shared, not a sibling
