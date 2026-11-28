"""Method 1.1: ™/® forms in STRICT, over-limit warning, Registry provenance,
Aurora label, symbol-insensitive sentence matching."""

import datetime as dt
import json

import httpx
import pytest

from instrument_adoption import settings
from instrument_adoption.counts import count_adoption
from instrument_adoption.coverage import coverage_by_year
from instrument_adoption.europepmc import METHOD_VERSION, QUERY_CHAR_LIMIT, EuropePMC, check_query
from instrument_adoption.fulltext import extract_sentences, mentions
from instrument_adoption.handcheck import flag_mentions, header_lines
from instrument_adoption.queries import build_clauses, for_year, symbol_forms
from instrument_adoption.registry import (
    SAMPLE_REGISTRY, Product, load_registry, load_registry_or_sample,
)
from instrument_adoption.sampling import SampledPaper, SampleResult, select
from instrument_adoption.saved_samples import read_sample, save_sample, show_sample
from instrument_adoption.validate import validate

from .conftest import FakeEuropePMC, make_http
from .test_registry import HEADERS, write_csv

TODAY = dt.date(2026, 11, 23)

# The 3 Ready rows of the real Registry, as the loader builds them.
AURORA = Product(name="Aurora", company="Cytek Biosciences", variants=("Cytek Aurora",),
                 ambiguous=True, must_appear_with=("Cytek",), launch_year=2017, row_number=3)
AURORA_CS = Product(name="Aurora CS", company="Cytek Biosciences", variants=("Cytek Aurora CS",),
                    ambiguous=True, must_appear_with=("Cytek",), launch_year=2021, row_number=4)
BOREALIS = Product(name="Borealis", company="Cytek Biosciences",
                   variants=("Cytek Borealis", "Borealis Cytometer"), ambiguous=True,
                   must_appear_with=("Cytek",), launch_year=2026, row_number=5)


def test_method_version_is_1_1():
    assert METHOD_VERSION == "1.1"


# ---- symbol forms -----------------------------------------------------------------

@pytest.mark.parametrize("term, forms", [
    ("CytoFLEX", ["CytoFLEX"]),                                   # one word: none added
    ("Cytek Aurora", ["Cytek Aurora", "Cytek™ Aurora", "Cytek® Aurora"]),
    ("Cytek Aurora CS", ["Cytek Aurora CS", "Cytek™ Aurora CS", "Cytek Aurora™ CS",
                         "Cytek® Aurora CS", "Cytek Aurora® CS"]),
])
def test_symbol_forms_internal_boundaries_only(term, forms):
    assert symbol_forms(term) == forms
    assert all(not f.endswith(("™", "®")) for f in forms)  # trailing symbol: never added


def test_bare_and_must_appear_terms_get_no_forms():
    broad = build_clauses(AURORA).broad
    assert '(METHODS:"Aurora" AND METHODS:"Cytek")' in broad
    assert "Aurora™\"" not in broad and "Cytek™\"" not in broad and "Cytek®\"" not in broad


@pytest.mark.parametrize("product, year, strict, broad", [
    (AURORA, 2015,
     '(METHODS:"Cytek Aurora" OR METHODS:"Cytek™ Aurora" OR METHODS:"Cytek® Aurora") '
     'AND PUB_YEAR:2015 AND NOT SRC:PPR',
     '(METHODS:"Cytek Aurora" OR METHODS:"Cytek™ Aurora" OR METHODS:"Cytek® Aurora" OR '
     '(METHODS:"Aurora" AND METHODS:"Cytek")) AND PUB_YEAR:2015 AND NOT SRC:PPR'),
    (AURORA_CS, 2018,
     '(METHODS:"Cytek Aurora CS" OR METHODS:"Cytek™ Aurora CS" OR METHODS:"Cytek Aurora™ CS" '
     'OR METHODS:"Cytek® Aurora CS" OR METHODS:"Cytek Aurora® CS") AND PUB_YEAR:2018 AND NOT SRC:PPR',
     '(METHODS:"Cytek Aurora CS" OR METHODS:"Cytek™ Aurora CS" OR METHODS:"Cytek Aurora™ CS" '
     'OR METHODS:"Cytek® Aurora CS" OR METHODS:"Cytek Aurora® CS" OR (METHODS:"Aurora CS" AND '
     'METHODS:"Cytek")) AND PUB_YEAR:2018 AND NOT SRC:PPR'),
    (BOREALIS, 2023,
     '(METHODS:"Cytek Borealis" OR METHODS:"Cytek™ Borealis" OR METHODS:"Cytek® Borealis" OR '
     'METHODS:"Borealis Cytometer" OR METHODS:"Borealis™ Cytometer" OR METHODS:"Borealis® Cytometer") '
     'AND PUB_YEAR:2023 AND NOT SRC:PPR',
     '(METHODS:"Cytek Borealis" OR METHODS:"Cytek™ Borealis" OR METHODS:"Cytek® Borealis" OR '
     'METHODS:"Borealis Cytometer" OR METHODS:"Borealis™ Cytometer" OR METHODS:"Borealis® Cytometer" '
     'OR (METHODS:"Borealis" AND METHODS:"Cytek")) AND PUB_YEAR:2023 AND NOT SRC:PPR'),
])
def test_v11_strings_for_the_three_ready_rows(product, year, strict, broad):
    c = build_clauses(product)
    assert for_year(c.strict, year) == strict
    assert for_year(c.broad, year) == broad
    assert check_query(strict) is None and check_query(broad) is None
    assert len(broad) < QUERY_CHAR_LIMIT


