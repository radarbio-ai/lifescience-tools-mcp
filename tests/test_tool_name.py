"""The lookup tool is named lookup_product, with the publisher unset and set; the old name
appears nowhere a model or reader sees it (tools/list, instructions, any tool output,
README.md). With the publisher contactable, "registry" (any case) appears nowhere at all:
no exception for the tool name. Offline."""

from __future__ import annotations

import json

import pytest
from mcp import Client

from adoption_mcp.server import build_server

from . import all_tools_golden
from . import test_price_tool as price_t
from .test_mcp_server import call, env_dirs, make_deps, text  # noqa: F401 (env_dirs: fixture)
from .test_publisher import publisher
from .test_publisher_hide import (  # noqa: F401 (canary: fixture)
    CANARY_CASES,
    REGISTRY_WORD,
    _canary_price_deps,
    canary,
)
from .test_readme import README

NEW = "lookup_product"
OLD = "lookup_" + "registry_product"     # in pieces: a grep for the old name skips this file
TOOLS = {NEW, "count_platform_adoption", "get_adoption_evidence", "compare_platforms",
         "get_price_evidence", "get_company_reported_results"}

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _renamed(tool: str) -> str:
    return NEW if tool == OLD else tool


def _deps(env_dirs, public: bool):
    deps = make_deps(env_dirs)
    return publisher(deps) if public else deps


async def _listed(deps) -> str:
    async with Client(build_server(deps)) as c:
        listed = [t.model_dump(by_alias=True) for t in (await c.list_tools()).tools]
        return json.dumps(listed, ensure_ascii=False) + " " + c.instructions


@pytest.mark.parametrize("public", [False, True])
async def test_tools_list_names_lookup_product(env_dirs, public):
    async with Client(build_server(_deps(env_dirs, public))) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == TOOLS
    assert NEW in names and OLD not in names


@pytest.mark.parametrize("public", [False, True])
async def test_old_name_not_in_tools_list_or_instructions(env_dirs, public):
    blob = await _listed(_deps(env_dirs, public))
    assert OLD not in blob


@pytest.mark.parametrize("public", [False, True])
async def test_lookup_product_answers_under_the_new_name(env_dirs, public):
    deps = _deps(env_dirs, public)
    for name in ("Aurora", "Aurora C", "ID7000", "Twin"):
        r = await call(deps, NEW, {"name": name})
        assert not r.is_error, text(r)
        assert OLD not in text(r) + json.dumps(r.structured_content, ensure_ascii=False)
    r = await call(deps, NEW, {"name": " "})
    assert r.is_error and text(r) == f"Error executing tool {NEW}: name is empty"


async def test_old_name_not_in_any_unset_output(tmp_path, monkeypatch):
    """Every case of the unset golden capture, called by the new name."""
    cases = [(key, kind, _renamed(tool), args) for key, kind, tool, args
             in all_tools_golden.CASES]
    monkeypatch.setattr(all_tools_golden, "CASES", cases)
    out = await all_tools_golden.capture(tmp_path)
    assert OLD not in json.dumps(out, ensure_ascii=False)
    assert out["cases"]["lookup empty name"]["text"] == (
        f"Error executing tool {NEW}: name is empty")
    assert not out["cases"]["lookup Aurora"]["is_error"]


async def test_publisher_set_no_registry_anywhere_not_even_the_tool_name(canary, tmp_path):
    """Every canary case (lookup, count, compare, evidence, price), tools/list and the
    instructions: no "registry" in any case, with no exception for the tool name."""
    reg, notype, samples, verdicts = canary
    deps = publisher(make_deps((reg, samples, verdicts)))
    leaks = {}
    for tool, args in CANARY_CASES:
        tool = _renamed(tool)
        if tool == "get_price_evidence:notype":
            r = await price_t.call(_canary_price_deps(tmp_path / "pn", notype), args)
        elif tool == "get_price_evidence":
            r = await price_t.call(_canary_price_deps(tmp_path / "p", reg), args)
        else:
            r = await call(deps, tool, args)
        if tool == NEW and args["name"].strip():
            assert not r.is_error, text(r)
        blob = text(r) + " " + json.dumps(r.structured_content, ensure_ascii=False)
        if REGISTRY_WORD.search(blob) or OLD in blob:
            leaks[f"{tool} {json.dumps(args)}"] = blob[:300]
    blob = await _listed(deps)
    if REGISTRY_WORD.search(blob):
        leaks["tools/list + instructions"] = REGISTRY_WORD.findall(blob)
    assert not leaks, json.dumps(leaks, indent=1)


def test_readme_names_lookup_product_not_the_old_name():
    assert OLD not in README
    assert f"| `{NEW}` |" in README
