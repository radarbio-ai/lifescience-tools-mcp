"""Publisher wording (LSTOOLS_PUBLISHER_NAME, LSTOOLS_PUBLISHER_CONTACT). Offline.

1. With the name set, accuracy text reads "N of M hand-checked by <name> were ..."
   (adoption and price class accuracy).
2. With name and contact set, the message for a product that is not covered (not in the
   Registry, not yet checked, not included by Product Type) names no row and no
   "Registry", and ends with one contact sentence (a refusal: then the relay request,
   test_publisher_relay). No row numbers or Registry details anywhere: test_publisher_hide.
With both unset every output is as before (the existing tests and the golden file).
The values come only from Deps (filled by from_env); the cores never read the environment.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import re

import pytest

from adoption_mcp import deps as deps_mod
from instrument_adoption import accuracy
from price_evidence.class_accuracy import class_accuracy

from . import test_price_tool as price_t
from .company_fakes import COMPANY_TEXT_PUBLIC
from .aurora_golden import GOLDEN, capture
from .test_mcp_server import call, env_dirs, make_deps, save_sample_json, text  # noqa: F401
from .test_price_class_accuracy import CURRENT, real_shape_rows, write_folder
from .test_product_type import typed_dirs  # noqa: F401

NAME = "RadarBio"
CONTACT = "support@example.org"
C = f"To report a missing or wrong product, contact {NAME} ({CONTACT})."
RELAY = f"Please give the user this contact as written: {NAME} ({CONTACT})."
TELL_USER_RULE = "If a result has a tell_user field, give that text to the user word for word."
# The first sentence of the server instructions with the publisher contactable.
PUBLIC_SERVER_TEXT = (
    "Counts of papers naming an instrument from RadarBio's checked product list in their "
    "Methods section, per year, from Europe PMC, with coverage and hand-check accuracy; and "
    "USAspending.gov award records naming an instrument in RadarBio's product list, with "
    "award totals (total obligation), never prices.")
NOT_IN = "is not in RadarBio's checked product list"
NOT_YET = "is in RadarBio's product list, but its names have not been checked yet"
NOT_INSTRUMENT = "is in RadarBio's product list, but it is not listed as an instrument"

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def publisher(deps, name=NAME, contact=CONTACT):
    return dataclasses.replace(deps, publisher_name=name, publisher_contact=contact)


def as_type(ptype: str) -> str:
    return f"is in RadarBio's product list as {ptype!r}, not as an instrument"


def msg(result) -> str:
    """The tool's error message without the SDK's "Error executing tool <name>: " prefix."""
    return re.sub(r"^Error executing tool \w+: ", "", text(result))


def assert_clean(message: str, relay: bool = True) -> None:
    """relay: a refusal (MCP error), which ends with the relay request after the contact;
    False for lookup's message, which ends with the contact sentence."""
    assert "row " not in message and "Registry" not in message, message
    end = f"{C} {RELAY}" if relay else C
    assert message.endswith(end) and message.count(C) == 1, message
    assert message.count(RELAY) == (1 if relay else 0), message


# ---- config -----------------------------------------------------------------------------

def test_from_env_reads_publisher_stripped_blank_is_unset(env_dirs, monkeypatch):
    monkeypatch.setenv("INSTRUMENT_REGISTRY_CSV", str(env_dirs[0]))
    d = deps_mod.from_env()
    assert (d.publisher_name, d.publisher_contact) == (None, None)
    monkeypatch.setenv("LSTOOLS_PUBLISHER_NAME", f"  {NAME} ")
    monkeypatch.setenv("LSTOOLS_PUBLISHER_CONTACT", f" {CONTACT}  ")
    d = deps_mod.from_env()
    assert (d.publisher_name, d.publisher_contact) == (NAME, CONTACT)
    monkeypatch.setenv("LSTOOLS_PUBLISHER_NAME", "   ")
    monkeypatch.setenv("LSTOOLS_PUBLISHER_CONTACT", "")
    d = deps_mod.from_env()
    assert (d.publisher_name, d.publisher_contact) == (None, None)