@pytest.mark.parametrize("name", ['Zorblax "Q9" Ultra\\', "Zorblax", "Zorblax (Q9) Ultra"])
def test_control_made_up_product_strict_passes_local_check(name):
    c = build_clauses(Product(name=name, company="Nobody Inc"))
    q = for_year(c.strict, 2025)
    assert check_query(q) is None, q
    if " " in name:
        assert "™" in q and "®" in q
    else:
        assert "™" not in q and "®" not in q


# ---- over-limit: validate warning + rejected (local check) -----------------------

def long_product():
    words = " ".join(f"Word{i}" for i in range(12))
    return Product(name="Long", company="Co", row_number=9,
                   variants=tuple(f"{words} V{i}" for i in range(4)))


def test_validate_warns_when_query_over_limit():
    w = [x for x in validate([long_product()]) if "characters (limit 1500)" in x]
    assert len(w) == 1  # STRICT only: BROAD is the same query, not warned twice
    assert "row 9 (Long): STRICT would be" in w[0] and "rejected (local check)" in w[0]
    assert not [x for x in validate([AURORA, AURORA_CS, BOREALIS]) if "characters" in x]


def test_over_limit_query_is_rejected_locally_and_not_sent():
    fake = FakeEuropePMC(lambda q: 5)
    epmc = EuropePMC(make_http(fake))
    res = count_adoption(long_product(), epmc, today=lambda: TODAY, start_year=2024,
                         end_year=2024)
    y = res.years[0]
    assert y.strict is None and y.outcomes["strict"]["status"] == "rejected"
    assert y.outcomes["strict"]["reason"].startswith("rejected (local check): query is")
    assert all("PUB_YEAR" not in q or "Word0" not in q for q in fake.queries)  # never sent


# ---- Registry provenance -------------------------------------------------------------

def registry_file(tmp_path):
    rows = [
        {"Platform / product name": "Aurora", "Company (owner today)": "Cytek",
         "Name variant 1": "Cytek Aurora", "Ready for server 1? - formula": "Y"},
        {"Platform / product name": "Northern Lights", "Ready for server 1? - formula": "N"},
        {"Platform / product name": "", "Ready for server 1? - formula": "N"},  # no name
    ]
    return write_csv(tmp_path / "Real_Registry_Export.csv", rows)


def test_registry_info_file_name_rows_and_ready(tmp_path):
    load = load_registry(registry_file(tmp_path))
    info = load.info
    assert (info.file, info.is_sample, info.product_rows, info.ready_rows) == (
        "Real_Registry_Export.csv", False, 2, 1)
    assert info.label == "Real_Registry_Export.csv: 2 rows, 1 Ready"
    assert str(tmp_path) not in json.dumps(info.to_dict())  # never the full path
    assert all(p.registry == info for p in load.products)


def test_sample_registry_is_labelled_clearly():
    info = load_registry(SAMPLE_REGISTRY).info
    assert info.is_sample and info.label == "sample Registry (registry_sample.csv): 5 rows, 5 Ready"


def test_load_registry_or_sample_when_env_unset():
    load = load_registry_or_sample()
    assert load.info.is_sample and load.info.label.startswith("sample Registry")
    assert load.warnings[0].startswith("INSTRUMENT_REGISTRY_CSV is not set")


def test_load_registry_or_sample_uses_env_when_set(tmp_path, monkeypatch):
    monkeypatch.setenv("INSTRUMENT_REGISTRY_CSV", str(registry_file(tmp_path)))
    load = load_registry_or_sample()
    assert not load.info.is_sample and load.info.file == "Real_Registry_Export.csv"


