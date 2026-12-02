"""The Registry's "Product Type" column as the loader reads it: exact header, values kept as
written, no warning when the column is absent."""

from instrument_adoption.registry import COL_PRODUCT_TYPE, load_registry

from .test_registry import HEADERS, write_csv
from .test_sample_registry import sample_without_product_type

WITH_TYPE = HEADERS + ["Product Type"]


def rows():
    return [
        {"Platform / product name": "Aurora", "Company (owner today)": "Cytek",
         "Ready for server 1? - formula": "Y", "Product Type": "Instrument"},
        {"Platform / product name": "Cytek Reagents", "Company (owner today)": "Cytek",
         "Product Type": " consumable "},
        {"Platform / product name": "Northern Lights", "Company (owner today)": "Cytek",
         "Product Type": ""},
    ]


def test_header_constant_is_exact():
    assert COL_PRODUCT_TYPE == "Product Type"


def test_product_type_is_read(tmp_path):
    load = load_registry(write_csv(tmp_path / "r.csv", rows(), headers=WITH_TYPE),
                         include_not_ready=True)
    assert load.has_product_type is True
    assert [p.product_type for p in load.products] == ["Instrument", "consumable", ""]
    assert load.warnings == []


def test_missing_column_is_silent_and_recorded(tmp_path):
    # The sample now has the column; this checks a copy without it.
    load = load_registry(sample_without_product_type(tmp_path / "no_type.csv"))
    assert load.has_product_type is False
    assert load.warnings == []
    assert all(p.product_type == "" for p in load.products)


def test_lower_case_t_is_not_the_column(tmp_path):
    load = load_registry(write_csv(tmp_path / "r.csv", rows(), headers=HEADERS + ["Product type"]),
                         include_not_ready=True)
    assert load.has_product_type is False


def test_instruction_row_still_skipped(tmp_path):
    load = load_registry(write_csv(tmp_path / "r.csv", rows(), headers=WITH_TYPE),
                         include_not_ready=True)
    assert [p.name for p in load.products] == ["Aurora", "Cytek Reagents", "Northern Lights"]


def test_registry_info_dict_is_unchanged(tmp_path):
    load = load_registry(write_csv(tmp_path / "r.csv", rows(), headers=WITH_TYPE))
    assert set(load.info.to_dict()) == {"file", "is_sample", "product_rows", "ready_rows", "label"}
