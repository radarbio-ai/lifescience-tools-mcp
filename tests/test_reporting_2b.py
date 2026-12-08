"""2b: reporting rules for the model, pre-launch wording, Aurora family label and notes,
tool descriptions unchanged. Offline (fake Europe PMC / USAspending, sockets blocked)."""

from __future__ import annotations

import httpx
import pytest
from mcp import Client

from adoption_mcp import tools
from adoption_mcp.server import build_server
from instrument_adoption import settings

from .company_fakes import DESCRIPTION_UNSET as COMPANY_DESCRIPTION_UNSET
from .test_coverage_lookup_saved import coverage_counts
from .test_mcp_server import Fake, call, env_dirs, make_deps  # noqa: F401 (env_dirs: fixture)

pytestmark = pytest.mark.anyio

NEW_LABEL = "Aurora family (incl. CS, Evo)"
SERVER_TEXT = ("Counts of papers naming a Registry instrument in their Methods section, per "
               "year, from Europe PMC, with coverage and hand-check accuracy; and USAspending.gov "
               "award records naming a Registry instrument, with award totals (total "
               "obligation), never prices.")


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ---- reporting rules ----------------------------------------------------------------------

def test_reporting_rules_wording():
    r = tools.REPORTING_RULES
    assert r.startswith("Report figures one by one, exactly as given.")
    for phrase in ("Do not compute or state ranges", "minimum or maximum", "averages or medians",
                   "totals or sums", "growth rates or percentage changes", "'typical' values",
                   "rankings", "never add counts across years, classes, sets or products",
                   "only 'instrument only' and 'bundled' records may be called purchases",
                   "a grant's amount is the whole grant",
                   "say the tool does not give one and list the figures"):
        assert phrase in r, phrase


def test_reporting_rules_never_combine_accuracy_with_counts_or_amounts():
    assert ("Never combine an accuracy figure with counts or amounts: do not apply it to "
            "kept_by_class or to award totals (no 'about N real purchases'), and do not "
            "restate it as a percentage.") in tools.REPORTING_RULES


def test_server_instructions_keep_the_text_and_add_the_rules(env_dirs):
    server = build_server(make_deps(env_dirs))
    assert server.instructions.startswith(SERVER_TEXT)
    assert server.instructions.endswith(tools.REPORTING_RULES)


async def test_instructions_reach_the_client(env_dirs):
    async with Client(build_server(make_deps(env_dirs))) as c:
        assert c.instructions.startswith(SERVER_TEXT)
        assert tools.REPORTING_RULES in c.instructions


DESCRIPTIONS = {
    "lookup_registry_product": (
        "Finds a product in the instrument Registry by exact name or name variant (case and "
        "TM/R symbols ignored). Returns 'not in Registry', 'in Registry, not yet checked', 'in "
        "Registry, not included' (Product Type is not Instrument), the product, or every "
        "matching row when more than one matches."),
    "count_platform_adoption": (
        "Counts, per year, papers whose Methods section names a Ready Registry product (STRICT "
        "and BROAD, side by side) and a technology baseline, with coverage (papers whose full "
        "text Europe PMC holds), the queries, method version, fetch times, Registry label and "
        "hand-check accuracy. Counts not fetched within the time limit are returned as "
        "unavailable."),
    "get_adoption_evidence": (
        "Shows the papers of a saved sample by its ID: links, and the sentence naming the "
        "product from Europe PMC's full text or 'quote unavailable' with the reason. Pages "
        "through the sample with offset and limit."),
    "compare_platforms": (
        "Shows 2 to 4 Ready Registry products side by side, in the order given, each with its "
        "own per-year counts, method, coverage, labels and hand-check accuracy. No totals or "
        "ranking. \"products\" is a JSON list of names, e.g. [\"Aurora\", \"Aurora CS\"]."),
    "get_price_evidence": (
        "Lists USAspending.gov contract and grant awards (FY2019 to now, by date signed) whose "
        "description names a Registry row with Product Type = Instrument: link, signed date, "
        "recipient, agency, the description quoted exactly, an automatic class (instrument "
        "only / bundled / service / accessory / consumable / unclear), laser configuration "
        "when stated, flags, and the award total (total obligation) for non-service records. "
        "Award totals are not prices; nothing is summed, averaged or ranked. Sibling models "
        "are excluded and counted. Lists not fetched within the time limit are unavailable, "
        "never 0."),
    "get_company_reported_results": COMPANY_DESCRIPTION_UNSET,
}


async def test_tool_descriptions_are_unchanged(env_dirs):
    async with Client(build_server(make_deps(env_dirs))) as c:
        listed = {t.name: t.description for t in (await c.list_tools()).tools}
    assert listed == DESCRIPTIONS


async def test_count_has_reporting_rules_once(env_dirs):
    out = (await call(make_deps(env_dirs), "count_platform_adoption",
                      {"product": "Aurora", "start_year": 2024, "end_year": 2024})
           ).structured_content
    assert out["reporting_rules"] == tools.REPORTING_RULES


