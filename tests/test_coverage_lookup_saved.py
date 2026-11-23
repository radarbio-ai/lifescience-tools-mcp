"""Coverage per year, Registry lookup by name, saved samples."""

import datetime as dt
import json

import httpx
import pytest

from instrument_adoption.coverage import LABEL_FULL_TEXT, coverage_by_year, verify_fields
from instrument_adoption.europepmc import EuropePMC
from instrument_adoption.lookup import lookup_product
from instrument_adoption.registry import load_registry
from instrument_adoption.saved_samples import read_sample, save_sample, show_sample
from instrument_adoption.sampling import SampledPaper, SampleResult
from lstools_common.config import ConfigError

from .conftest import SAMPLE_CSV, FakeEuropePMC, make_http
from .test_registry import HEADERS, write_csv
from .test_sampling import GOOD_XML

# ---- coverage ---------------------------------------------------------------------

TOTAL, FT_Y, OA_Y, OA_N_FT = 1000, 600, 500, 0


def coverage_counts(q):
    """Fake Europe PMC that behaves like the real fields."""
    if "BOGUS" in q:
        return 0
    if "HAS_FT:Y AND OPEN_ACCESS:Y" in q:
        return OA_Y
    if "HAS_FT:Y" in q:
        return FT_Y
    if "HAS_FT:N" in q:
        return TOTAL - FT_Y
    if "OPEN_ACCESS:Y" in q:
        return OA_Y
    if "OPEN_ACCESS:N" in q:
        return TOTAL - OA_Y
    return TOTAL


def epmc_for(count_for):
    fake = FakeEuropePMC(count_for)
    return EuropePMC(make_http(fake, max_retries=0)), fake


def test_field_check_passes_with_consistent_fields():
    epmc, fake = epmc_for(coverage_counts)
    check = verify_fields(epmc, 2023)
    assert check.ok, check.problems
    assert "PUB_YEAR:2023 AND NOT SRC:PPR AND HAS_FT:N" in fake.queries


def test_field_check_fails_when_a_field_is_unknown():
    # Unknown fields give 0, not an error: simulate HAS_FT being unknown.
    epmc, _ = epmc_for(lambda q: 0 if "HAS_FT" in q else coverage_counts(q))
    check = verify_fields(epmc, 2023)
    assert not check.ok and any("returned 0" in p for p in check.problems)


def test_field_check_fails_when_y_plus_n_is_not_total():
    epmc, _ = epmc_for(lambda q: 1 if "OPEN_ACCESS:N" in q else coverage_counts(q))
    assert any("OPEN_ACCESS:Y + OPEN_ACCESS:N" in p for p in verify_fields(epmc, 2023).problems)


def test_coverage_per_year_queries_share_and_wording():
    epmc, fake = epmc_for(coverage_counts)
    res = coverage_by_year(epmc, [2022, 2023], check_year=2023, partial_years={2023})
    assert [y.year for y in res.years] == [2022, 2023]
    y = res.years[0]
    assert (y.total, y.full_text, y.open_access, y.open_access_share) == (1000, 600, 500, 0.8333)
    assert res.years[1].partial and not res.years[0].partial
    assert y.outcomes["full_text"]["query"] == "PUB_YEAR:2022 AND NOT SRC:PPR AND HAS_FT:Y"
    assert y.outcomes["open_access"]["query"] == \
        "PUB_YEAR:2022 AND NOT SRC:PPR AND HAS_FT:Y AND OPEN_ACCESS:Y"
    assert res.labels["full_text"] == LABEL_FULL_TEXT == "papers whose full text Europe PMC holds"
    text = json.dumps(res.to_dict()).lower()
    assert "all papers" not in text
    assert res.provenance["method_version"] == "1.1"


def test_coverage_not_reported_when_field_check_fails():
    epmc, fake = epmc_for(lambda q: 0 if "OPEN_ACCESS" in q else coverage_counts(q))
    res = coverage_by_year(epmc, [2022], check_year=2023)
    assert res.years == [] and "Coverage not reported" in res.notes[0]


def test_coverage_unavailable_year_is_none_not_zero():
    def count_for(q):
        if "PUB_YEAR:2022" in q and "HAS_FT:Y" in q:
            return httpx.Response(500)
        return coverage_counts(q)
    epmc, _ = epmc_for(count_for)
    y = coverage_by_year(epmc, [2022], check_year=2023).years[0]
    assert y.full_text is None and y.open_access is None and y.open_access_share is None
    assert y.outcomes["full_text"]["status"] == "unavailable"


# ---- lookup ------------------------------------------------------------------------

ROWS = [
    # name, ready, variant, checked by, as-of
    ("Aurora", "Y", "Cytek Aurora", "SP", "2026-11-20"),
    ("Northern Lights", "N", "", "", ""),
    ("FACSymphony A5", "Y", "", "", ""),
    ("Symphony A5", "N", "FACSymphony A5", "", ""),
]


def registry_csv(tmp_path):
    rows = [{"Platform / product name": name, "Company (owner today)": "Co",
             "Name variant 1": variant, "Ready for server 1? - formula": ready,
             "Checked by": checked, "As-of date": asof}
            for name, ready, variant, checked, asof in ROWS]
    return write_csv(tmp_path / "reg.csv", rows)


def test_missing_checked_by_column_warns(tmp_path):
    headers = [h for h in HEADERS if h != "Checked by"]
    path = write_csv(tmp_path / "r.csv", [{"Platform / product name": "X",
                     "Ready for server 1? - formula": "Y"}], headers=headers)
    load = load_registry(path)
    assert load.products[0].checked_by == ""
    assert any("'Checked by' not found" in w for w in load.warnings)


