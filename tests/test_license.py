"""Licence files: LICENSE (Apache-2.0, official text), the README's License section,
THIRD_PARTY.md (outside sources of test data) and the pyproject licence fields."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text("utf-8")
HOLDER = "Copyright 2026 SAA Life Sciences Consulting LLC"
NO_NAME_RIGHT = "The license gives no right to use the RadarBio name."

# Files holding data from outside sources (inventory of 2026-12-08). Every SEC fixture is
# also named one by one, so a new fixture without an entry fails.
THIRD_PARTY_FILES = (
    "tests/fixtures/sec/",
    "tests/price_aurora_records.json",
    "tests/price_s10_grants.json",
    "tests/price15_descriptions.json",
    "tests/price15_aurora_golden.json",
    "tests/company_golden.json",
    "tests/test_sec_extract.py",
    "tests/test_price_classify.py",
    "tests/test_price15.py",
    "tests/test_price_evidence.py",
    "tests/test_price_siblings.py",
    "tests/test_must_appear_status.py",
    "tests/test_publisher_hide.py",
    "tests/test_price_textmatch.py",
    "README.md",
)


def license_section() -> str:
    assert "\n## License\n" in README
    rest = README.split("\n## License\n", 1)[1]
    return rest.split("\n## ", 1)[0]


def test_license_file_is_apache_2():
    lines = (ROOT / "LICENSE").read_text("utf-8").strip().splitlines()
    assert lines[0].strip() == "Apache License"
    assert lines[1].strip() == "Version 2.0, January 2004"


def test_readme_license_section():
    section = license_section()
    for phrase in (HOLDER, "Apache License 2.0", "`LICENSE`", "THIRD_PARTY.md", NO_NAME_RIGHT):
        assert phrase in section, phrase


def test_third_party_file_names_sources_and_files():
    text = (ROOT / "THIRD_PARTY.md").read_text("utf-8")
    for source in ("USAspending.gov", "SEC EDGAR", "Europe PMC"):
        assert source in text, source
    for name in THIRD_PARTY_FILES:
        assert f"`{name}`" in text, name
        assert (ROOT / name).exists(), name
    for f in sorted((ROOT / "tests" / "fixtures" / "sec").iterdir()):
        assert f"`{f.name}`" in text, f.name
    assert "not under the Apache License" in text
    assert "belong to the companies that issued them" in text


def test_third_party_list_is_not_in_the_fixture_folder():
    # test_sec_extract reads every file in tests/fixtures/sec
    assert not list((ROOT / "tests" / "fixtures" / "sec").glob("*.md"))


def test_pyproject_license_fields():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    project = data["project"]
    assert project["license"] == "Apache-2.0"
    assert project["license-files"] == ["LICENSE"]
    assert not any(c.startswith("License ::") for c in project.get("classifiers", []))
    assert data["build-system"]["requires"] == ["hatchling>=1.27"]


def test_readme_has_no_personal_first_name():
    assert "Smruti" not in README
