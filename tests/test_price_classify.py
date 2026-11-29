"""Automatic classification of award descriptions (rules, not hand-checked).
Descriptions are taken from the 23 Nov probe and the 26 Nov live recon."""

import pytest

from price_evidence.classify import (
    BASIS,
    classify,
    dla_cut_off,
    grant_title,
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
    assert c.basis == BASIS == "automatic (rules); see class_accuracy"


# Real Aurora service contracts (USAspending, 27 Nov cache) that price 1.0 called "bundled"
# because of a number word, "(2)", a join word before the service word, or a purchase word.
@pytest.mark.parametrize("desc", [
    "CELLINSIGHT CX7, VEVO 3100, AND CYTEK AURORA 5 PREVENTATIVE MAINTENANCE",
    "PREVENTATIVE MAINTENANCE AGREEMENT FOR CYTEK AURORA FLOW CYTOMETRY SYSTEM, FOR A BASE PERIOD "
    "OF ONE YEAR (12 MONTHS) AND FOUR (ONE YEAR) OPTIONS",
    "BASE PERIOD - MAINTENANCE SERVICES FOR SIX (6) CYTEK AURORA DEVICES TO MAINTAIN OPTIMAL "
    "PERFORMANCE IN SUPPORT OF THE NCI/CCR. FOUR (4) CYTEK AURORA 5 LASER W/ LOADER ; ONE (1) "
    "CYTEK AURORA 4 LASER W/ LOADER; AND ONE (1) CYTEK AURORA CELL SORTER",
    "THIS ACQUISITION IS TO PROCURE MAINTENANCE SERVICES FOR CYTEK AURORA",
    "SERVICE AGREEMENTS FOR TWO CYTEK AURORA 5 LASER WITH LOADER - UV/V/B/YG/R - PREMIUM",
    "CYTEK AURORA 5 LASER AND SAMPLE LOADER 1 YEAR SERVICE AND MAINTENANCE AGREEMENT",
    "CYTEK AURORA 5 LASER PREMIUM SERVICE CONTRACTS (2)",
    "CYTEK AURORA 5 LASER AND SAMPLE LOADER PREMIUM SERVICE AGREEMENT",
    "BASE YEAR OF ANNUAL MAINTENANCE AGREEMENT FOR TWO (2) CYTEK AURORA INSTRUMENT SYSTEMS (WITH "
    "TWO OPTION YEARS)",
    "CYTEK AURORA 5 LASER WITH LOADER - UV/V/B/YG/R PREMIUM SERVICE AGREEMENT",
    "CYTEK AURORA 5 LASER WITH LOADER - UV/V/B/YG/R - PREMIUM SERVICE AGREEMENT",
    "ANNUAL MAINTENANCE/SERVICE ON TWO CYTEK AURORA FLOW CYTOMETRY SYSTEMS",
    "SERVICING AND MAINTENANCE AGREEMENT FOR CYTEK AURORA 5 LASER.",
])
def test_real_service_contracts_are_service(desc):
    c = classify(desc, own_terms=AURORA)
    assert c.label == "service", c.reasons


@pytest.mark.parametrize("desc", [
    "TWO (2) CYTEK AURORA 5 FLOW CYTOMETERS",
    "TWO (2) CYTEK AURORA 5 FLOW CYTOMETERS FOR THE IRF",
])
def test_real_multi_unit_purchases_stay_bundled(desc):
    c = classify(desc, own_terms=AURORA)
    assert c.label == "bundled" and any("more than one unit" in r for r in c.reasons)


@pytest.mark.parametrize("desc,title", [
    # no " - ": the whole description (short NIH titles, 2019-2020 S10 grants)
    ("CYTEK AURORA 5-LASER SPECTRAL FLOW CYTOMETER",
     "CYTEK AURORA 5-LASER SPECTRAL FLOW CYTOMETER"),
    ("CYTEK AURORA MULTIPARAMETER FLOW CYTOMETER", "CYTEK AURORA MULTIPARAMETER FLOW CYTOMETER"),
    # a hyphen inside a word is not " - "
    ("CYTEK 3-LASER AURORA", "CYTEK 3-LASER AURORA"),
    # the first " - " ends the title, whatever follows (S10OD038194, S10OD038346)
    ("ACQUISITION OF BD FACSDISCOVERY S8 SPECTRAL CELL SORTER - WE REQUEST FUNDS TO PURCHASE",
     "ACQUISITION OF BD FACSDISCOVERY S8 SPECTRAL CELL SORTER"),
    ("FULL SPECTRUM CELL SORTER WITH IMAGING ENHANCEMENT - B. PROJECT ABSTRACT THE BOSTON",
     "FULL SPECTRUM CELL SORTER WITH IMAGING ENHANCEMENT"),
    ("CYTEK AURORA CS - SUMMARY / ABSTRACT THE FLOW CYTOMETRY CORE", "CYTEK AURORA CS"),
    # extra spaces around the hyphen still hold " - "; the title loses its trailing space
    ("CYTEK AURORA FLOW CYTOMETER  -  PROJECT SUMMARY THE CORE", "CYTEK AURORA FLOW CYTOMETER"),
    # no " - " (line break after the hyphen) but a summary marker: the fallback cuts there
    ("CYTEK AURORA FLOW CYTOMETER -\nPROJECT SUMMARY THE CORE", "CYTEK AURORA FLOW CYTOMETER"),
    ("", ""),
])
def test_grant_title(desc, title):
    assert grant_title(desc) == title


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
    ("TWO (2) CYTEK AURORA 5 FLOW CYTOMETERS", None),  # no names given: "<name> 5" not read
    ("6-MOS SVC SERIAL NUMBER S0147", None),
])
def test_laser_configuration(desc, count):
    text, n = laser_configuration(desc)
    assert n == count
    assert (text is None) == (count is None)


