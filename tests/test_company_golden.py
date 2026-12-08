"""get_company_reported_results output, tools/list entry and instructions, both modes, are
unchanged, piece by piece (tests/company_golden.json; see tests/company_golden.py)."""

from __future__ import annotations

import json

import pytest

from .company_golden import CASES, GOLDEN, PUBLIC, UNSET, capture

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_company_golden_file_exists():
    assert GOLDEN.is_file(), (f"{GOLDEN.name} is missing: after the build, run "
                              "uv run python -m tests.company_golden --write and review it")


async def test_company_output_matches_the_golden_file(tmp_path):
    if not GOLDEN.is_file():
        pytest.fail(f"{GOLDEN.name} is missing")
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    actual = await capture(tmp_path)
    assert actual["instructions"] == golden["instructions"], "instructions differ"
    assert actual["tools_list"] == golden["tools_list"], "tools/list entry differs"
    assert sorted(actual["cases"]) == sorted(golden["cases"]), "case names differ"
    for name, want in golden["cases"].items():
        assert actual["cases"][name] == want, f"case differs: {name!r}"


def test_golden_covers_every_case_in_both_modes():
    if not GOLDEN.is_file():
        pytest.fail(f"{GOLDEN.name} is missing")
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert sorted(golden["cases"]) == sorted(f"{m}: {c[0]}" for m in (UNSET, PUBLIC)
                                             for c in CASES)
