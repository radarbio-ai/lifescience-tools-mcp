"""get_price_evidence through the MCP in-memory client. Offline."""

from __future__ import annotations

import datetime as dt
import json

import pytest
from mcp import Client

from adoption_mcp import price_tools
from adoption_mcp.deps import Deps
from adoption_mcp.server import build_server
from instrument_adoption.europepmc import EuropePMC
from lstools_common.cache import Cache
from price_evidence.usaspending import USAspending

from .conftest import (
    FakeClock,
    FakeUSAspending,
    detail_body,
    make_http,
    search_row,
)
from .test_mcp_server import MAC_HOME, Fake
from .test_registry import HEADERS, write_csv
from .test_sample_registry import sample_without_product_type

TODAY = dt.date(2026, 11, 27)
NOW = dt.datetime(2026, 11, 27, 10, 0, tzinfo=dt.timezone.utc)
WITH_TYPE = HEADERS + ["Product Type"]

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def rows():
    y = {"Ready for server 1? - formula": "Y"}
    inst = {"Product Type": "Instrument"}
    return [
        {"Platform / product name": "Aurora", "Company (owner today)": "Cytek Biosciences",
         "Name variant 1": "Cytek Aurora", "Ambiguous name? (Y/N)": "Y",
         "Must appear with (for ambiguous names)": '"Cytek"', "Checked by": "SP",
         "As-of date": "2026-11-23", **y, **inst},
        {"Platform / product name": "ID7000", "Company (owner today)": "Sony", **inst},
        {"Platform / product name": "Cytek Reagents", "Company (owner today)": "Cytek",
         "Product Type": "Consumable"},
        {"Platform / product name": "Untyped Thing", "Company (owner today)": "X"},
        {"Platform / product name": "Twin A", "Company (owner today)": "X",
         "Name variant 1": "Twin", **inst},
        {"Platform / product name": "Twin B", "Company (owner today)": "X",
         "Name variant 1": "Twin", **inst},
    ]


AURORA_ROW = search_row("75N93023P01165", "CYTEK AURORA 4 LASER FLOW CYTOMETER")
AURORA_GID = AURORA_ROW["generated_internal_id"]


def make_deps(tmp_path, *, registry=None, fake=None, clock=None, usaspending=True,
              price_handcheck_dir=None):
    reg = registry or write_csv(tmp_path / "registry.csv", rows(), headers=WITH_TYPE)
    clock = clock or FakeClock()
    fake = fake or FakeUSAspending(
        {"Cytek Aurora": {"contracts": [AURORA_ROW]}, "ID7000": {}},
        {AURORA_GID: detail_body(AURORA_GID, 247248.34)})
    usa = (USAspending(make_http(fake, clock, max_retries=0), Cache(None), clock=lambda: NOW)
           if usaspending else None)
    deps = Deps(epmc=EuropePMC(make_http(Fake(), clock, max_retries=0), Cache(None)),
                registry_path=reg, today=lambda: TODAY, monotonic=clock, usaspending=usa,
                price_handcheck_dir=price_handcheck_dir)
    return deps, fake


async def call(deps, args, **kw):
    async with Client(build_server(deps)) as c:
        return await c.call_tool("get_price_evidence", args, **kw)


def text(result) -> str:
    return " ".join(getattr(b, "text", "") for b in result.content)


async def test_tool_is_listed_read_only_and_open_world(tmp_path):
    deps, _ = make_deps(tmp_path)
    async with Client(build_server(deps)) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    t = tools["get_price_evidence"]
    assert t.title and t.description
    assert t.annotations.read_only_hint is True and t.annotations.open_world_hint is True


async def test_found_for_a_ready_instrument(tmp_path):
    deps, _ = make_deps(tmp_path)
    out = (await call(deps, {"product": "Aurora"})).structured_content
    assert out["product"] == "Aurora" and out["names_status"] == "names checked"
    assert out["contracts"]["status"] == "found"
    assert out["contracts"]["records"][0]["amount"]["award_total_total_obligation"] == 247248.34
    assert out["time_limit_seconds"] == 45 and out["complete"] is True


async def test_price_tool_output_has_reporting_rules_and_kept_by_class(tmp_path):
    from adoption_mcp.tools import REPORTING_RULES
    deps, _ = make_deps(tmp_path)
    out = (await call(deps, {"product": "Aurora"})).structured_content
    assert out["reporting_rules"] == REPORTING_RULES
    assert out["contracts"]["kept_by_class"]["instrument only"] == 1
    assert out["grants"]["kept_by_class"] == {"instrument only": 0, "bundled": 0, "service": 0,
                                              "accessory / consumable": 0, "unclear": 0}


async def test_price_tool_class_accuracy_not_hand_checked_when_unset(tmp_path):
    deps, _ = make_deps(tmp_path)
    acc = (await call(deps, {"product": "Aurora"})).structured_content["class_accuracy"]
    for s in ("non_service_contracts", "grants", "service_contracts"):
        assert acc[s] == [{"status": "not_hand_checked",
                           "text": "not hand-checked (PRICE_HANDCHECK_DIR is not set)"}]


