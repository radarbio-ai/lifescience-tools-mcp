"""Fix A: the request to relay the contact, in the tool output. Offline.

Only when the publisher is contactable (name and contact set):
1. Every refusal that ends with the contact sentence (count, compare, evidence, price) gets
   one more final sentence, once: "Please give the user this contact as written:
   <name> (<contact>)."
2. lookup_registry_product: not-in-list, not-yet-checked and not-included results get a
   tell_user field, the last key, equal to "message" (which is unchanged). A ready product
   and the several-rows result get none.
3. lookup_registry_product: every result gains reporting_rules, before tell_user.
4. A new last reporting rule, in every tool's reporting_rules and in the server
   instructions: "If a result has a tell_user field, give that text to the user word for
   word."
With the publisher unset or name only, output is unchanged (the golden files).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mcp import Client

from adoption_mcp import tools
from adoption_mcp.server import build_server

from . import test_price_tool as price_t
from .company_fakes import COMPANY_TEXT_PUBLIC
from .test_mcp_server import call, env_dirs, make_deps, save_sample_json, text  # noqa: F401
from .test_product_type import typed_dirs  # noqa: F401
from .test_publisher import (
    C,
    CONTACT,
    NAME,
    NOT_IN,
    NOT_YET,
    PUBLIC_SERVER_TEXT,
    RULE,
    as_type,
    msg,
    publisher,
)

RELAY = f"Please give the user this contact as written: {NAME} ({CONTACT})."
TELL_USER_RULE = "If a result has a tell_user field, give that text to the user word for word."
RULES_WITH_TELL = tools.REPORTING_RULES + " " + TELL_USER_RULE
README = (Path(__file__).resolve().parent.parent / "README.md").read_text("utf-8")

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ---- 1. relay sentence at the end of every refusal with a contact -----------------------

REFUSALS = [
    ("env", "count_platform_adoption", {"product": "Nope"}),
    ("env", "count_platform_adoption", {"product": "ID7000"}),
    ("typed", "count_platform_adoption",
     {"product": "PT Add-on Module", "start_year": 2024, "end_year": 2024}),
    ("typed", "count_platform_adoption",
     {"product": "PT Blank Type", "start_year": 2024, "end_year": 2024}),
    ("env", "compare_platforms", {"products": ["Aurora", "ID7000", "Nope"]}),
    ("env", "compare_platforms", {"products": ["Twin", "Nope", "ID7000"]}),
    ("env", "get_adoption_evidence", {"sample_id": "Ghost_strict_seed1"}),
    ("typed", "get_adoption_evidence", {"sample_id": "PT_Bead_Box_strict_seed1"}),
    ("price", "get_price_evidence", {"product": "Zorblax"}),
    ("price", "get_price_evidence", {"product": "Cytek Reagents"}),
    ("price", "get_price_evidence", {"product": "Untyped Thing"}),
]


def _deps(kind, request, tmp_path):
    if kind == "price":
        return price_t.make_deps(tmp_path)[0]
    dirs = request.getfixturevalue("env_dirs" if kind == "env" else "typed_dirs")
    if kind == "env":
        save_sample_json(dirs[1], "Ghost_strict_seed1", "Ghost", "strict", 1, ["g1"])
    return make_deps(dirs)


@pytest.mark.parametrize("kind,tool,args", REFUSALS,
                         ids=[f"{t}:{json.dumps(a)}" for _, t, a in REFUSALS])
async def test_relay_sentence_ends_every_refusal_with_a_contact(request, tmp_path, kind,
                                                                tool, args):
    deps = publisher(_deps(kind, request, tmp_path))
    r = await call(deps, tool, args)
    m = msg(r)
    assert r.is_error, m
    assert m.endswith(f"{C} {RELAY}"), m
    assert m.count(C) == 1 and m.count(RELAY) == 1, m


async def test_relay_sentence_exact_text_count_and_compare(env_dirs):
    deps = publisher(make_deps(env_dirs))
    r = await call(deps, "count_platform_adoption", {"product": "Nope"})
    assert msg(r) == f"'Nope' {NOT_IN}, so it is not counted. {C} {RELAY}"
    r = await call(deps, "compare_platforms", {"products": ["Aurora", "ID7000", "Nope"]})
    assert msg(r) == (f"'ID7000' {NOT_YET}, so it is not counted. "
                      f"'Nope' {NOT_IN}, so it is not counted. {C} {RELAY}")


@pytest.mark.parametrize("who", ["unset", "name only"])
async def test_no_relay_sentence_without_a_contactable_publisher(env_dirs, tmp_path, who):
    base = make_deps(env_dirs)
    deps = base if who == "unset" else publisher(base, contact=None)
    for tool, args in (("count_platform_adoption", {"product": "Nope"}),
                       ("compare_platforms", {"products": ["Aurora", "Nope"]})):
        r = await call(deps, tool, args)
        assert r.is_error and "Please give the user" not in text(r), text(r)
    pdeps = price_t.make_deps(tmp_path)[0]
    pdeps = pdeps if who == "unset" else publisher(pdeps, contact=None)
    r = await price_t.call(pdeps, {"product": "Zorblax"})
    assert r.is_error and "Please give the user" not in text(r), text(r)


async def test_no_relay_sentence_where_no_contact_is_given(env_dirs):
    # several rows: not a not-covered refusal, no contact sentence, so no relay (Fix B later)
    r = await call(publisher(make_deps(env_dirs)), "count_platform_adoption",
                   {"product": "Twin"})
    assert r.is_error and C not in text(r) and "Please give the user" not in text(r)


# ---- 2 and 3. lookup: tell_user (last key) and reporting_rules --------------------------

LOOKUP_NOT_COVERED = [
    ("env", "Aurora C", "not_in_list", f"'Aurora C' {NOT_IN}, so it is not covered. {C}"),
    ("env", "ID7000", "not_yet_checked", f"'ID7000' {NOT_YET}, so it is not covered. {C}"),
    ("typed", "PT Add-on Module", "not_included",
     f"'PT Add-on Module' {as_type('Module')}; only instruments are covered, so it is not "
     f"covered. {C}"),
]


@pytest.mark.parametrize("kind,name,status,message", LOOKUP_NOT_COVERED,
                         ids=[c[2] for c in LOOKUP_NOT_COVERED])
async def test_lookup_not_covered_has_tell_user_last(request, kind, name, status, message):
    dirs = request.getfixturevalue("env_dirs" if kind == "env" else "typed_dirs")
    r = await call(publisher(make_deps(dirs)), "lookup_registry_product", {"name": name})
    assert not r.is_error
    out = r.structured_content
    assert (out["status"], out["message"]) == (status, message)  # message unchanged
    assert out.get("tell_user") == message
    keys = list(out)
    assert keys[-1] == "tell_user", keys
    assert keys.index("reporting_rules") < keys.index("tell_user"), keys
    assert out["reporting_rules"] == RULES_WITH_TELL
    # the text block the client shows (JSON) also ends with tell_user
    assert list(json.loads(text(r)))[-1] == "tell_user"


@pytest.mark.parametrize("name", ["Aurora", "Twin"])
async def test_lookup_ready_and_several_rows_get_rules_but_no_tell_user(env_dirs, name):
    out = (await call(publisher(make_deps(env_dirs)), "lookup_registry_product",
                      {"name": name})).structured_content
    assert "tell_user" not in out
    assert out["reporting_rules"] == RULES_WITH_TELL


@pytest.mark.parametrize("who", ["unset", "name only"])
@pytest.mark.parametrize("name", ["Aurora", "Aurora C", "ID7000", "Twin"])
async def test_lookup_without_contactable_publisher_has_neither(env_dirs, who, name):
    base = make_deps(env_dirs)
    deps = base if who == "unset" else publisher(base, contact=None)
    out = (await call(deps, "lookup_registry_product", {"name": name})).structured_content
    assert "tell_user" not in out and "reporting_rules" not in out


# ---- 4. the tell_user rule: reporting_rules and server instructions ---------------------

async def test_tell_user_rule_is_the_last_rule_in_every_tool_when_contactable(env_dirs,
                                                                               tmp_path):
    deps = publisher(make_deps(env_dirs))
    count = (await call(deps, "count_platform_adoption",
                        {"product": "Aurora", "start_year": 2024, "end_year": 2024}
                        )).structured_content
    cmp = (await call(deps, "compare_platforms",
                      {"products": ["Aurora", "Aurora CS"], "start_year": 2024,
                       "end_year": 2024})).structured_content
    price = (await price_t.call(publisher(price_t.make_deps(tmp_path)[0]),
                                {"product": "Aurora"})).structured_content
    for out in (count, cmp, price):
        assert out["reporting_rules"] == RULES_WITH_TELL
        assert out["reporting_rules"].count(TELL_USER_RULE) == 1


@pytest.mark.parametrize("who", ["unset", "name only"])
async def test_reporting_rules_unchanged_without_contactable_publisher(env_dirs, tmp_path,
                                                                       who):
    base = make_deps(env_dirs)
    deps = base if who == "unset" else publisher(base, contact=None)
    count = (await call(deps, "count_platform_adoption",
                        {"product": "Aurora", "start_year": 2024, "end_year": 2024}
                        )).structured_content
    pdeps = price_t.make_deps(tmp_path)[0]
    pdeps = pdeps if who == "unset" else publisher(pdeps, contact=None)
    price = (await price_t.call(pdeps, {"product": "Aurora"})).structured_content
    for out in (count, price):
        assert out["reporting_rules"] == tools.REPORTING_RULES
        assert TELL_USER_RULE not in json.dumps(out)


def test_instructions_carry_the_tell_user_rule_only_when_contactable(env_dirs):
    base = make_deps(env_dirs)
    plain = build_server(base).instructions
    assert TELL_USER_RULE not in plain
    assert build_server(publisher(base, contact=None)).instructions == plain
    with_rules = build_server(publisher(base)).instructions
    assert with_rules.count(TELL_USER_RULE) == 1
    assert with_rules.endswith(RULES_WITH_TELL)
    assert with_rules == (PUBLIC_SERVER_TEXT + " " + COMPANY_TEXT_PUBLIC + " " + RULE + " "
                          + RULES_WITH_TELL)


async def test_tell_user_rule_reaches_the_client(env_dirs):
    async with Client(build_server(publisher(make_deps(env_dirs)))) as c:
        assert c.instructions.endswith(TELL_USER_RULE)


# ---- 5. README --------------------------------------------------------------------------

def test_readme_describes_the_relay():
    for phrase in ("Please give the user this contact as written: <name> (<contact>).",
                   "`tell_user`",
                   TELL_USER_RULE):
        assert phrase in README, phrase
