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