async def test_price_tool_class_accuracy_compares_with_current_class(tmp_path):
    from .test_price_class_accuracy import row, sample_for, write_folder
    rows = [row("Aurora", "contract", "75N93023P01165", "unclear", "y"),
            row("Aurora", "contract", "A-S-0", "service", "y")]
    folder = write_folder(tmp_path, rows, sample=sample_for(rows, pool_size=58))
    deps, _ = make_deps(tmp_path, price_handcheck_dir=folder)
    out = (await call(deps, {"product": "Aurora"})).structured_content
    ns = out["class_accuracy"]["non_service_contracts"][0]
    assert ns["status"] == "measured" and (ns["correct"], ns["checked"]) == (1, 1)
    assert "measured on price 1.3; current method price 1.4" in ns["text"]
    assert ns["text"].endswith("; 1 of the 1 records in this check has a different class "
                               "under price 1.4; its verdict was on the price 1.3 class")
    sv = out["class_accuracy"]["service_contracts"][0]
    assert sv["not_in_current_list"] == 1
    assert sv["text"].endswith("; 1 of the 1 records in this check is not in the current list")
    assert out["contracts"]["records"][0]["class_basis"] == "automatic (rules); see class_accuracy"
    dumped = json.dumps(out)
    assert str(tmp_path) not in dumped and "CANARY" not in dumped


def test_from_env_reads_price_handcheck_dir(tmp_path, monkeypatch):
    from adoption_mcp import deps as deps_mod
    reg = write_csv(tmp_path / "registry.csv", rows(), headers=WITH_TYPE)
    folder = tmp_path / "hc"
    folder.mkdir()
    monkeypatch.setenv("INSTRUMENT_REGISTRY_CSV", str(reg))
    monkeypatch.setenv("PRICE_HANDCHECK_DIR", str(folder))
    assert deps_mod.from_env().price_handcheck_dir == folder.resolve()
    monkeypatch.delenv("PRICE_HANDCHECK_DIR")
    assert deps_mod.from_env().price_handcheck_dir is None


async def test_ready_n_instrument_is_allowed_and_labelled(tmp_path):
    deps, _ = make_deps(tmp_path)
    out = (await call(deps, {"product": "ID7000"})).structured_content
    assert out["names_status"] == "names not yet checked"
    assert out["contracts"]["status"] == "nothing_found"


async def test_zorblax_is_refused_as_not_in_registry_without_a_call(tmp_path):
    deps, fake = make_deps(tmp_path)
    r = await call(deps, {"product": "Zorblax"})
    assert r.is_error and "'Zorblax': not in Registry" in text(r)
    assert fake.requests == []


async def test_non_instrument_is_refused(tmp_path):
    deps, fake = make_deps(tmp_path)
    r = await call(deps, {"product": "Cytek Reagents"})
    assert r.is_error
    assert "Product Type is 'Consumable'" in text(r) and "Product Type = Instrument" in text(r)
    assert fake.requests == []


async def test_empty_product_type_is_refused(tmp_path):
    deps, _ = make_deps(tmp_path)
    r = await call(deps, {"product": "Untyped Thing"})
    assert r.is_error and "Product Type is empty" in text(r)


async def test_registry_without_the_column_is_refused_naming_the_header(tmp_path):
    reg = write_csv(tmp_path / "old.csv", rows(), headers=HEADERS)
    deps, fake = make_deps(tmp_path, registry=reg)
    r = await call(deps, {"product": "Aurora"})
    assert r.is_error
    assert 'no "Product Type" column' in text(r)
    assert "no row can be confirmed as an instrument" in text(r)
    assert fake.requests == []


async def test_registry_without_product_type_column_is_refused(tmp_path):
    # The sample now has the column; this checks a copy without it.
    deps, _ = make_deps(tmp_path, registry=sample_without_product_type(tmp_path / "no_type.csv"))
    r = await call(deps, {"product": "Aurora"})
    assert r.is_error and 'no "Product Type" column' in text(r)


async def test_several_rows_are_refused(tmp_path):
    deps, _ = make_deps(tmp_path)
    r = await call(deps, {"product": "Twin"})
    assert r.is_error and "more than once" in text(r)


async def test_progress_says_usaspending(tmp_path):
    deps, _ = make_deps(tmp_path)
    seen = []

    async def progress(p, total, message):
        seen.append((p, message))
    await call(deps, {"product": "Aurora"}, progress_callback=progress)
    assert seen and seen[0] == (1, "USAspending request 1")


async def test_no_local_path_in_the_output(tmp_path):
    deps, _ = make_deps(tmp_path)
    out = (await call(deps, {"product": "Aurora"})).structured_content
    dumped = json.dumps(out)
    assert str(tmp_path) not in dumped and MAC_HOME not in dumped


async def test_unexpected_error_is_never_bare(tmp_path, monkeypatch):
    deps, _ = make_deps(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("kaput")
    monkeypatch.setattr(price_tools, "get_price_evidence", boom)
    r = await call(deps, {"product": "Aurora"})
    # the SDK may prefix "Error executing tool <name>: "
    assert r.is_error and text(r).endswith("internal error (RuntimeError): kaput")


async def test_missing_fetcher_is_refused(tmp_path):
    deps, _ = make_deps(tmp_path, usaspending=False)
    r = await call(deps, {"product": "Aurora"})
    assert r.is_error and "USAspending is not configured" in text(r)


async def test_time_limit_gives_incomplete_and_call_again(tmp_path):
    clock = FakeClock()

    def slow(request, body):  # every USAspending request takes 3 s
        clock.now += 3.0
    fake = FakeUSAspending({"Cytek Aurora": {"contracts": [AURORA_ROW]}},
                           {AURORA_GID: detail_body(AURORA_GID, 247248.34)}, override=slow)
    deps, _ = make_deps(tmp_path, fake=fake, clock=clock)
    args = {"product": "Aurora", "time_limit_seconds": 5}
    out = (await call(deps, args)).structured_content
    assert out["complete"] is False and "Call again" in out["next_step"]
    for _ in range(5):
        out = (await call(deps, args)).structured_content
        if out["complete"]:
            break
    assert out["complete"] is True
