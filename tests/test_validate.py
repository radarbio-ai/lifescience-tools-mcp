from instrument_adoption.registry import Product, load_registry
from instrument_adoption.validate import validate

from .conftest import SAMPLE_CSV


def P(name, *variants, ambiguous=False, must=(), row=3):
    return Product(name=name, company="Co", variants=variants,
                   ambiguous=ambiguous, must_appear_with=tuple(must), row_number=row)


def test_sample_has_no_warnings():
    assert validate(load_registry(SAMPLE_CSV).products) == []


def test_single_lowercase_word_warns():
    w = validate([P("Sorter X", "sorting")])
    assert len(w) == 1 and "'sorting'" in w[0] and "lowercase" in w[0]


def test_capitalised_single_word_does_not_warn():
    assert validate([P("CytoFLEX")]) == []


def test_ambiguous_without_must_appear_warns():
    w = validate([P("Aurora", "Cytek Aurora", ambiguous=True)])
    assert any("Must appear with" in x for x in w)


def test_ambiguous_all_bare_warns_no_strict():
    w = validate([P("Aurora", ambiguous=True, must=["Cytek"])])
    assert any("STRICT has no terms" in x for x in w)


def test_same_variant_on_two_products_warns():
    w = validate([P("A", "Shared Name", row=3), P("B", "shared name", row=4)])
    assert len(w) == 1 and "used by both" in w[0]


def test_variant_inside_other_product_name_warns():
    w = validate([P("CytoFLEX", row=3), P("CytoFLEX S", row=4)])
    assert len(w) == 1
    assert "'CytoFLEX'" in w[0] and "inside 'CytoFLEX S'" in w[0]


def test_aurora_inside_aurora_cs_warns_either_order():
    w = validate([P("Aurora CS", row=3), P("Aurora", "Cytek Aurora", ambiguous=True,
                                           must=["Cytek"], row=4)])
    assert any("'Aurora'" in x and "inside 'Aurora CS'" in x for x in w)


def test_containment_needs_whole_word():
    # "Flex" is not a whole word inside "CytoFLEX"
    assert validate([P("Flex Pro", row=3), P("CytoFLEX", row=4)]) == []


def test_containment_within_same_product_is_fine():
    assert validate([P("Aurora", "Cytek Aurora", ambiguous=True, must=["Cytek"])]) == []