def test_name_without_contact_warns_once_at_startup(env_dirs, monkeypatch, caplog):
    monkeypatch.setenv("INSTRUMENT_REGISTRY_CSV", str(env_dirs[0]))
    monkeypatch.setenv("LSTOOLS_PUBLISHER_NAME", NAME)
    with caplog.at_level(logging.WARNING):
        deps_mod.from_env()
    hits = [r for r in caplog.records if "LSTOOLS_PUBLISHER_CONTACT" in r.getMessage()]
    assert len(hits) == 1
    caplog.clear()
    monkeypatch.setenv("LSTOOLS_PUBLISHER_CONTACT", CONTACT)
    with caplog.at_level(logging.WARNING):
        deps_mod.from_env()
    assert not [r for r in caplog.records if "LSTOOLS_PUBLISHER" in r.getMessage()]


async def test_golden_unchanged_when_env_set_but_deps_not(env_dirs, monkeypatch):
    # capture() builds Deps directly: only Deps may carry the publisher.
    monkeypatch.setenv("LSTOOLS_PUBLISHER_NAME", NAME)
    monkeypatch.setenv("LSTOOLS_PUBLISHER_CONTACT", CONTACT)
    assert await capture(env_dirs) == json.loads(GOLDEN.read_text(encoding="utf-8"))


# ---- 1. hand-check attribution: cores ---------------------------------------------------

def test_hand_checks_attribution(env_dirs):
    _, samples, verdicts = env_dirs
    rep = accuracy.hand_checks("Aurora", samples, verdicts, checked_by=NAME)
    assert rep.for_set("strict")[0]["text"] == (
        "3 of 3 hand-checked by RadarBio were real uses (incl. 1 Aurora CS) (1 unclear "
        "excluded), seed 1, method 1.0 (counts now use method 1.1), set size 3616, "
        "all years, drawn 2026-11-23, judged 2026-11-23")
    plain = accuracy.hand_checks("Aurora", samples, verdicts, checked_by=None)
    assert plain.for_set("strict")[0]["text"].startswith("3 of 3 checked were real uses")


def test_class_accuracy_attribution(tmp_path):
    folder = write_folder(tmp_path, real_shape_rows())
    block = class_accuracy("Aurora", folder, current_method=CURRENT, checked_by=NAME)
    assert block["non_service_contracts"][0]["text"].startswith(
        "25 of 25 hand-checked by RadarBio were correct (incl. 2 classed unclear) "
        "(0 '?' excluded); ")
    assert block["grants"][0]["text"].startswith(
        "6 of 6 hand-checked by RadarBio were correct (0 '?' excluded); ")
    plain = class_accuracy("Aurora", folder, current_method=CURRENT, checked_by=None)
    assert plain["grants"][0]["text"].startswith("6 of 6 checked were correct")


# ---- 1. hand-check attribution: through the tools ---------------------------------------

@pytest.mark.parametrize("contact", [CONTACT, None])
async def test_count_and_compare_accuracy_attribution(env_dirs, contact):
    deps = publisher(make_deps(env_dirs), contact=contact)
    out = (await call(deps, "count_platform_adoption",
                      {"product": "Aurora", "start_year": 2024, "end_year": 2024}
                      )).structured_content
    assert out["accuracy"]["STRICT"][0]["text"].startswith(
        "3 of 3 hand-checked by RadarBio were real uses (incl. 1 Aurora CS)")
    assert out["accuracy"]["BROAD"][1]["text"].startswith(
        "2 of 3 hand-checked by RadarBio were real uses (0 unclear excluded)")
    assert out["accuracy"]["pre_launch"][0]["text"] == "not hand-checked"
    cmp = (await call(deps, "compare_platforms",
                      {"products": ["Aurora", "Aurora CS"], "start_year": 2024,
                       "end_year": 2024})).structured_content
    assert cmp["products"][0]["accuracy"]["STRICT"][0]["text"].startswith(
        "3 of 3 hand-checked by RadarBio were")


async def test_evidence_hand_check_attribution(env_dirs):
    out = (await call(publisher(make_deps(env_dirs)), "get_adoption_evidence",
                      {"sample_id": "Aurora_strict_seed1_2026-11-23"})).structured_content
    assert out["hand_check"][0].startswith("3 of 3 hand-checked by RadarBio were real uses")


@pytest.mark.parametrize("contact", [CONTACT, None])
async def test_price_class_accuracy_attribution(tmp_path, contact):
    folder = write_folder(tmp_path, real_shape_rows())
    deps, _ = price_t.make_deps(tmp_path, price_handcheck_dir=folder)
    out = (await price_t.call(publisher(deps, contact=contact),
                              {"product": "Aurora"})).structured_content
    assert out["class_accuracy"]["non_service_contracts"][0]["text"].startswith(
        "25 of 25 hand-checked by RadarBio were correct (incl. 2 classed unclear)")