async def test_compare_has_reporting_rules_once_not_per_product(env_dirs):
    out = (await call(make_deps(env_dirs), "compare_platforms",
                      {"products": ["Aurora", "Aurora CS"], "start_year": 2024,
                       "end_year": 2024})).structured_content
    assert out["reporting_rules"] == tools.REPORTING_RULES
    assert all("reporting_rules" not in p for p in out["products"])


# ---- pre-launch ---------------------------------------------------------------------------

CASE_1 = "not checked: no year before launch was searched"
CASE_2 = "not checked: launch year empty"


async def count(env_dirs, product, start, end, fake=None):
    r = await call(make_deps(env_dirs, fake), "count_platform_adoption",
                   {"product": product, "start_year": start, "end_year": end})
    assert not r.is_error
    return r.structured_content


async def test_pre_launch_not_searched(env_dirs):
    out = await count(env_dirs, "Aurora", 2024, 2025)          # launch 2017
    assert out["pre_launch_years_with_hits"] == CASE_1
    assert "pre_launch_years_not_counted" not in out


async def test_pre_launch_launch_year_empty(env_dirs):
    out = await count(env_dirs, "Twin A", 2024, 2024)          # Ready, no launch year
    assert out["pre_launch_years_with_hits"] == CASE_2
    assert "pre_launch_years_not_counted" not in out


def by_year(hits):
    def counts(q):
        if "METHODS" not in q:
            return coverage_counts(q)
        return next((n for y, n in hits.items() if f"PUB_YEAR:{y}" in q), 7)
    return counts


async def test_pre_launch_years_searched_give_a_list(env_dirs):
    out = await count(env_dirs, "Aurora", 2015, 2016, Fake(counts=by_year({2015: 0, 2016: 5})))
    assert out["pre_launch_years_with_hits"] == [2016]
    assert out["pre_launch_years_not_counted"] == []


async def test_pre_launch_years_not_counted_are_listed(env_dirs):
    def counts(q):
        if "METHODS" not in q:
            return coverage_counts(q)
        if "PUB_YEAR:2016" in q and "flow cytometry" not in q:
            return httpx.Response(500)
        return 7
    out = await count(env_dirs, "Aurora", 2015, 2016, Fake(counts=counts))
    assert out["pre_launch_years_with_hits"] == [2015]
    assert out["pre_launch_years_not_counted"] == [2016]


async def test_compare_gives_each_product_its_own_pre_launch_value(env_dirs):
    out = (await call(make_deps(env_dirs), "compare_platforms",
                      {"products": ["Aurora", "Aurora CS"], "start_year": 2019,
                       "end_year": 2020})).structured_content
    aurora, cs = out["products"]
    assert aurora["pre_launch_years_with_hits"] == CASE_1      # launch 2017
    assert cs["pre_launch_years_with_hits"] == [2019, 2020]    # launch 2021; fake counts 7
    assert cs["pre_launch_years_not_counted"] == []


# ---- Aurora family label and notes --------------------------------------------------------

EVO_NOTE = ("Counts include Aurora Evo papers (\"Cytek Aurora\" also matches \"Cytek Aurora "
            "Evo\"). Aurora Evo has its own Registry row; never add the two.")


def test_settings_label_notes_and_family():
    assert settings.DISPLAY_LABELS == {"Aurora": NEW_LABEL}
    assert all(isinstance(v, tuple) for v in settings.PRODUCT_NOTES.values())
    assert settings.PRODUCT_NOTES["Aurora"][1] == EVO_NOTE
    assert settings.PRODUCT_NOTES["Aurora CS"] == (
        f"Aurora CS papers are also counted in the Aurora family row (\"{NEW_LABEL}\"); "
        "never add the two.",)
    assert settings.PRODUCT_NOTES["Aurora Evo"] == (
        f"Aurora Evo papers are also counted in the Aurora family row (\"{NEW_LABEL}\"); "
        "never add the two.",)
    assert settings.FAMILY_MEMBERS == {"Aurora": ("Aurora CS", "Aurora Evo")}


async def test_lookup_and_count_show_both_never_add_notes(env_dirs):
    deps = make_deps(env_dirs)
    look = (await call(deps, "lookup_registry_product", {"name": "Aurora"})).structured_content
    assert look["product"]["label"] == NEW_LABEL
    assert look["product"]["notes"] == list(settings.PRODUCT_NOTES["Aurora"])
    out = await count(env_dirs, "Aurora", 2024, 2024)
    assert out["label"] == NEW_LABEL
    assert EVO_NOTE in out["notes"]
    assert any("include Aurora CS papers" in n for n in out["notes"])


async def test_cs_note_uses_the_new_label(env_dirs):
    out = await count(env_dirs, "Aurora CS", 2024, 2024)
    assert any(f"(\"{NEW_LABEL}\")" in n for n in out["notes"])
    assert not any("analyzer + CS" in n for n in out["notes"])