def test_ready_only_by_default_and_all_rows_on_request(tmp_path):
    path = registry_csv(tmp_path)
    assert [p.name for p in load_registry(path).products] == ["Aurora", "FACSymphony A5"]
    everything = load_registry(path, include_not_ready=True).products
    assert [(p.name, p.ready) for p in everything] == [
        ("Aurora", True), ("Northern Lights", False), ("FACSymphony A5", True),
        ("Symphony A5", False)]
    aurora = everything[0]
    assert (aurora.checked_by, aurora.as_of_date) == ("SP", "2026-11-20")


@pytest.mark.parametrize("name, status, message", [
    ("Aurora", "ready", "in Registry, checked"),
    ("aurora", "ready", "in Registry, checked"),
    ("Cytek™ Aurora", "ready", "in Registry, checked"),      # variant, TM stripped
    ("Northern Lights", "not_yet_checked", "in Registry, not yet checked"),
    ("Aurora CS", "not_in_registry", "not in Registry"),       # no partial matching
    ("Auror", "not_in_registry", "not in Registry"),           # no fuzzy matching
    ("", "not_in_registry", "not in Registry"),
    ("FACSymphony A5", "several_rows", "in Registry more than once; not choosing one"),
])
def test_lookup(tmp_path, name, status, message):
    products = load_registry(registry_csv(tmp_path), include_not_ready=True).products
    r = lookup_product(name, products)
    assert (r.status, r.message) == (status, message)
    assert (r.product is not None) == (status == "ready")


def test_lookup_several_rows_lists_all(tmp_path):
    products = load_registry(registry_csv(tmp_path), include_not_ready=True).products
    r = lookup_product("FACSymphony A5", products)
    assert [(m["name"], m["matched_on"], m["ready"]) for m in r.matches] == [
        ("FACSymphony A5", "name", True), ("Symphony A5", "variant 'FACSymphony A5'", False)]


def test_sample_csv_has_checked_by_columns_blank():
    load = load_registry(SAMPLE_CSV)
    assert len(load.products) == 5 and load.warnings == []
    assert (load.products[0].checked_by, load.products[0].as_of_date) == ("", "")


# ---- saved samples -------------------------------------------------------------------

def sample_result():
    r = SampleResult(product="Aurora", which="strict", year=None, years_searched=None, seed=1,
                     query='METHODS:"Cytek Aurora" AND NOT SRC:PPR', population=3616,
                     n_requested=2)
    r.papers = [SampledPaper("strict", "MED", "111", "PMC111", europepmc_url="u"),
                SampledPaper("strict", "PMC", "PMC222", None, europepmc_url="u")]
    return r


def test_save_writes_required_fields_and_never_overwrites(tmp_path):
    day = lambda: dt.date(2026, 11, 23)  # noqa: E731
    p1 = save_sample(sample_result(), tmp_path, today=day)
    p2 = save_sample(sample_result(), tmp_path, today=day)
    assert p1.name == "Aurora_strict_seed1_2026-11-23.json"
    assert p2.name == "Aurora_strict_seed1_2026-11-23_2.json"
    rec = json.loads(p1.read_text())
    assert {k: rec[k] for k in ("product", "set", "seed", "date", "set_size")} == {
        "product": "Aurora", "set": "strict", "seed": 1, "date": "2026-11-23", "set_size": 3616}
    assert rec["papers"] == [{"source": "MED", "id": "111", "pmcid": "PMC111"},
                             {"source": "PMC", "id": "PMC222", "pmcid": None}]


def test_samples_dir_from_env_and_no_default(tmp_path, monkeypatch):
    with pytest.raises(ConfigError):
        save_sample(sample_result())
    monkeypatch.setenv("INSTRUMENT_SAMPLES_DIR", str(tmp_path / "samples"))
    assert save_sample(sample_result()).parent == tmp_path / "samples"


def test_failed_sample_is_not_saved(tmp_path):
    r = sample_result()
    r.population = None
    with pytest.raises(ValueError):
        save_sample(r, tmp_path)


def test_show_loads_by_id_without_searching(tmp_path, aurora):
    path = save_sample(sample_result(), tmp_path)
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/fullTextXML"):
            return httpx.Response(200, text=GOOD_XML)
        q = request.url.params["query"]
        assert request.url.params["resultType"] == "lite", "must not re-run the search"
        ext = q.split()[0].split(":")[1]
        return httpx.Response(200, json={"hitCount": 1, "resultList": {"result": [
            {"id": ext, "source": "MED", "title": f"T{ext}", "pmcid": f"PMC{ext}",
             "isOpenAccess": "Y"}]}})

    shown = show_sample(path, aurora, epmc=EuropePMC(make_http(handler)))
    assert [p.id for p in shown.papers] == ["111", "PMC222"]
    assert shown.population == 3616 and shown.seed == 1
    assert all("Cytek Aurora" in p.quote for p in shown.papers)
    assert any("loaded by ID" in n for n in shown.notes)


def test_show_refuses_other_product(tmp_path):
    from instrument_adoption.registry import Product
    path = save_sample(sample_result(), tmp_path)
    with pytest.raises(ValueError):
        show_sample(path, Product(name="ID7000", company="Sony"), epmc=None)


def test_read_sample_rejects_non_sample(tmp_path):
    bad = tmp_path / "x.json"
    bad.write_text("{}")
    with pytest.raises(ValueError):
        read_sample(bad)