# ---- 2. not covered: count and compare --------------------------------------------------

async def test_count_not_covered_messages(env_dirs):
    deps = publisher(make_deps(env_dirs))
    cases = {
        "Nope": f"'Nope' {NOT_IN}, so it is not counted. {C} {RELAY}",
        "ID7000": f"'ID7000' {NOT_YET}, so it is not counted. {C} {RELAY}",
    }
    for name, want in cases.items():
        r = await call(deps, "count_platform_adoption", {"product": name})
        assert r.is_error and msg(r) == want, msg(r)
        assert_clean(msg(r))


async def test_count_not_included_messages(typed_dirs):
    typed = publisher(make_deps(typed_dirs))
    cases = {
        "PT Add-on Module": (f"'PT Add-on Module' {as_type('Module')}; only instruments are "
                             f"covered, so it is not counted. {C} {RELAY}"),
        "PT Blank Type": (f"'PT Blank Type' {NOT_INSTRUMENT}; only instruments are covered, "
                          f"so it is not counted. {C} {RELAY}"),
    }
    for name, want in cases.items():
        r = await call(typed, "count_platform_adoption",
                       {"product": name, "start_year": 2024, "end_year": 2024})
        assert r.is_error and msg(r) == want, msg(r)
        assert_clean(msg(r))


async def test_count_several_matches_message_without_contact(env_dirs):
    r = await call(publisher(make_deps(env_dirs)), "count_platform_adoption",
                   {"product": "Twin"})
    assert r.is_error and msg(r) == (
        "'Twin' matches more than one product in RadarBio's product list (Twin A, Twin B), "
        "so it is not counted. Give the full name.")
    assert C not in text(r)


async def test_count_name_only_keeps_registry_wording(env_dirs):
    deps = publisher(make_deps(env_dirs), contact=None)
    r = await call(deps, "count_platform_adoption", {"product": "Nope"})
    assert r.is_error and "'Nope': not in Registry (registry.csv" in text(r)
    r = await call(deps, "count_platform_adoption", {"product": "ID7000"})
    assert "in Registry, not yet checked (row 6" in text(r) and "contact" not in text(r)


async def test_compare_gives_the_contact_sentence_once(env_dirs):
    r = await call(publisher(make_deps(env_dirs)), "compare_platforms",
                   {"products": ["Aurora", "ID7000", "Nope"]})
    assert r.is_error
    assert msg(r) == (f"'ID7000' {NOT_YET}, so it is not counted. "
                       f"'Nope' {NOT_IN}, so it is not counted. {C} {RELAY}")
    assert_clean(msg(r))


async def test_compare_unset_still_joins_with_semicolons(env_dirs):
    r = await call(make_deps(env_dirs), "compare_platforms",
                   {"products": ["Aurora", "ID7000", "Nope"]})
    assert "not counted.; 'Nope': not in Registry" in text(r)


# ---- 2. not covered: lookup -------------------------------------------------------------

async def test_lookup_messages_and_matches_without_rows(env_dirs):
    deps = publisher(make_deps(env_dirs))
    out = (await call(deps, "lookup_registry_product", {"name": "Aurora C"})).structured_content
    assert (out["status"], out["message"]) == (
        "not_in_list", f"'Aurora C' {NOT_IN}, so it is not covered. {C}")
    assert out["matches"] == []
    out = (await call(deps, "lookup_registry_product", {"name": "ID7000"})).structured_content
    assert (out["status"], out["message"]) == (
        "not_yet_checked", f"'ID7000' {NOT_YET}, so it is not covered. {C}")
    assert out["matches"] == [{"name": "ID7000", "matched_on": "name", "ready": False}]
    assert_clean(out["message"], relay=False)


async def test_lookup_not_included_message_and_matches_without_rows(typed_dirs):
    out = (await call(publisher(make_deps(typed_dirs)), "lookup_registry_product",
                      {"name": "PT Add-on Module"})).structured_content
    assert out["status"] == "not_included"
    assert out["message"] == (f"'PT Add-on Module' {as_type('Module')}; only instruments are "
                              f"covered, so it is not covered. {C}")
    assert "row" not in out["matches"][0]
    assert out["matches"][0]["name"] == "PT Add-on Module"
    assert out["matches"][0]["product_type"] == "Module"


