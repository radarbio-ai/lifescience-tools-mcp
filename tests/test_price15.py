"""price 1.5: word-list fixes to the price classifier.

Part 1: 42 real USAspending contract descriptions (judged 2026-12-08,
tests/price15_descriptions.json) are run through price_evidence, the path the tool uses
(local checks, siblings, other Registry products, classify), one Registry row at a time.
Four accepted gaps come out "unclear" and are marked known_gap.

Part 2: one test (or one parametrized set) per decision 1-9.

Product context: conftest.price_products() (unchanged) plus the seven rows in
PRICE15_ROWS, built here only (row numbers made up). The two LSRFortessa rows copy the real
Registry's names and variants; the others are fixture rows. Nothing here reads the real
Registry or local/.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

import price_evidence.classify as classify_module
from instrument_adoption.lookup import lookup_product
from instrument_adoption.registry import Product, clean_text
from lstools_common.cache import Cache
from price_evidence import settings
from price_evidence.classify import classify
from price_evidence.evidence import plan_terms, price_evidence
from price_evidence.usaspending import USAspending

from .conftest import FakeClock, FakeUSAspending, detail_body, make_http, price_products, search_row

NOW = dt.datetime(2026, 12, 8, 10, 0, tzinfo=dt.timezone.utc)
TODAY = dt.date(2026, 12, 8)
FIXTURE = json.loads((Path(__file__).resolve().parent / "price15_descriptions.json")
                     .read_text("utf-8"))["rows"]
KNOWN_GAPS = ("75N93020P01376", "75D30119P04630", "75N93024P01005", "75N93020P00765")


def _row(row, name, *variants, company="Co"):
    """Cleaned as load_registry cleans cells (clean_text drops ™ and ®)."""
    return Product(name=clean_text(name), company=clean_text(company),
                   variants=tuple(clean_text(v) for v in variants), row_number=row,
                   product_type="Instrument", ready=True, checked_by="SMP",
                   as_of_date="2026-10-15")


WATERS = "Waters Biosciences (formerly BD Biosciences)"

# Fixture rows for the products of the 42 descriptions that price_products() lacks. The two
# LSRFortessa rows copy the real Registry's names, variants and Ambiguous = N (as given on
# 2026-12-08); row numbers are made up. X20 is a sibling of row 101. The other rows are
# fixture rows, not copied from the real Registry.
PRICE15_ROWS = [
    _row(101, "BD LSRFortessa™", "LSRFortessa", "BD Fortessa", "Fortessa",
         "LSR Fortessa Cytometer", company=WATERS),
    _row(107, "BD LSRFortessa™ X20", "LSRFortessa X-20", "Fortessa X20", "BD Fortessa X20",
         "LSRFortessa X20", company=WATERS),
    _row(102, "BD FACSAria III", "FACSAria III"),
    _row(103, "BD FACSLyric", "FACSLyric"),
    _row(104, "MA900", "Sony MA900"),
    _row(105, "SH800S Cell Sorter", "SH800S", "SH800"),
    _row(106, "NovoCyte", "Agilent NovoCyte"),
]
PRODUCTS = price_products() + PRICE15_ROWS


def product_named(name: str) -> Product:
    """The one row with this name or variant, resolved as the tool resolves it (Ready or
    not: price evidence searches both)."""
    r = lookup_product(name, PRODUCTS)
    assert len(r.matches) == 1, (name, r.status, r.matches)
    return next(p for p in PRODUCTS if p.row_number == r.matches[0]["row"])


def run_product(name: str, rows: list[dict]) -> dict:
    """price_evidence for one product, all rows returned as contracts under its first
    searched term (records are merged by ID, then re-checked against every searched term)."""
    product = product_named(name)
    searched, _, _ = plan_terms(product)
    srows = [search_row(r["award_id"], r["description"]) for r in rows]
    fake = FakeUSAspending({searched[0]: {"contracts": srows}},
                           {s["generated_internal_id"]: detail_body(s["generated_internal_id"],
                                                                    100000.0) for s in srows})
    f = USAspending(make_http(fake, FakeClock()), Cache(None), clock=lambda: NOW)
    return price_evidence(product, PRODUCTS, f, today=TODAY)


def classes_by_award() -> dict[str, dict]:
    """award_id -> kept record (class, reasons), for all 42, one run per product."""
    by_product: dict[str, list[dict]] = {}
    for r in FIXTURE:
        by_product.setdefault(r["product"], []).append(r)
    out: dict[str, dict] = {}
    for name, rows in by_product.items():
        c = run_product(name, rows)["contracts"]
        assert c["complete"], (name, c.get("incomplete_reason"))
        excluded = {k: v["award_ids"] for k, v in c["excluded"].items() if v["count"]}
        assert not excluded, (name, excluded)   # every row is kept, none excluded
        out.update({rec["award_id"]: rec for rec in c["records"]})
    return out


RESULTS: dict[str, dict] = {}


def result(award_id: str) -> dict:
    if not RESULTS:
        RESULTS.update(classes_by_award())
    return RESULTS[award_id]


# ---- Part 1: the 42 judged descriptions -------------------------------------------------

def test_fixture_shape():
    assert len(FIXTURE) == 42
    keys = {"award_id", "product", "group", "description", "expected_class", "known_gap"}
    assert all(set(r) == keys for r in FIXTURE)
    assert len({r["award_id"] for r in FIXTURE}) == 42
    assert tuple(r["award_id"] for r in FIXTURE if r["known_gap"]) == KNOWN_GAPS
    assert all(r["expected_class"] == "unclear" for r in FIXTURE if r["known_gap"])


@pytest.mark.parametrize(
    "row", FIXTURE,
    ids=[f"row{i}-{r['award_id']}" + ("-known-gap" if r["known_gap"] else "")
         for i, r in enumerate(FIXTURE, start=1)])
def test_judged_description_gets_its_class(row):
    rec = result(row["award_id"])
    assert rec["class"] == row["expected_class"], rec["class_reasons"]


def test_38_of_42_right_and_the_4_known_gaps_unclear():
    right = [r for r in FIXTURE if not r["known_gap"]
             and result(r["award_id"])["class"] == r["expected_class"]]
    gaps = {r["award_id"]: result(r["award_id"])["class"] for r in FIXTURE if r["known_gap"]}
    assert len(right) == 38
    assert gaps == dict.fromkeys(KNOWN_GAPS, "unclear")   # known gaps (rows 13, 14, 40, 41)


def test_row_42_catalogue_code_assurance_stays_instrument_only():
    rec = result("12305B22P0142")   # "A29001 ATTUNE NXT AFC BGVR-LASER ZG12SCATT AB ASSURANCE"
    assert rec["class"] == "instrument only"
    assert rec["class_reasons"] == ["instrument word: AFC"]


def test_method_version_is_price_1_5():
    assert settings.METHOD_VERSION == "price 1.5"


# ---- Part 2: decisions 1-9 (classify, as evidence.py calls it) -------------------------

ATTUNE = ("Attune NxT Flow Cytometer", "Attune NxT", "Attune AFC2")
FORTESSA = ("BD LSRFortessa", "LSRFortessa", "BD Fortessa", "Fortessa", "LSR Fortessa Cytometer")
ARIA = ("BD FACSAria III", "FACSAria III")
LYRIC = ("BD FACSLyric", "FACSLyric")
A5 = ("BD FACSymphony A5", "FACSymphony A5", "Symphony A5")
A5_SE = ("BD FACSymphony A5 SE", "FACSymphony A5 SE", "Symphony A5 SE", "FACSymphony A5-SE")
SH800 = ("SH800S Cell Sorter", "SH800S", "SH800")
MA900 = ("MA900", "Sony MA900")


def label(desc, own):
    return classify(desc, own_terms=own).label


# Decision 1: new service words; INSTALLATION is not one.
NEW_SERVICE_WORDS = ("ASSURANCE", "CROSSLAB", "SRV", "MAINTENANC", "INSPECTION",
                     "PRE-INSPECTION", "RECERTIFICATION", "RE-CERT", "UNINSTALL",
                     "RE-INSTALL", "REINSTALLATION", "COVERAGE")


@pytest.mark.parametrize("word", NEW_SERVICE_WORDS)
def test_d1_new_service_word(word):
    c = classify(f"{word} OF ATTUNE NXT FLOW CYTOMETER", own_terms=ATTUNE)
    assert c.label == "service", c.reasons
    assert c.reasons == (f"service word: {word}",)


def test_d1_installation_is_not_a_service_word():
    c = classify("ATTUNE NXT FLOW CYTOMETER WITH INSTALLATION", own_terms=ATTUNE)
    assert c.label == "bundled"
    assert c.reasons == ("with extras: INSTALLATION (instrument word: CYTOMETER)",)
    assert label("PROVIDE INSTALLATION OF ATTUNE NXT FLOW CYTOMETER", ATTUNE) == "bundled"


# Decision 2: ASSURANCE does not count after a leading catalogue code (A + 5 digits).
def test_d2_catalogue_code_first_assurance_does_not_count():
    c = classify("A29001 ATTUNE NXT AFC BGVR-LASER ZG12SCATT AB ASSURANCE", own_terms=ATTUNE)
    assert (c.label, c.reasons) == ("instrument only", ("instrument word: AFC",))


@pytest.mark.parametrize("desc", [
    "ATTUNE NXT AFC AB ASSURANCE",              # no code
    "A2900 ATTUNE NXT AFC AB ASSURANCE",        # 4 digits: not a catalogue code
    "ATTUNE NXT AFC A29001 AB ASSURANCE",       # the code is not at the start
])
def test_d2_assurance_counts_otherwise(desc):
    c = classify(desc, own_terms=ATTUNE)
    assert (c.label, c.reasons) == ("service", ("service word: ASSURANCE",))


def test_d2_code_suppresses_only_assurance():
    c = classify("A29001 ATTUNE NXT AFC SERVICE AGREEMENT", own_terms=ATTUNE)
    assert (c.label, c.reasons) == ("service", ("service word: SERVICE",))


# Decision 3: LASER / LASERS is an instrument word only straight after a digit.
@pytest.mark.parametrize("desc,word", [
    ("BD FACSARIA III 5 LASER", "LASER"),
    ("BD FACSARIA III 5-LASER", "LASER"),
    ("BD FACSARIA III 4 LASERS", "LASERS"),
])
def test_d3_laser_after_a_digit_is_an_instrument_word(desc, word):
    c = classify(desc, own_terms=ARIA)
    assert (c.label, c.reasons) == ("instrument only", (f"instrument word: {word}",))
    assert c.configuration is not None   # the laser configuration is still read


def test_d3_laser_without_a_digit_is_not_an_instrument_word():
    c = classify("LASER UPGRADE FOR GOVERNMENT OWNED BD FACSARIA III", own_terms=ARIA)
    assert (c.label, c.reasons) == ("accessory / consumable",
                                    ("accessory / consumable word: UPGRADE",))
    assert label("FORTESSA SPECIAL ORDER LASER OPTION", FORTESSA) == "unclear"


@pytest.mark.parametrize("text,word", [
    ("5 LASER", "LASER"), ("5-LASER", "LASER"), ("10 LASERS", "LASERS"),
    ("A5 LASER", None), ("CS5-LASER", None), ("AFC BGVR-LASER", "AFC"), ("LASER", None),
])
def test_d3_laser_counts_only_after_a_digit_that_does_not_follow_a_letter(text, word):
    m = classify_module.INST.search(f"X {text} Y")
    assert (m.group(0) if m else None) == word


def test_d3_digit_inside_a_model_code_is_not_a_laser_count():
    # Row 13 (known gap, must be unclear): "A5 LASER" is the model code A5, not "5 LASER".
    c = classify("BD BIOSCIENCE (AMBIS #2032449) FACSYMPHONY A5 LASER (1W RED)AND INSTALL.",
                 own_terms=A5)
    assert c.label == "unclear", c.reasons


# Decision 4: LSR is not an instrument word inside the name "LSR FORTESSA".
def test_d4_lsr_in_lsr_fortessa_is_not_an_instrument_word():
    c = classify("LSR FORTESSA", own_terms=FORTESSA)
    assert (c.label, c.reasons) == ("unclear",
                                    ("no instrument word, and more than the model name",))
    assert label("BD LSR FORTESSA WORKSTATIONS (AMBIS #2235089)", FORTESSA) == "unclear"


def test_d4_lsr_elsewhere_is_still_an_instrument_word():
    c = classify("ATTUNE NXT BRV6Y LSR", own_terms=ATTUNE)
    assert (c.label, c.reasons) == ("instrument only", ("instrument word: LSR",))


# Decision 5: the HHS agency names are removed before classifying.
@pytest.mark.parametrize("desc,own", [
    ("PROCUREMENT OF ONE (1) SONY MA900 CELL SORTER IN SUPPORT OF THE U.S. DEPARTMENT OF "
     "HEALTH AND HUMAN SERVICES (DHHS), NATIONAL INSTITUTES OF HEALTH (NIH)", MA900),
    ("ATTUNE NXT FLOW CYTOMETER FOR HEALTH AND HUMAN SERVICES", ATTUNE),
    ("Attune NxT flow cytometer, Department of Health and Human Services", ATTUNE),
])
def test_d5_hhs_agency_name_is_not_a_service(desc, own):
    c = classify(desc, own_terms=own)
    assert c.label == "instrument only", c.reasons


def test_d5_other_service_words_still_count():
    c = classify("ATTUNE NXT SERVICE AGREEMENT, DEPARTMENT OF HEALTH AND HUMAN SERVICES",
                 own_terms=ATTUNE)
    assert (c.label, c.reasons) == ("service", ("service word: SERVICE",))


def test_d5_only_hhs_is_removed():
    # Other agency names are not removed (decision 5 names HHS only).
    assert label("BD FACSLYRIC FLOW CYTOMETER FOR THE INDIAN HEALTH SERVICE", LYRIC) == "service"


# Decision 6 (e): "<service word> ... AGREEMENT / CONTRACT / PLAN / VISIT" after AND / WITH /
# PLUS is a service, unless a purchase word comes first with the instrument.
@pytest.mark.parametrize("desc,own", [
    ("FACSYMPHONY A5 SE WITH A5 SERVICE CONTRACT", A5_SE),   # the classify.py docstring example
    ("LSR FORTESSA WITH LASER SYSTEMS, X 3, ANNUAL SERVICE AGREEMENT", FORTESSA),
    ("FY26 UDO INITIATIVE - LSR FORTESSA CYTOMETER AND LASERS SERVICE CONTRACT", FORTESSA),
    ("FACSLYRIC AND FACSLOADER SERVICE MAINTENANCE AGREEMENT", LYRIC),
    ("BD FACSLYRIC FLOW CYTOMETER AND PREVENTIVE MAINTENANCE VISIT", LYRIC),
    ("BD FACSLYRIC FLOW CYTOMETER WITH SERVICE PLAN", LYRIC),
    ("BD FACSLYRIC FLOW CYTOMETER PLUS 1 YEAR SERVICE AGREEMENT", LYRIC),
])
def test_d6_service_agreement_after_a_join_word_is_service(desc, own):
    assert label(desc, own) == "service"


def test_d6_purchase_word_first_with_the_instrument_stays_bundled():
    c = classify("PURCHASE OF ONE BD FACSLYRIC FLOW CYTOMETER WITH 1 YEAR SERVICE AGREEMENT",
                 own_terms=LYRIC)
    assert c.label == "bundled", c.reasons


def test_d6_add_on_without_an_agreement_word_stays_bundled():
    assert label("BD FACSLYRIC FLOW CYTOMETER WITH 1 YEAR WARRANTY", LYRIC) == "bundled"


def test_d6_cut_off_service_contra_is_not_contract():
    # The DLA record cut at 40 characters ("CONTRA"): not CONTRACT, so it stays an add-on.
    c = classify("4567760327!FACSYMPHONY A5 SE WITH A5 SERVICE CONTRA", own_terms=A5_SE)
    assert c.label == "bundled"


def test_d6_docstring_no_longer_gives_the_example_as_bundled():
    doc = classify_module.__doc__
    rule_1 = doc[doc.index("1. bundled"):doc.index("2. bundled")]
    assert "SERVICE CONTRACT" not in rule_1
    assert "FACSYMPHONY A5 SE WITH A5 SERVICE CONTRACT" in doc   # now given as a service


# Decision 7 (f): a purchase word straight in front of a service agreement is a service.
@pytest.mark.parametrize("desc,own", [
    ("TO PURCHASE SONY SH800 CELL SORTER MAINTENANCE/SERVICE AGREEMENT", SH800),
    ("TO PROCURE SONY SYSTEM MAINTENANCE SERVICE AGREEMENT SN 0711003 FOR MA900 "
     "MULTI-APPLICATION CELL SORTER. PERIOD OF PERFORMANCE 09/11/2020 THRU 09/10/2021.", MA900),
])
def test_d7_purchase_word_straight_before_a_service_agreement_is_service(desc, own):
    assert label(desc, own) == "service"


def test_d7_vs_d6_the_join_word_separates_the_two_cases():
    # f: no join word between the purchase and the service agreement -> service
    assert label("TO PURCHASE SONY SH800 CELL SORTER MAINTENANCE SERVICE AGREEMENT",
                 SH800) == "service"
    # e exception: a join word between the instrument and the service agreement -> bundled
    assert label("TO PURCHASE SONY SH800 CELL SORTER AND MAINTENANCE SERVICE AGREEMENT",
                 SH800) == "bundled"


@pytest.mark.parametrize("desc", [
    "PURCHASE OF ONE CYTEK AURORA FLOW CYTOMETER AND 1 YEAR SERVICE",   # docstring rule 2
    "PURCHASE OF CYTEK AURORA FLOW CYTOMETER, 1 YEAR WARRANTY",         # no agreement word
])
def test_d7_purchase_of_an_instrument_with_service_stays_bundled(desc):
    assert label(desc, ("Aurora", "Cytek Aurora")) == "bundled"


# Decision 8: a literal "\N" becomes a space before matching.
def test_d8_literal_backslash_n_is_a_space():
    c = classify("BD BIOSCIENCES (AMBIS #1944756)\\NSERVICE CONTRACT LABORATORY EQUIPMENT "
                 "LSRFORTESSA", own_terms=FORTESSA)
    assert (c.label, c.reasons) == ("service", ("service word: SERVICE",))


def test_d8_backslash_n_before_the_model_name():
    c = classify("ATTUNE NXT 3 LASER AB ASSURANCE 1PM\\NATTUNE NXT 3 LASER REINSTATEMENT",
                 own_terms=ATTUNE)
    assert (c.label, c.reasons) == ("service", ("service word: ASSURANCE",))
    assert (c.configuration, c.laser_count) == ("3 LASER", 3)


# Decision 9: an add-on needs an instrument word or the product name before AND / WITH;
# a trailing SERVICE counts like AGREEMENT.
@pytest.mark.parametrize("desc,own", [
    ("DIAGNOSIS AND REPAIR OF  ATTUNE NXT FLOW CYTOMETER", ATTUNE),
    ("LABOR AND TRAVEL REGULAR (TRAVEL TO TRANSPORT SPECIALIZED EQUIPMENT) TO SERVICE "
     "LSRFORTESSA EQUIPMENT", FORTESSA),
    ("NICHD - BASE YEAR PLUS FOUR OPTION YEAR SERVICE AGREEMENT FOR LSRFORTESSA CELL SORTER "
     "EQUIPMENT.", FORTESSA),
    ("PROVIDE INSTALLATION, TESTING AND MAINTENANCE OF THE BECTON DICKINSON FACSLYRIC", LYRIC),
])
def test_d9_no_instrument_before_the_join_word_is_service(desc, own):
    assert label(desc, own) == "service"


@pytest.mark.parametrize("desc,own", [
    ("ATTUNE NXT WITH 1 YEAR WARRANTY", ATTUNE),             # the product name before WITH
    ("ATTUNE NXT FLOW CYTOMETER AND 1 YEAR WARRANTY", ATTUNE),   # an instrument word
])
def test_d9_instrument_or_product_name_before_the_join_word_is_an_add_on(desc, own):
    assert label(desc, own) == "bundled"


def test_d9_trailing_service_counts_like_agreement():
    assert label("BD FACSLYRIC FLOW CYTOMETERS AND LYSE/WASH PREVENTATIVE MAINTENANCE SERVICE",
                 LYRIC) == "service"
    assert label("BD FACSLYRIC FLOW CYTOMETER AND 1 YEAR SERVICE", LYRIC) == "service"
    # with a purchase word first it stays bundled (decision 6 exception)
    assert label("PURCHASE OF ONE BD FACSLYRIC FLOW CYTOMETER AND 1 YEAR SERVICE",
                 LYRIC) == "bundled"
