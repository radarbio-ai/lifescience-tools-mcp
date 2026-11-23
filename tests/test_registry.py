import csv

import pytest

from instrument_adoption.registry import (
    REQUIRED_COLUMNS,
    RegistryError,
    clean_text,
    load_registry,
    parse_must_appear,
)
from lstools_common.config import ConfigError

from .conftest import SAMPLE_CSV

HEADERS = [
    "Platform / product name", "Company (owner today)", "Subcategory", "Technology type",
    "Name variant 1", "Name variant 2", "Name variant 3", "Name variant 4",
    "Ambiguous name? (Y/N)", "Must appear with (for ambiguous names)",
    "PubMed search string - formula", "Status", "Launch year", "FDA regulated? (Y/N)",
    "Priority (1-3)", "Primary source URL", "As-of date", "Checked by",
    "Ready for server 1? - formula", "Notes / doubts",
]
INSTRUCTION = ["you fill in"] * len(HEADERS)


def write_csv(path, rows, headers=HEADERS, instruction=True, encoding="utf-8"):
    with path.open("w", newline="", encoding=encoding) as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        if instruction:
            w.writerow(INSTRUCTION)
        for r in rows:
            w.writerow([r.get(h, "") for h in headers])
    return path


def test_sample_csv_loads_five_products():
    load = load_registry(SAMPLE_CSV)
    names = [p.name for p in load.products]
    assert names == ["Aurora", "ID7000", "CytoFLEX", "Attune NxT", "FACSymphony A5"]
    assert load.warnings == []


def test_sample_aurora_row():
    aurora = load_registry(SAMPLE_CSV).products[0]
    assert aurora.company == "Cytek Biosciences"
    assert aurora.variants == ("Cytek Aurora",)
    assert aurora.ambiguous is True
    assert aurora.must_appear_with == ("Cytek",)
    assert aurora.row_number == 3


def test_path_from_env(monkeypatch):
    monkeypatch.setenv("INSTRUMENT_REGISTRY_CSV", str(SAMPLE_CSV))
    assert len(load_registry().products) == 5


def test_env_unset_raises():
    with pytest.raises(ConfigError):
        load_registry()


def test_missing_file_raises(tmp_path):
    with pytest.raises(RegistryError):
        load_registry(tmp_path / "nope.csv")


def test_only_ready_y_rows_used(tmp_path):
    path = write_csv(tmp_path / "r.csv", [
        {"Platform / product name": "A", "Ready for server 1? - formula": "Y"},
        {"Platform / product name": "B", "Ready for server 1? - formula": "N"},
        {"Platform / product name": "C", "Ready for server 1? - formula": ""},
        {"Platform / product name": "D", "Ready for server 1? - formula": " y "},
    ])
    assert [p.name for p in load_registry(path).products] == ["A", "D"]


def test_trademark_symbols_stripped(tmp_path):
    path = write_csv(tmp_path / "r.csv", [{
        "Platform / product name": "CytoFLEX™",
        "Name variant 1": "Attune® NxT",
        "Ready for server 1? - formula": "Y",
    }])
    p = load_registry(path).products[0]
    assert p.name == "CytoFLEX"
    assert p.variants == ("Attune NxT",)


def test_columns_read_by_header_name_any_order_bom_and_whitespace(tmp_path):
    reordered = list(reversed(HEADERS))
    messy = ["  " + h.replace(" ", "  ") + " " for h in reordered]
    path = tmp_path / "r.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(messy)
        w.writerow(INSTRUCTION)
        row = {"Platform / product name": "Aurora", "Name variant 1": "Cytek Aurora",
               "Ready for server 1? - formula": "Y", "Launch year": "2017"}
        w.writerow([row.get(h, "") for h in reordered])
    p = load_registry(path).products[0]
    assert (p.name, p.variants, p.launch_year) == ("Aurora", ("Cytek Aurora",), 2017)


def test_missing_required_column_raises(tmp_path):
    headers = [h for h in HEADERS if h != "Launch year"]
    path = write_csv(tmp_path / "r.csv", [], headers=headers)
    with pytest.raises(RegistryError, match="Launch year"):
        load_registry(path)
    assert "Launch year" in REQUIRED_COLUMNS


def test_row2_not_instruction_is_kept_with_warning(tmp_path):
    path = write_csv(tmp_path / "r.csv", [
        {"Platform / product name": "A", "Ready for server 1? - formula": "Y"},
    ], instruction=False)
    load = load_registry(path)
    assert [p.name for p in load.products] == ["A"]
    assert any("row 2" in w for w in load.warnings)


def test_bad_launch_year_warns(tmp_path):
    path = write_csv(tmp_path / "r.csv", [
        {"Platform / product name": "A", "Launch year": "c. 2017",
         "Ready for server 1? - formula": "Y"},
        {"Platform / product name": "B", "Launch year": "2015.0",
         "Ready for server 1? - formula": "Y"},
    ])
    load = load_registry(path)
    assert [p.launch_year for p in load.products] == [None, 2015]
    assert any("Launch year" in w for w in load.warnings)


@pytest.mark.parametrize("cell, expected", [
    ('"Cytek"', ["Cytek"]),
    ('"Cytek"   ', ["Cytek"]),
    ('"Agilent" OR "ACEA Biosciences"', ["Agilent", "ACEA Biosciences"]),
    ('"Agilent" OR "ACEA Biosciences"  ', ["Agilent", "ACEA Biosciences"]),
    ("“Cytek”", ["Cytek"]),  # curly quotes from Google Sheets
    ("Cytek", ["Cytek"]),
    ("  Cytek Biosciences ", ["Cytek Biosciences"]),
    ("", []),
])
def test_parse_must_appear(cell, expected):
    terms, warnings = parse_must_appear(cell)
    assert terms == expected
    assert warnings == []


def test_parse_must_appear_unquoted_or_splits_with_warning():
    terms, warnings = parse_must_appear("Agilent OR ACEA")
    assert terms == ["Agilent", "ACEA"]
    assert warnings


def test_clean_text_nbsp_and_spaces():
    assert clean_text("  Attune  NxT™ ") == "Attune NxT"
