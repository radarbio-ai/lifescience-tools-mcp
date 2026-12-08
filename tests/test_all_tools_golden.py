"""With the publisher unset, every tool's output, tools/list and the server instructions are
unchanged, field by field (tests/all_tools_unset_golden.json; see tests/all_tools_golden.py).

Compared piece by piece, so a failure names what differs: the instructions, the tools list,
the set of case names, then each case by name."""

from __future__ import annotations

import json

import pytest

from .all_tools_golden import GOLDEN, capture

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def test_all_tools_unset_output_matches_the_golden_file(tmp_path):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    actual = await capture(tmp_path)
    assert actual["instructions"] == golden["instructions"], "server instructions differ"
    assert actual["tools_list"] == golden["tools_list"], "tools list differs"
    assert sorted(actual["cases"]) == sorted(golden["cases"]), "case names differ"
    for name, want in golden["cases"].items():
        assert actual["cases"][name] == want, f"case differs: {name!r}"


# ---- Part 4: the regenerated golden file grows by the company tool only ---------------------

def test_golden_instructions_are_the_old_text_plus_the_company_text():
    from adoption_mcp import tools
    from adoption_mcp.server import REGISTRY_TEXTS

    from .company_fakes import COMPANY_TEXT_UNSET
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert golden["instructions"] == (f"{REGISTRY_TEXTS.server} {COMPANY_TEXT_UNSET} "
                                      f"{tools.REPORTING_RULES}")


def test_golden_lists_the_company_tool_and_no_company_case():
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert [t["name"] for t in golden["tools_list"]] == [
        "compare_platforms", "count_platform_adoption", "get_adoption_evidence",
        "get_company_reported_results", "get_price_evidence", "lookup_registry_product"]
    assert len(golden["cases"]) == 34
    assert not any(c["tool"] == "get_company_reported_results" for c in golden["cases"].values())
