"""Automatic classification of award descriptions (rules, not hand-checked).
Descriptions are taken from the 23 Nov probe and the 26 Nov live recon."""

import pytest

from price_evidence.classify import (
    BASIS,
    classify,
    dla_cut_off,
    laser_configuration,
    split_dla_prefix,
)

AURORA = ("Aurora", "Cytek Aurora")


@pytest.mark.parametrize("desc,own,label", [
    ("CYTEK AURORA 4 LASER FLOW CYTOMETER", AURORA, "instrument only"),
    ("TWO (2) CYTEK AURORA 5 FLOW CYTOMETERS FOR THE IRF", AURORA, "bundled"),
    ("6-MOS SVC CYTEK AURORA-CS 5-LASER (B/R/V/YG/UV) - GOLD SERIAL NUMBER S0147",
     ("Aurora CS", "Cytek Aurora CS"), "service"),
    ("4567760327!FACSYMPHONY A5 SE WITH A5 SERVICE CONTRA", ("FACSymphony A5 SE",), "bundled"),
    ("BRAND NAME OR EQUAL SONY ID7000 SPECTRAL CELL ANALYZER", ("ID7000",), "unclear"),
    ("ATTUNE NXT AFC BRV6Y LSR", ("Attune NxT",), "instrument only"),
    ("ATTUNE NXT ACOUSTIC FOCUSING CYTROMETER BLUE VIOLET YELLOW.", ("Attune NxT",),
     "instrument only"),
    ("4569980312!CYTOFLEX MEMBRANE 12X24MM PK5", ("CytoFLEX",), "accessory / consumable"),
    ("4551922518!CYTOMETER CLEANER", ("CytoFLEX",), "accessory / consumable"),
    ("ATTUNE NXT AFC BRV-LASER AND CYTKICK AUTOSAMPLER SYSTEM", ("Attune NxT",), "bundled"),
    ("ONE (1) INVITROGEN ATTUNE NXT FLOW CYTOMETER W/ 4-LASERS (BLUE/RED/VIOLET6/YELLOW) IN "
     "SUPPORT OF THE CENTER FOR IMMUNO-ONCOLOGY (CIO)", ("Attune NxT",), "instrument only"),
    ("PREVENTATIVE MAINTENANCE AND SERVICE AGREEMENT FOR A GOVERNMENT-OWNED CYTOFLEX LX 6-LASER "
     "INSTRUMENTS", ("CytoFLEX LX",), "service"),
    ("NIAID: SERVICE: BECTON DICKINSON (BD) FACSYMPHONY A5 SE AND S6 CELL SORTER: SEVERABLE",
     ("FACSymphony A5 SE",), "service"),
    ("CYTOFLEX SRT SVC PLAN", ("CytoFLEX SRT",), "service"),
    ("FACSYMPHONY A5 SE CELL ANALYZERS (8 CELL ANALYZERS)", ("FACSymphony A5 SE",), "bundled"),
    ("BIOSAFETY CABINET FOR CYTOFLEX SRT", ("CytoFLEX SRT",), "accessory / consumable"),
    ("PROCUREMENT OF ONE (1) SONY BIOTECHNOLOGY ID7000 SPECTRAL CELL ANALYZER IN SUPPORT OF HHS, "
     "NIH, NCI, CCR, LGI", ("ID7000",), "instrument only"),
    ("AMBIS # 1975418 SYMPHONY A5 SORP", ("Symphony A5",), "unclear"),
    ("CYTOFLEX LX", ("CytoFLEX LX",), "instrument only"),  # the model name alone
])
def test_class(desc, own, label):
    c = classify(desc, own_terms=own)
    assert c.label == label, c.reasons
    assert c.reasons
    assert c.basis == BASIS == "automatic (rules), not hand-checked"


def test_another_registry_product_named_is_bundled():
    c = classify("CELL AND VIRION ANALYSIS EQUIPMENT (CYTOFLEX S AND CYTOFLEX SRT) CELL CYTOMETER "
                 "AND SORTER SYSTEM", own_terms=("CytoFLEX S",),
                 other_products=("CytoFlex SRT Benchtop Cell Sorter (row 60)",))
    assert c.label == "bundled"
    assert any("row 60" in r for r in c.reasons)


def test_cut_off_turns_instrument_only_into_unclear():
    c = classify("4566542747!CYTEK AURORA 5 LASER UV/V/B/YG/R (64 + 3", own_terms=AURORA,
                 cut_off=True)
    assert c.label == "unclear"
    assert any("cut off by source" in r for r in c.reasons)


def test_cut_off_does_not_change_other_classes():
    c = classify("4567760327!FACSYMPHONY A5 SE WITH A5 SERVICE CONTRA",
                 own_terms=("FACSymphony A5 SE",), cut_off=True)
    assert c.label == "bundled"


@pytest.mark.parametrize("desc,count", [
    ("CYTEK AURORA 4 LASER FLOW CYTOMETER", 4),
    ("CYTEK AURORA-CS 5-LASER (B/R/V/YG/UV)", 5),
    ("CYTOFLEX B2-R3-V4-Y4 FLOW CYTOMETER", 4),
    ("PROCUREMENT OF TWO (2) BECKMAN COULTER CYTOFLEX V0-B3-R2 FLOW CYTOMETERS", 2),
    ("ATTUNE NXT AFC BRV6Y LSR", 4),
    ("ATTUNE NXT AFC BV6-LASER", 2),
    ("ATTUNE  NXT AFC BR LASER", 2),
    ("FLOW CYTOMETER W/ 4-LASERS (BLUE/RED/VIOLET6/YELLOW)", 4),
    ("ATTUNE NXT ACOUSTIC FOCUSING CYTROMETER BLUE VIOLET YELLOW.", 3),
    ("CYTEK AURORA 5 LASER UV/V/B/YG/R (64 + 3", 5),
    ("CYTEK AURORA FLOW CYTOMETER", None),
    ("TWO (2) CYTEK AURORA 5 FLOW CYTOMETERS", None),  # "5" alone is not stated as lasers
    ("6-MOS SVC SERIAL NUMBER S0147", None),
])
def test_laser_configuration(desc, count):
    text, n = laser_configuration(desc)
    assert n == count
    assert (text is None) == (count is None)


def test_configuration_text_is_quoted_from_the_description():
    text, _ = laser_configuration("CYTEK AURORA 4 LASER FLOW CYTOMETER")
    assert text == "4 LASER"


def test_split_dla_prefix():
    assert split_dla_prefix("4570832745!INVITROGEN ATTUNE NXT FLOW CYTOMETER, BL") == (
        "4570832745", "INVITROGEN ATTUNE NXT FLOW CYTOMETER, BL")
    assert split_dla_prefix("CYTEK AURORA") == (None, "CYTEK AURORA")
    assert split_dla_prefix("123!X") == (None, "123!X")


DLA = "Defense Logistics Agency"


def test_dla_cut_off_at_exactly_40():
    d = "4570832745!INVITROGEN ATTUNE NXT FLOW CYTOMETER, BL"
    assert len(d) - 11 == 40
    assert dla_cut_off(d, DLA) is True


def test_dla_39_is_not_cut_off():
    assert dla_cut_off("4570832745!" + "X" * 39, DLA) is False


def test_40_without_dla_agency_is_not_flagged():
    assert dla_cut_off("4570832745!" + "X" * 40, "National Institutes of Health") is False


def test_40_without_prefix_is_not_flagged():
    assert dla_cut_off("X" * 40, DLA) is False