def test_count_result_states_registry(tmp_path):
    p = load_registry(registry_file(tmp_path)).products[0]
    epmc = EuropePMC(make_http(FakeEuropePMC(lambda q: 1)))
    res = count_adoption(p, epmc, today=lambda: TODAY, start_year=2024, end_year=2024)
    reg = res.provenance["registry"]
    assert reg["label"] == "Real_Registry_Export.csv: 2 rows, 1 Ready"
    assert reg["row"] == 3
    assert str(tmp_path) not in json.dumps(res.to_dict())


def test_sample_saved_sample_and_handcheck_state_registry(tmp_path):
    p = load_registry(SAMPLE_REGISTRY).products[0]  # Aurora from the sample Registry
    ids = {"hitCount": 1, "nextCursorMark": "x",
           "resultList": {"result": [{"id": "1", "source": "MED", "pmcid": "PMC1"}]}}
    epmc = EuropePMC(make_http(lambda r: httpx.Response(200, json=ids)))
    res = select(p, "strict", 1, epmc=epmc, seed=1, today=lambda: TODAY)
    assert res.registry["label"].startswith("sample Registry") and res.method_version == "1.1"
    path = save_sample(res, tmp_path, today=lambda: TODAY)
    rec = json.loads(path.read_text())
    assert rec["registry"]["label"].startswith("sample Registry") and rec["method_version"] == "1.1"
    assert read_sample(path).registry == rec["registry"]
    head = "\n".join(header_lines([res], title="t"))
    assert "Registry: sample Registry (registry_sample.csv)" in head and "Method version: 1.1" in head


def test_show_saved_sample_drawn_under_older_method_says_so(tmp_path):
    r = SampleResult(product="Aurora", which="strict", year=None, years_searched=None, seed=1,
                     query="q", population=1, n_requested=1, method_version="1.0")
    r.papers = [SampledPaper("strict", "MED", "1", "PMC1")]
    path = save_sample(r, tmp_path)

    def handler(request):
        if request.url.path.endswith("/fullTextXML"):
            return httpx.Response(200, text="<article><body><p>x</p></body></article>")
        return httpx.Response(200, json={"hitCount": 1, "resultList": {"result": [{"id": "1"}]}})
    shown = show_sample(path, AURORA, epmc=EuropePMC(make_http(handler)))
    assert any("drawn under method 1.0; current method is 1.1" in n for n in shown.notes)


def test_coverage_says_registry_not_used():
    from .test_coverage_lookup_saved import coverage_counts
    epmc = EuropePMC(make_http(FakeEuropePMC(coverage_counts), max_retries=0))
    res = coverage_by_year(epmc, [2022], check_year=2023)
    assert res.provenance["registry"]["label"].startswith("Registry: not used")


# ---- Aurora label -----------------------------------------------------------------------

def test_aurora_label_and_family_note():
    epmc = EuropePMC(make_http(FakeEuropePMC(lambda q: 1)))
    res = count_adoption(AURORA, epmc, today=lambda: TODAY, start_year=2024, end_year=2024)
    assert res.label == "Aurora family (incl. CS, Evo)"
    assert any("include Aurora CS papers" in n and "never add the two" in n for n in res.notes)
    other = count_adoption(AURORA_CS, epmc, today=lambda: TODAY, start_year=2024, end_year=2024)
    assert other.label == "Aurora CS"
    assert not any("include Aurora CS papers" in n for n in other.notes)
    assert settings.DISPLAY_LABELS == {"Aurora": "Aurora family (incl. CS, Evo)"}


# ---- sentence matching ignores ™/®, quotes verbatim ---------------------------------------

@pytest.mark.parametrize("text", [
    "Data were acquired on a Cytek® Aurora.", "Data were acquired on a Cytek™ Aurora.",
    "Data were acquired on a Cytek ® Aurora.", "Data were acquired on a Cytek®Aurora.",
    "DATA WERE ACQUIRED ON A CYTEK® AURORA.", "Data were acquired on a Cytek Aurora™.",
])
def test_mentions_ignores_trademark_symbols(text):
    assert mentions(text, "Cytek Aurora")


def test_mentions_controls():
    assert not mentions("acquired on Cytek Auroras", "Cytek Aurora")  # still whole words
    assert not mentions("the aurora borealis", "Cytek Aurora")
    assert mentions("on a Cytek Aurora® CS sorter", "Cytek Aurora CS")


def test_extracted_sentence_is_verbatim_with_symbols():
    xml = ("<article><body><sec sec-type='methods'><title>Methods</title>"
           "<p>Cells were acquired on a Cytek® Aurora (Cytek Biosciences). Other text.</p>"
           "</sec></body></article>")
    ext = extract_sentences(xml, ["Cytek Aurora"])
    assert ext.in_methods and ext.sentences == [
        "Cells were acquired on a Cytek® Aurora (Cytek Biosciences)."]
    assert flag_mentions(ext.sentences, "Cytek Aurora") == "Y"