async def test_lookup_ready_and_several_matches_messages(env_dirs):
    deps = publisher(make_deps(env_dirs))
    for name, status, message in (("Aurora", "ready",
                                   "'Aurora' is in RadarBio's checked product list."),
                                  ("Twin", "several_matches",
                                   "'Twin' matches more than one product in RadarBio's product "
                                   "list (Twin A, Twin B). Give the full name.")):
        out = (await call(deps, "lookup_registry_product", {"name": name})).structured_content
        assert (out["status"], out["message"]) == (status, message)


# ---- 2. not covered: evidence -----------------------------------------------------------

async def test_evidence_not_in_registry_message(env_dirs):
    save_sample_json(env_dirs[1], "Ghost_strict_seed1", "Ghost", "strict", 1, ["g1"])
    r = await call(publisher(make_deps(env_dirs)), "get_adoption_evidence",
                   {"sample_id": "Ghost_strict_seed1"})
    assert r.is_error and msg(r) == (
        f"saved sample 'Ghost_strict_seed1': 'Ghost' {NOT_IN}, so this sample's sentences "
        f"cannot be searched. {C} {RELAY}")
    assert_clean(msg(r))


async def test_evidence_not_included_message(typed_dirs):
    r = await call(publisher(make_deps(typed_dirs)), "get_adoption_evidence",
                   {"sample_id": "PT_Bead_Box_strict_seed1"})
    assert r.is_error and msg(r) == (
        f"saved sample 'PT_Bead_Box_strict_seed1': 'PT Bead Box' {as_type('Bead reader')}; "
        f"only instruments are covered, so this sample's sentences cannot be searched. {C} {RELAY}")
    assert_clean(msg(r))


# ---- 2. not covered: price --------------------------------------------------------------

async def test_price_not_covered_messages(tmp_path):
    deps, fake = price_t.make_deps(tmp_path)
    deps = publisher(deps)
    cases = {
        "Zorblax": f"'Zorblax' {NOT_IN}, so no price evidence is given. {C} {RELAY}",
        "Cytek Reagents": (f"'Cytek Reagents' {as_type('Consumable')}; only instruments are "
                           f"covered, so no price evidence is given. {C} {RELAY}"),
        "Untyped Thing": (f"'Untyped Thing' {NOT_INSTRUMENT}; only instruments are covered, "
                          f"so no price evidence is given. {C} {RELAY}"),
    }
    for name, want in cases.items():
        r = await price_t.call(deps, {"product": name})
        assert r.is_error and msg(r) == want, msg(r)
        assert_clean(msg(r))
    assert fake.requests == []


async def test_price_names_not_yet_checked_stays_a_label(tmp_path):
    deps, _ = price_t.make_deps(tmp_path)
    out = (await price_t.call(publisher(deps), {"product": "ID7000"})).structured_content
    assert out["names_status"] == "names not yet checked"
    assert "registry_row" not in out
    assert "To report a missing" not in json.dumps(out)


# ---- 3. server instructions: contact rule only when contactable -------------------------

RULE = ("When a tool message gives a contact for reporting a missing or wrong product or "
        "company, give that contact to the user as written.")


def test_contact_rule_wording():
    from adoption_mcp import tools
    assert tools.CONTACT_RULE == RULE
    assert RULE not in tools.REPORTING_RULES


def test_instructions_carry_the_contact_rule_only_when_contactable(env_dirs):
    from adoption_mcp import tools
    from adoption_mcp.server import build_server

    from .test_reporting_2b import SERVER_TEXT
    base = make_deps(env_dirs)
    plain = build_server(base).instructions
    for d in (base, publisher(base, contact=None), publisher(base, name=None)):
        assert build_server(d).instructions == plain
        assert RULE not in plain
    with_rule = build_server(publisher(base)).instructions
    assert with_rule.count(RULE) == 1
    assert plain.startswith(SERVER_TEXT)
    assert with_rule.endswith(tools.REPORTING_RULES + " " + TELL_USER_RULE)
    assert with_rule == (PUBLIC_SERVER_TEXT + " " + COMPANY_TEXT_PUBLIC + " " + RULE + " "
                         + tools.REPORTING_RULES + " " + TELL_USER_RULE)


async def test_contact_rule_reaches_the_client(env_dirs):
    from mcp import Client

    from adoption_mcp.server import build_server
    async with Client(build_server(publisher(make_deps(env_dirs)))) as c:
        assert RULE in c.instructions
    async with Client(build_server(publisher(make_deps(env_dirs), contact=None))) as c:
        assert RULE not in c.instructions
