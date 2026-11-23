from instrument_adoption.queries import (
    baseline_clause,
    build_clauses,
    for_year,
    is_bare,
)
from instrument_adoption.registry import Product


def test_aurora_strict_2023_exact(aurora):
    c = build_clauses(aurora)
    assert for_year(c.strict, 2023) == (
        '(METHODS:"Cytek Aurora" OR METHODS:"Cytek™ Aurora" OR METHODS:"Cytek® Aurora")'
        " AND PUB_YEAR:2023 AND NOT SRC:PPR"
    )


def test_aurora_broad_2023_exact(aurora):
    c = build_clauses(aurora)
    assert for_year(c.broad, 2023) == (
        '(METHODS:"Cytek Aurora" OR METHODS:"Cytek™ Aurora" OR METHODS:"Cytek® Aurora"'
        ' OR (METHODS:"Aurora" AND METHODS:"Cytek")) AND PUB_YEAR:2023 AND NOT SRC:PPR'
    )
    assert not c.strict_equals_broad
    assert c.bare_terms == ("Aurora",)


def test_baseline_2023_exact():
    assert for_year(baseline_clause("flow cytometry"), 2023) == (
        'METHODS:"flow cytometry" AND PUB_YEAR:2023 AND NOT SRC:PPR'
    )


def test_non_ambiguous_strict_equals_broad():
    p = Product(name="Attune NxT", company="Thermo Fisher Scientific")
    c = build_clauses(p)
    assert c.strict == '(METHODS:"Attune NxT" OR METHODS:"Attune™ NxT" OR METHODS:"Attune® NxT")'
    assert c.strict == c.broad
    assert c.strict_equals_broad


def test_non_ambiguous_multiple_names_or_joined():
    p = Product(name="CytoFLEX", company="Beckman Coulter", variants=("CytoFLEX S",))
    c = build_clauses(p)
    assert c.strict == ('(METHODS:"CytoFLEX" OR METHODS:"CytoFLEX S" OR METHODS:"CytoFLEX™ S"'
                        ' OR METHODS:"CytoFLEX® S")')
    assert c.strict_equals_broad


def test_one_word_variant_in_ambiguous_row_is_bare():
    p = Product(
        name="Foo X", company="Co", variants=("FooX", "Co Foo X"),
        ambiguous=True, must_appear_with=("Agilent", "ACEA Biosciences"),
    )
    assert is_bare(p, "Foo X")      # product name itself
    assert is_bare(p, "FooX")       # one-word variant
    assert not is_bare(p, "Co Foo X")
    c = build_clauses(p)
    assert c.strict == ('(METHODS:"Co Foo X" OR METHODS:"Co™ Foo X" OR METHODS:"Co Foo™ X"'
                        ' OR METHODS:"Co® Foo X" OR METHODS:"Co Foo® X")')
    assert c.broad == (
        '(METHODS:"Co Foo X" OR METHODS:"Co™ Foo X" OR METHODS:"Co Foo™ X"'
        ' OR METHODS:"Co® Foo X" OR METHODS:"Co Foo® X" OR ((METHODS:"Foo X" OR METHODS:"FooX") AND '
        '(METHODS:"Agilent" OR METHODS:"ACEA Biosciences")))'
    )


def test_ambiguous_without_must_appear_drops_bare_names():
    p = Product(name="Aurora", company="Cytek", variants=("Cytek Aurora",), ambiguous=True)
    c = build_clauses(p)
    assert c.broad == c.strict == (
        '(METHODS:"Cytek Aurora" OR METHODS:"Cytek™ Aurora" OR METHODS:"Cytek® Aurora")')
    assert 'METHODS:"Aurora"' not in c.broad  # the bare name is never searched


def test_ambiguous_all_bare_has_no_strict():
    p = Product(name="Aurora", company="Cytek", ambiguous=True, must_appear_with=("Cytek",))
    c = build_clauses(p)
    assert c.strict is None
    assert c.broad == '(METHODS:"Aurora" AND METHODS:"Cytek")'


def test_quotes_in_terms_are_escaped():
    p = Product(name='Odd "Name"', company="Co")
    assert build_clauses(p).strict == (
        '(METHODS:"Odd \\"Name\\"" OR METHODS:"Odd™ \\"Name\\"" OR METHODS:"Odd® \\"Name\\"")')