CS = ("Aurora CS", "Cytek Aurora CS", "Cytek Aurora Cell Sorter")  # Registry Nov27 row 4
D_AMS = ("ONE CYTEK AURORA 5L WITH AUTOMATED MICRO-SAMPLING SYSTEM (AMS) FOR THE STUDY OF "
         "LYMPHOID MALIGNANCIES.")                                      # 75N91024F00108
D_SORTER_5L = "ACQUISITION OF ONE (1) CYTEK AURORA CELL SORTER 5L (PRODUCT #N7-00094)"  # P00815
D_OR_EQUAL = ("PURCHASE ORDER TO PROCURE A BRAND NAME OR EQUAL CYTEK AURORA-CS 5L FULL SPECTRUM "
              "SORTER AND AURORA 5-LASER UV/V/B/YG/R SYSTEMS FOR NIAMS' FLOW CYTOMETRY FACILITY "
              "(FCF)")                                                  # 75N92021P00233
D_SHEATH_10L = "4566273502!SHEATH FLUID CYTOFLEX 10 L CUBITAINER"       # CytoFLEX recon, DLA


@pytest.mark.parametrize("desc,own,expected", [
    (D_AMS, AURORA, ("5L", 5)),
    (D_SORTER_5L, CS, ("5L", 5)),
    (D_SORTER_5L, AURORA, (None, None)),     # "AURORA CELL SORTER 5L": not after Aurora's name
    (D_SORTER_5L, (), (None, None)),         # no names given: 5L is never read
    (D_OR_EQUAL, CS, ("5L; 5-LASER; UV/V/B/YG/R", 5)),
    (D_SHEATH_10L, ("CytoFLEX",), (None, None)),               # litres: "10 L", with a space
    ("CYTEK AURORA 20L SHEATH FLUID", AURORA, (None, None)),   # made up: two digits, litres
    ("CYTEK AURORA SHEATH FLUID 5L", AURORA, (None, None)),    # made up: 5L not after the name
])
def test_model_name_then_digit_l_is_lasers(desc, own, expected):
    assert laser_configuration(desc, own) == expected


