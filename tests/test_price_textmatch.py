"""Local re-check of USAspending's description match: whole words, in order."""

import pytest

from instrument_adoption.registry import Product
from price_evidence.textmatch import must_appear_ok, normalize, phrase_in


def test_normalize():
    assert normalize("CYTEK® AURORA-CS 5-LASER (B/R/V)") == "cytek aurora cs 5 laser b r v"
    assert normalize("  Cytek™   Aurora ") == "cytek aurora"
    assert normalize("4570832745!CYTOFLEX") == "4570832745 cytoflex"


@pytest.mark.parametrize("term,text,ok", [
    ("Cytek Aurora", "CYTEK AURORA 4 LASER FLOW CYTOMETER", True),
    ("Cytek Aurora", "cytek aurora", True),
    ("Cytek Aurora", "AURORA CYTEK", False),          # word order matters
    ("Cytek Aurora", "CYTEK AURORAS FOR THE LAB", False),  # prefix-only match
    ("Aurora", "AURORAL LIGHTS", False),
    ("CytoFLEX LX", "CYTOFLEX-LX FLOW CYTOMETER", True),  # hyphen = space
    ("CytoFLEX-LX", "CYTOFLEX LX", True),
    ("CytoFLEX S", "CYTOFLEX SRT SVC PLAN", False),
    ("CytoFLEX S", "4572290686!CYTOFLEX S B2 R3 V4 Y4", True),  # DLA prefix
    ("Cytek Aurora", "CYTEK™ AURORA", True),          # symbol in the source text
    ("Cytek Aurora", "CYTEK  AURORA", True),
    ("Attune NxT", "", False),
    ("", "ANYTHING", False),
])
def test_phrase_in(term, text, ok):
    assert phrase_in(term, text) is ok


def test_must_appear_with():
    aurora = Product(name="Aurora", company="Cytek", variants=("Cytek Aurora",), ambiguous=True,
                     must_appear_with=("Cytek",))
    assert must_appear_ok(aurora, "CYTEK AURORA 5 LASER")
    borealis = Product(name="Borealis", company="Cytek", variants=("Borealis Cytometer",),
                       ambiguous=True, must_appear_with=("Cytek",))
    assert not must_appear_ok(borealis, "BOREALIS CYTOMETER PURCHASE")
    assert must_appear_ok(Product(name="CytoFLEX", company="Beckman"), "CYTOFLEX")  # not ambiguous
    assert must_appear_ok(Product(name="X Y", company="Z", ambiguous=True), "X Y")  # no terms
