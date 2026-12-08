"""Company list loader and exact-name lookup (company reported results, Part 1).

The sample file (data/companies_sample.csv) has the Dec08 workbook's header and instruction
row; its four rows are written by hand (no row is copied from the workbook).
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from company_results.companies import (
    COL_COMPANY, COL_FILER_COVERS_FROM, COL_NOTES, COL_SEC_FILER_NAME, CompaniesError,
    load_companies, lookup_company,
)
from company_results.settings import ENV_COMPANIES_CSV
from lstools_common.config import ConfigError

SAMPLE = Path(__file__).resolve().parent.parent / "data" / "companies_sample.csv"

HEADERS = [
    "Company", "Parent company", "Ticker", "Exchange", "Public / Private / Subsidiary",
    "SEC CIK (of the filer)", "Files with SEC? - formula", "CIK 10-digit - formula",
    "HQ country", "Investor relations URL", "Newsroom / press release URL",
    "Name variants (old names, abbreviations)", "Legal entity names (as on government awards)",
    "Ambiguous name? (Y/N)", "On watchlist? (Y/N)", "Priority (1-3)", "Source URL for this row",
    "As-of date", "Checked by", "Ready for server 3? - formula", "Notes / doubts",
    "Filer covers this business from", "SEC filer name",
]
INSTRUCTION = (["you fill in"] * 6 + ["formula - do not edit"] * 2 + ["you fill in"] * 4
               + ["NEW - you fill in"] + ["you fill in"] * 6
               + ["formula - do not edit", "you fill in", "", ""])

CIK = "SEC CIK (of the filer)"
PARENT = "Parent company"
VARIANTS = "Name variants (old names, abbreviations)"
READY = "Ready for server 3? - formula"
LEGAL = "Legal entity names (as on government awards)"

BECKMAN_NOTE = ("Figures come from Danaher's SEC filings. Unless a quoted line names Beckman "
                "Coulter, none of them is revenue of Beckman Coulter.")


def row(company, *, parent="", variants="", cik="", ready="Y", **extra):
    return {COL_COMPANY: company, PARENT: parent, VARIANTS: variants, CIK: cik, READY: ready,
            **extra}


def write_csv(path: Path, rows, *, headers=HEADERS, instruction=INSTRUCTION, bom=False,
              lineterminator="\r\n") -> Path:
    with path.open("w", newline="", encoding="utf-8-sig" if bom else "utf-8") as fh:
        w = csv.writer(fh, lineterminator=lineterminator)
        w.writerow(headers)
        # cells are found by the header name without its extra spaces
        plain = [" ".join(h.split()) for h in headers]
        if instruction is not None:
            w.writerow([instruction[HEADERS.index(h)] if h in HEADERS else "" for h in plain])
        for r in rows:
            w.writerow([r.get(h, "") for h in plain])
    return path


def sample():
    return load_companies(SAMPLE).companies


def by_name(companies, name):
    return next(c for c in companies if c.name == name)


# ---- sample file ------------------------------------------------------------------------

def test_sample_header_and_instruction_row_match_dec08():
    with SAMPLE.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        assert next(reader) == HEADERS
        assert next(reader) == INSTRUCTION
        rows = list(reader)
    assert [r[0] for r in rows] == ["Cytek Biosciences", "Beckman Coulter", "Miltenyi Biotec",
                                    "Bio-Rad Laboratories"]
    assert all(r[HEADERS.index(COL_NOTES)] == "" for r in rows)


# ---- loader -----------------------------------------------------------------------------

def test_loads_sample():
    load = load_companies(SAMPLE)
    assert load.warnings == []
    cytek, beckman, miltenyi, biorad = load.companies
    assert (cytek.name, cytek.row_number, cytek.cik, cytek.ready) == (
        "Cytek Biosciences", 3, "1831915", True)
    assert cytek.variants == ("Cytek",) and cytek.parent == ""
    assert (beckman.parent, beckman.cik, beckman.row_number) == ("Danaher", "313616", 4)
    assert (miltenyi.cik, miltenyi.ready) == ("", True)
    assert (biorad.cik, biorad.ready, biorad.row_number) == ("12208", False, 6)


def test_reads_columns_by_header_name(tmp_path):
    shuffled = list(reversed(HEADERS))
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", variants="Acme", cik="42")],
                     headers=shuffled)
    (acme,) = load_companies(path).companies
    assert (acme.name, acme.variants, acme.cik, acme.ready) == ("Acme Bio", ("Acme",), "42", True)


def test_headers_with_extra_spaces_tolerated(tmp_path):
    spaced = [f"  {h.replace(' ', '   ')}  " for h in HEADERS]
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", variants="Acme", cik="42")],
                     headers=spaced)
    load = load_companies(path)
    assert [(c.name, c.variants, c.cik, c.ready, c.row_number) for c in load.companies] == [
        ("Acme Bio", ("Acme",), "42", True, 3)]
    assert load.warnings == []


def test_skips_instruction_row(tmp_path):
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", cik="42")])
    load = load_companies(path)
    assert [c.name for c in load.companies] == ["Acme Bio"]
    assert load.companies[0].row_number == 3
    assert load.warnings == []


def test_row2_without_instruction_markers_is_kept_with_warning(tmp_path):
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", cik="42")], instruction=None)
    load = load_companies(path)
    assert [(c.name, c.row_number) for c in load.companies] == [("Acme Bio", 2)]
    assert any("row 2" in w for w in load.warnings)


def test_notes_column_never_read(tmp_path):
    notes = "Cytek Biosciences, merged? \"unbalanced"
    path = write_csv(tmp_path / "c.csv", [
        row("Acme Bio", cik="42", **{COL_NOTES: notes}),
        {COL_NOTES: "Cytek Biosciences"},  # a row with only a note is not a company
    ])
    load = load_companies(path)
    assert [c.name for c in load.companies] == ["Acme Bio"]
    assert "Cytek" not in repr(load)
    assert lookup_company("Cytek Biosciences", load.companies).status == "not_in_list"


def test_loads_without_notes_column(tmp_path):
    headers = [h for h in HEADERS if h != COL_NOTES]
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", cik="42")], headers=headers)
    assert [c.name for c in load_companies(path).companies] == ["Acme Bio"]


def test_legal_entity_names_not_read(tmp_path):
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", cik="42", **{LEGAL: "ACME BIO INC"})])
    companies = load_companies(path).companies
    assert "ACME BIO INC" not in repr(companies)
    assert lookup_company("ACME BIO INC", companies).status == "not_in_list"


def test_formula_columns_not_read(tmp_path):
    # "Files with SEC?" saying Y does not make a row without a CIK a filer
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", **{
        "Files with SEC? - formula": "Y", "CIK 10-digit - formula": "0000000042"})])
    (acme,) = load_companies(path).companies
    assert acme.cik == ""
    assert lookup_company("Acme Bio", [acme]).status == "no_sec_filer"


@pytest.mark.parametrize("missing", ["Company", "Parent company", CIK, VARIANTS, READY])
def test_missing_required_column_raises(tmp_path, missing):
    headers = [h for h in HEADERS if h != missing]
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio")], headers=headers)
    with pytest.raises(CompaniesError, match=missing.split(" (")[0].split("?")[0]):
        load_companies(path)


def test_empty_file_raises(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text("", encoding="utf-8")
    with pytest.raises(CompaniesError):
        load_companies(path)


def test_bom_and_crlf_tolerated(tmp_path):
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", cik="42")], bom=True)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert [c.name for c in load_companies(path).companies] == ["Acme Bio"]
    lf = write_csv(tmp_path / "lf.csv", [row("Acme Bio", cik="42")], lineterminator="\n")
    assert [c.name for c in load_companies(lf).companies] == ["Acme Bio"]


def test_variants_split_on_comma_and_stripped(tmp_path):
    path = write_csv(tmp_path / "c.csv", [
        row("Acme Bio", variants=" Acme ,Acme Biosciences,  , Acme™ Labs,", cik="42")])
    (acme,) = load_companies(path).companies
    assert acme.variants == ("Acme", "Acme Biosciences", "Acme Labs")


def test_text_cleaned_like_the_registry(tmp_path):
    path = write_csv(tmp_path / "c.csv", [
        row("  Acme®   Bio ", parent=" Big Co™ ", cik=" 42 ")])
    (acme,) = load_companies(path).companies
    assert (acme.name, acme.parent, acme.cik) == ("Acme Bio", "Big Co", "42")


def test_ready_yes_variants(tmp_path):
    path = write_csv(tmp_path / "c.csv", [
        row("A", cik="1", ready="Y"), row("B", cik="2", ready="yes"),
        row("C", cik="3", ready="N"), row("D", cik="4", ready="")])
    assert [c.ready for c in load_companies(path).companies] == [True, True, False, False]


def test_row_without_company_skipped(tmp_path):
    path = write_csv(tmp_path / "c.csv", [row(""), row("Acme Bio", cik="42")])
    assert [(c.name, c.row_number) for c in load_companies(path).companies] == [("Acme Bio", 4)]


# ---- decision 5: optional SEC filer columns -----------------------------------------------

def test_optional_filer_columns_read_from_sample():
    companies = sample()
    assert by_name(companies, "Cytek Biosciences").sec_filer_name == "Cytek Biosciences, Inc."
    assert by_name(companies, "Beckman Coulter").sec_filer_name == "DANAHER CORP /DE/"
    assert by_name(companies, "Bio-Rad Laboratories").sec_filer_name == "BIO-RAD LABORATORIES, INC."
    assert by_name(companies, "Miltenyi Biotec").sec_filer_name == ""
    assert all(c.filer_covers_from == "" for c in companies)


def test_optional_filer_columns_filled(tmp_path):
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", cik="42", **{
        COL_SEC_FILER_NAME: "ACME HOLDINGS INC", COL_FILER_COVERS_FROM: "2011-06-30"})])
    (acme,) = load_companies(path).companies
    assert (acme.sec_filer_name, acme.filer_covers_from) == ("ACME HOLDINGS INC", "2011-06-30")


@pytest.mark.parametrize("missing", [COL_SEC_FILER_NAME, COL_FILER_COVERS_FROM])
def test_optional_filer_column_missing_is_none_without_warning(tmp_path, missing):
    headers = [h for h in HEADERS if h != missing]
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", cik="42", **{
        COL_SEC_FILER_NAME: "ACME HOLDINGS INC", COL_FILER_COVERS_FROM: "2011-06-30"})],
        headers=headers)
    load = load_companies(path)
    (acme,) = load.companies
    attr = "sec_filer_name" if missing == COL_SEC_FILER_NAME else "filer_covers_from"
    assert getattr(acme, attr) is None
    assert load.warnings == []


def test_optional_filer_columns_do_not_change_lookup(tmp_path):
    # no behaviour yet: a filer name without a CIK is still no_sec_filer, and the filer name
    # is not a name to look up
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", **{COL_SEC_FILER_NAME: "ACME INC"})])
    companies = load_companies(path).companies
    assert lookup_company("Acme Bio", companies).status == "no_sec_filer"
    assert lookup_company("ACME INC", companies).status == "not_in_list"


# ---- settings / environment variable ------------------------------------------------------

def test_env_variable_name():
    assert ENV_COMPANIES_CSV == "COMPANY_LIST_CSV"


def test_env_unset_raises_no_sample_fallback():
    with pytest.raises(ConfigError, match="COMPANY_LIST_CSV"):
        load_companies()


def test_env_set_is_read(monkeypatch):
    monkeypatch.setenv("COMPANY_LIST_CSV", str(SAMPLE))
    assert [c.name for c in load_companies().companies][0] == "Cytek Biosciences"


def test_explicit_path_wins_over_env(monkeypatch, tmp_path):
    monkeypatch.setenv("COMPANY_LIST_CSV", str(tmp_path / "nope.csv"))
    assert len(load_companies(SAMPLE).companies) == 4


def test_missing_file_message_names_variable_not_path(monkeypatch, tmp_path):
    missing = tmp_path / "secret_folder" / "companies.csv"
    monkeypatch.setenv("COMPANY_LIST_CSV", str(missing))
    with pytest.raises(CompaniesError) as exc:
        load_companies()
    assert "COMPANY_LIST_CSV" in str(exc.value)
    assert "secret_folder" not in str(exc.value)


def test_env_example_lists_company_list_csv():
    env_example = (Path(__file__).resolve().parent.parent / ".env.example").read_text("utf-8")
    assert "\nCOMPANY_LIST_CSV=\n" in env_example


# ---- lookup: exact match ------------------------------------------------------------------

def test_lookup_exact_company():
    r = lookup_company("Cytek Biosciences", sample())
    assert r.status == "ready"
    assert r.company.name == "Cytek Biosciences"
    assert r.matches == [{"row": 3, "company": "Cytek Biosciences", "matched_on": "company"}]


def test_lookup_ignores_case_spaces_tm_r():
    for query in ("  cytek™  BIOSCIENCES ", "Cytek® Biosciences"):
        assert lookup_company(query, sample()).status == "ready", query


def test_lookup_variant():
    r = lookup_company("cytek", sample())
    assert r.status == "ready" and r.company.name == "Cytek Biosciences"
    assert r.matches[0]["matched_on"] == "variant 'Cytek'"


@pytest.mark.parametrize("query", ["Cytek Bio", "Biosciences", "Beckman Coulter, Inc.",
                                   "BioRad", "Bio Rad Laboratories", "Cytek Biosciences Inc"])
def test_lookup_no_partial_or_punctuation_match(query):
    r = lookup_company(query, sample())
    assert (r.status, r.company, r.matches) == ("not_in_list", None, [])


@pytest.mark.parametrize("query", ["", "   ", "™"])
def test_lookup_empty_query_not_in_list(query):
    assert lookup_company(query, sample()).status == "not_in_list"


def test_lookup_no_sec_filer():
    r = lookup_company("Miltenyi Biotec", sample())
    assert r.status == "no_sec_filer" and r.company is None
    assert r.matches == [{"row": 5, "company": "Miltenyi Biotec", "matched_on": "company"}]


def test_lookup_not_yet_checked():
    r = lookup_company("Bio-Rad", sample())
    assert r.status == "not_yet_checked" and r.company is None
    assert r.matches[0]["row"] == 6


def test_lookup_returns_query_as_given():
    assert lookup_company("  cytek ", sample()).query == "  cytek "


# ---- decision 4: match order -------------------------------------------------------------

def test_lookup_parent_used_when_no_company_or_variant_matches():
    r = lookup_company("danaher", sample())
    assert r.status == "ready" and r.company.name == "Beckman Coulter"
    assert r.matches == [{"row": 4, "company": "Beckman Coulter", "matched_on": "parent 'Danaher'"}]


def test_company_match_beats_parent_match(tmp_path):
    path = write_csv(tmp_path / "c.csv", [
        row("Beckman Coulter", parent="Danaher", cik="313616"),
        row("Danaher", cik="313616"),
    ])
    r = lookup_company("Danaher", load_companies(path).companies)
    assert r.status == "ready" and r.company.name == "Danaher"
    assert [m["row"] for m in r.matches] == [4]


def test_variant_match_beats_parent_match(tmp_path):
    path = write_csv(tmp_path / "c.csv", [
        row("Beckman Coulter", parent="Danaher", cik="313616"),
        row("Danaher Corporation", variants="Danaher", cik="313616"),
    ])
    r = lookup_company("Danaher", load_companies(path).companies)
    assert r.company.name == "Danaher Corporation"


def test_two_rows_same_variant_several_matches(tmp_path):
    path = write_csv(tmp_path / "c.csv", [
        row("Acme Bio", variants="Acme", cik="1"), row("Acme Labs", variants="Acme", cik="2")])
    r = lookup_company("acme", load_companies(path).companies)
    assert r.status == "several_matches" and r.company is None and r.parent_note is None
    assert r.matches == [
        {"row": 3, "company": "Acme Bio", "matched_on": "variant 'Acme'"},
        {"row": 4, "company": "Acme Labs", "matched_on": "variant 'Acme'"},
    ]


def test_company_of_one_row_and_variant_of_another_several_matches(tmp_path):
    path = write_csv(tmp_path / "c.csv", [
        row("Acme", cik="1"), row("Acme Labs", variants="Acme", cik="2")])
    r = lookup_company("Acme", load_companies(path).companies)
    assert r.status == "several_matches"
    assert [m["matched_on"] for m in r.matches] == ["company", "variant 'Acme'"]


def test_two_rows_same_parent_several_matches(tmp_path):
    path = write_csv(tmp_path / "c.csv", [
        row("Beckman Coulter", parent="Danaher", cik="313616"),
        row("Leica Biosystems", parent="Danaher", cik="313616"),
    ])
    r = lookup_company("Danaher", load_companies(path).companies)
    assert r.status == "several_matches" and r.company is None and r.parent_note is None
    assert [(m["company"], m["matched_on"]) for m in r.matches] == [
        ("Beckman Coulter", "parent 'Danaher'"), ("Leica Biosystems", "parent 'Danaher'")]


def test_name_and_variant_of_same_row_count_once(tmp_path):
    path = write_csv(tmp_path / "c.csv", [row("Acme", variants="ACME, acme", cik="1")])
    r = lookup_company("acme", load_companies(path).companies)
    assert r.status == "ready" and len(r.matches) == 1
    assert r.matches[0]["matched_on"] == "company"


# ---- status order: not_in_list, several_matches, no_sec_filer, not_yet_checked, ready -----

def test_several_matches_beats_no_sec_filer(tmp_path):
    path = write_csv(tmp_path / "c.csv", [
        row("Acme Bio", variants="Acme"), row("Acme Labs", variants="Acme")])
    assert lookup_company("Acme", load_companies(path).companies).status == "several_matches"


def test_no_sec_filer_beats_not_yet_checked(tmp_path):
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", cik="", ready="N")])
    assert lookup_company("Acme Bio", load_companies(path).companies).status == "no_sec_filer"


def test_no_sec_filer_beats_ready():
    miltenyi = by_name(sample(), "Miltenyi Biotec")
    assert miltenyi.ready is True
    assert lookup_company("Miltenyi", sample()).status == "no_sec_filer"


# ---- decision 3: parent note on every lookup of a row with a parent ------------------------

@pytest.mark.parametrize("query", ["Beckman Coulter", "beckman", "Danaher"])
def test_parent_note_on_company_variant_and_parent_lookups(query):
    r = lookup_company(query, sample())
    assert r.status == "ready" and r.company.name == "Beckman Coulter"
    assert r.parent_note == BECKMAN_NOTE


def test_no_parent_note_without_parent():
    assert lookup_company("Cytek Biosciences", sample()).parent_note is None


def test_parent_note_uses_cells_as_cleaned(tmp_path):
    path = write_csv(tmp_path / "c.csv", [row("Acme™ Bio", parent=" Big  Co ", cik="7")])
    r = lookup_company("acme bio", load_companies(path).companies)
    assert r.parent_note == ("Figures come from Big Co's SEC filings. Unless a quoted line names "
                             "Acme Bio, none of them is revenue of Acme Bio.")


@pytest.mark.parametrize("cik,ready,status", [("", "Y", "no_sec_filer"),
                                              ("7", "N", "not_yet_checked")])
def test_parent_note_also_when_not_ready(tmp_path, cik, ready, status):
    path = write_csv(tmp_path / "c.csv", [row("Acme Bio", parent="Big Co", cik=cik, ready=ready)])
    r = lookup_company("Big Co", load_companies(path).companies)
    assert r.status == status
    assert r.parent_note == ("Figures come from Big Co's SEC filings. Unless a quoted line names "
                             "Acme Bio, none of them is revenue of Acme Bio.")


def test_no_parent_note_when_not_in_list():
    assert lookup_company("Sysmex", sample()).parent_note is None


# ---- Part 2: load names its file; CIK checked and padded by cik10() -----------------------
# (cik10 is imported inside the tests so the Part 1 tests above still run before it exists)

def test_load_result_names_file_only(tmp_path):
    assert load_companies(SAMPLE).source_file == "companies_sample.csv"
    path = write_csv(tmp_path / "my list.csv", [row("Acme Bio", cik="42")])
    name = load_companies(path).source_file
    assert name == "my list.csv"
    assert "/" not in name and "\\" not in name and str(tmp_path) not in name


@pytest.mark.parametrize("cik,padded", [("1831915", "0001831915"), ("313616", "0000313616"),
                                        ("12208", "0000012208"), ("0001831915", "0001831915"),
                                        ("1234567890", "1234567890")])
def test_cik10_pads_digits(cik, padded):
    from company_results.companies import cik10
    assert cik10(cik) == padded


@pytest.mark.parametrize("cik", ["", "12-208", "CIK123", "12 208", "12345678901", "1831915.0",
                                 "١٢٣"])  # last: Arabic-Indic digits, which str.isdigit accepts
def test_cik10_rejects_non_digits_and_too_long(cik):
    from company_results.companies import cik10
    assert cik10(cik) is None


def test_cik10_leaves_company_cik_as_written():
    from company_results.companies import cik10
    cytek = by_name(sample(), "Cytek Biosciences")
    assert cytek.cik == "1831915" and cik10(cytek.cik) == "0001831915"