# price 1.4: "<this row's name> 5" (one digit, no L / LASER) for the rows listed in
# settings.DIGIT_AFTER_NAME_ROWS. Real descriptions (27-28 Nov USAspending lists).
D_AURORA_5 = "CYTEK AURORA 5 CYTOMETER IN SUPPORT OF COVID-19"                  # 75N93020F00005
D_TWO_AURORA_5 = "TWO (2) CYTEK AURORA 5 FLOW CYTOMETERS"                       # 75N93021F00265
D_TWO_AURORA_5_IRF = "TWO (2) CYTEK AURORA 5 FLOW CYTOMETERS FOR THE IRF"       # 75N93022F00093
D_CS_4 = ("CYTEK AURORA 4 AND CYTEK AURORA CS FULL SPECTRUM SORTER "
          "CYTEK AURORA CS 4")                                                   # 36C24921P0944
D_64_3 = "CYTEK AURORA 5 LASER UV/V/B/YG/R (64 + 3 CHANNEL)"                    # 75N92023P00391


@pytest.mark.parametrize("desc,own,expected", [
    (D_AURORA_5, AURORA, ("5", 5)),
    (D_TWO_AURORA_5, AURORA, ("5", 5)),          # the 5 after the name; never "TWO (2)"
    (D_TWO_AURORA_5_IRF, AURORA, ("5", 5)),
    (D_CS_4, CS, ("4", 4)),                      # the 4 after "AURORA CS"; not "AURORA 4"
    # unchanged with the rule on: L / LASER after the digit is read as before
    (D_64_3, AURORA, ("5 LASER; UV/V/B/YG/R", 5)),                     # not "(64 + 3"
    (D_OR_EQUAL, CS, ("5L; 5-LASER; UV/V/B/YG/R", 5)),
    (D_SORTER_5L, AURORA, (None, None)),          # "AURORA CELL SORTER 5L", "N7-00094"
    (D_SORTER_5L, CS, ("5L", 5)),
])
def test_digit_after_name_is_lasers_for_listed_rows(desc, own, expected):
    assert laser_configuration(desc, own, digit_after_name=True) == expected


@pytest.mark.parametrize("desc,own", [
    (D_AURORA_5, AURORA), (D_TWO_AURORA_5, AURORA), (D_CS_4, CS),
])
def test_digit_after_name_is_not_read_for_other_rows(desc, own):
    assert laser_configuration(desc, own, digit_after_name=False) == (None, None)
    assert laser_configuration(desc, own) == (None, None)   # off unless the row is listed


def test_classify_passes_digit_after_name_on():
    c = classify(D_AURORA_5, own_terms=AURORA, digit_after_name=True)
    assert (c.label, c.configuration, c.laser_count) == ("instrument only", "5", 5)
    assert c.reasons == ("instrument word: CYTOMETER",)


def test_micro_sampling_system_is_an_extra():
    c = classify(D_AMS, own_terms=AURORA)
    assert c.label == "bundled"
    assert c.reasons == ("with extras: MICRO-SAMPLING SYSTEM (instrument word: SYSTEM)",)
    assert (c.configuration, c.laser_count) == ("5L", 5)


def test_bare_ams_is_not_an_extra():
    c = classify("CYTEK AURORA WITH AMS", own_terms=AURORA)  # made up
    assert c.label == "unclear", c.reasons


def test_auto_sampling_loader_reason_is_unchanged():
    c = classify("CYTEK AURORA FLOW CYTOMETER AND AUTO SAMPLING LOADER (ASL)",  # 75N93022P01275
                 own_terms=AURORA)
    assert c.reasons == ("with extras: LOADER (instrument word: CYTOMETER)",)


def test_sheath_fluid_in_litres_stays_a_consumable():
    c = classify(D_SHEATH_10L, own_terms=("CytoFLEX",))
    assert c.label == "accessory / consumable" and c.laser_count is None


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
