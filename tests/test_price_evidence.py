"""One Registry row end to end: terms, checks, siblings, classes, amounts, flags."""

import datetime as dt
import json
from pathlib import Path

import httpx

from lstools_common.cache import Cache
from price_evidence import settings
from price_evidence.evidence import price_evidence
from price_evidence.usaspending import USAspending

from .conftest import (
    FakeClock,
    FakeUSAspending,
    detail_body,
    make_http,
    price_products,
    search_row,
)

NOW = dt.datetime(2026, 11, 27, 10, 0, tzinfo=dt.timezone.utc)
TODAY = dt.date(2026, 11, 27)
PRODUCTS = price_products()
ROW = {p.row_number: p for p in PRODUCTS}
TIME_LIMIT = "not attempted: time limit of 5 s reached"


def gid(award_id, grant=False):
    return search_row(award_id, "", grant=grant)["generated_internal_id"]


def run(row, awards, details=None, *, before_call=None, retries=0, override=None):
    fake = FakeUSAspending(awards, details, override=override)
    f = USAspending(make_http(fake, FakeClock(), max_retries=retries), Cache(None),
                    clock=lambda: NOW)
    out = price_evidence(ROW[row], PRODUCTS, f, today=TODAY, before_call=before_call)
    json.dumps(out)  # JSON-ready
    return out, fake


def details_for(rows, total=100000.0):
    return {r["generated_internal_id"]: detail_body(r["generated_internal_id"], total,
                                                    signed=r["Base Obligation Date"])
            for r in rows}


def sent_terms(fake):
    return {b["filters"]["description"] for _, _, b in fake.requests if b}


# ---- terms ------------------------------------------------------------------------------

def test_ambiguous_row_sends_only_multi_word_terms():
    out, fake = run(3, {})
    assert out["terms_searched"] == ["Cytek Aurora"]
    assert out["terms_not_sent"] == [{"term": "Aurora", "why": settings.WHY_BARE}]
    assert sent_terms(fake) == {"Cytek Aurora"}


def test_terms_covered_by_a_shorter_term_are_not_sent():
    out, fake = run(55, {})
    assert out["terms_searched"] == ["CytoFLEX"]
    assert out["terms_covered"] == [{"term": "CytoFlex Flow Cytometer", "covered_by": "CytoFLEX"},
                                    {"term": "Beckman CytoFLEX", "covered_by": "CytoFLEX"}]
    assert sent_terms(fake) == {"CytoFLEX"}


def test_no_searchable_term_is_rejected_locally():
    out, fake = run(7, {})
    assert fake.requests == []
    for g in ("contracts", "grants"):
        assert out[g]["status"] == "rejected" and out[g]["records"] is None
        assert out[g]["reason"].startswith("rejected (local check)")


# ---- records ----------------------------------------------------------------------------

def test_found_record_has_every_field():
    row = search_row("75N93023P01165", "CYTEK AURORA 4 LASER FLOW CYTOMETER", amount=1.0)
    out, _ = run(3, {"Cytek Aurora": {"contracts": [row]}}, details_for([row], 247248.34))
    c = out["contracts"]
    assert c["status"] == "found" and c["api_total"] == 1 and c["kept"] == 1 and c["complete"]
    rec = c["records"][0]
    assert rec["award_id"] == "75N93023P01165"
    assert rec["generated_internal_id"] == "CONT_AWD_75N93023P01165_7529_-NONE-_-NONE-"
    assert rec["link"] == ("https://www.usaspending.gov/award/"
                           "CONT_AWD_75N93023P01165_7529_-NONE-_-NONE-")
    assert rec["signed_date"] == "2023-08-29" and rec["signed_date_field"] == "Base Obligation Date"
    assert rec["recipient"] == "CYTEK BIOSCIENCES, INC."
    assert rec["awarding_agency"] == ("Department of Health and Human Services / "
                                      "National Institutes of Health")
    assert rec["description"] == "CYTEK AURORA 4 LASER FLOW CYTOMETER"
    assert rec["matched_terms"] == ["Cytek Aurora"]
    assert rec["class"] == "instrument only"
    assert rec["class_basis"] == "automatic (rules); see class_accuracy"
    assert rec["configuration"] == "4 LASER" and rec["laser_count"] == 4
    assert rec["amount"] == {"status": "fetched", "award_total_total_obligation": 247248.34,
                             "fetched_at": "2026-11-27T10:00:00Z", "from_cache": False}
    assert out["amount_label"] == "award total (total obligation)"


def test_search_award_amount_and_options_are_never_used():
    row = search_row("L1", "CYTOFLEX LX FLOW CYTOMETER", amount=999.0)
    g = row["generated_internal_id"]
    out, _ = run(57, {"CytoFLEX LX": {"contracts": [row]}},
                 {g: detail_body(g, 207500.0, options=589000.0)})
    text = json.dumps(out)
    assert "589000" not in text and "999.0" not in text
    assert out["contracts"]["records"][0]["amount"]["award_total_total_obligation"] == 207500.0


def test_description_is_quoted_exactly_including_the_dla_prefix():
    d = "4570832745!INVITROGEN ATTUNE NXT FLOW CYTOMETER, BL"
    row = search_row("SPE2D626F49FF", d, sub="Defense Logistics Agency",
                     agency="Department of Defense")
    out, _ = run(67, {"Attune NxT": {"contracts": [row]}}, details_for([row]))
    rec = out["contracts"]["records"][0]
    assert rec["description"] == d
    assert "cut off by source" in rec["flags"]
    assert rec["class"] == "unclear"


def test_records_are_merged_across_terms():
    row = search_row("M1", "ATTUNE NXT (ATTUNE AFC2) FLOW CYTOMETER")
    out, _ = run(67, {"Attune NxT": {"contracts": [row]}, "Attune AFC2": {"contracts": [row]}},
                 details_for([row]))
    assert out["terms_searched"] == ["Attune NxT", "Attune AFC2"]
    recs = out["contracts"]["records"]
    assert len(recs) == 1 and recs[0]["matched_terms"] == ["Attune NxT", "Attune AFC2"]


def test_prefix_only_match_is_excluded_and_listed():
    rows = [search_row("P1", "CYTEK AURORAS FOR THE LAB"),
            search_row("P2", "CYTEK AURORA FLOW CYTOMETER")]
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}}, details_for(rows))
    c = out["contracts"]
    assert c["excluded"]["prefix_only"] == {"count": 1, "award_ids": ["P1"]}
    assert [r["award_id"] for r in c["records"]] == ["P2"] and c["kept"] == 1


def test_must_appear_missing_is_excluded_and_listed():
    rows = [search_row("B1", "BOREALIS CYTOMETER PURCHASE"),
            search_row("B2", "CYTEK BOREALIS CYTOMETER")]
    out, _ = run(5, {"Borealis Cytometer": {"contracts": rows[:1]},
                     "Cytek Borealis": {"contracts": rows[1:]}}, details_for(rows))
    c = out["contracts"]
    assert c["excluded"]["must_appear_missing"]["count"] == 1
    assert c["excluded"]["must_appear_missing"]["award_ids"] == ["B1"]
    assert c["excluded"]["must_appear_missing"]["must_appear_with"] == ["Cytek"]
    assert [r["award_id"] for r in c["records"]] == ["B2"]


def test_sibling_records_are_excluded_and_counted():
    rows = [search_row("S1", "6-MOS SVC CYTEK AURORA-CS 5-LASER (B/R/V/YG/UV)"),
            search_row("S2", "CYTEK AURORA 5 LASER FLOW CYTOMETER")]
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}}, details_for(rows))
    c = out["contracts"]
    assert c["excluded"]["sibling_model"] == {"count": 1, "award_ids": ["S1"],
                                              "siblings": ["Aurora CS (row 4)"]}
    assert c["kept"] == 1 and c["status"] == "found"
    assert {"row": 4, "name": "Aurora CS", "product_type": "Instrument"} in out["siblings"]


def test_all_excluded_is_found_with_none_kept():
    rows = [search_row("S1", "CYTEK AURORA CS 5 LASER SORTER")]
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}})
    assert out["contracts"]["status"] == "found" and out["contracts"]["kept"] == 0
    assert out["contracts"]["records"] == []


def test_another_registry_product_named_makes_it_bundled():
    row = search_row("V1", "CELL AND VIRION ANALYSIS EQUIPMENT (CYTOFLEX S AND CYTOFLEX SRT) "
                           "CELL CYTOMETER AND SORTER SYSTEM")
    out, _ = run(56, {"CytoFLEX S": {"contracts": [row]}}, details_for([row]))
    rec = out["contracts"]["records"][0]
    assert rec["class"] == "bundled" and any("row 60" in r for r in rec["class_reasons"])


# ---- amounts ----------------------------------------------------------------------------

def test_service_records_get_no_detail_call_and_no_amount():
    row = search_row("SV1", "SERVICE AGREEMENT FOR CYTOFLEX S MACHINE")
    out, fake = run(56, {"CytoFLEX S": {"contracts": [row]}}, details_for([row]))
    rec = out["contracts"]["records"][0]
    assert rec["class"] == "service"
    assert rec["amount"] == {"status": "not fetched: service record"}
    assert not any("/api/v2/awards/" in path for _, path, _ in fake.requests)


def test_detail_failure_is_unavailable_never_zero():
    row = search_row("F1", "CYTOFLEX LX FLOW CYTOMETER")
    out, _ = run(57, {"CytoFLEX LX": {"contracts": [row]}},
                 {row["generated_internal_id"]: httpx.Response(503)})
    c = out["contracts"]
    assert c["records"][0]["amount"] == {"status": "unavailable",
                                         "reason": "http 503 after 1 attempt (body empty)"}
    assert c["complete"] is False and "award total" in c["incomplete_reason"]
    assert out["complete"] is False


def test_date_signed_mismatch_is_flagged():
    row = search_row("D1", "CYTOFLEX LX FLOW CYTOMETER", signed="2019-09-20")
    g = row["generated_internal_id"]
    out, _ = run(57, {"CytoFLEX LX": {"contracts": [row]}},
                 {g: detail_body(g, 207500.0, signed="2019-09-21")})
    flags = out["contracts"]["records"][0]["flags"]
    assert any(f.startswith("date_signed in award detail (2019-09-21) differs") for f in flags)


def test_grant_records_are_kept_and_flagged():
    row = search_row("G1", "S10 SHARED INSTRUMENT: CYTEK AURORA SPECTRAL FLOW CYTOMETER",
                     grant=True)
    out, _ = run(3, {"Cytek Aurora": {"grants": [row]}}, details_for([row]))
    rec = out["grants"]["records"][0]
    assert "grant: award total of the whole grant, not a purchase" in rec["flags"]
    assert rec["amount"]["status"] == "fetched"
    assert out["contracts"]["status"] == "nothing_found"


# ---- grants: class from the title, term in the title (real S10 descriptions) ------------

S10 = {g["award_id"]: g for g in json.loads(
    (Path(__file__).resolve().parent / "price_s10_grants.json").read_text("utf-8"))["grants"]}


def s10_row(aid):
    return search_row(aid, S10[aid]["description"], signed=S10[aid]["signed"], grant=True)


def detail_paths(fake):
    return [p for _, p, _ in fake.requests if "/api/v2/awards/" in p]


def test_grant_named_only_in_the_abstract_is_excluded_and_listed():
    row = s10_row("S10OD030432")  # BD FACSAria Fusion grant; Aurora only in the abstract
    out, fake = run(3, {"Cytek Aurora": {"grants": [row]}}, details_for([row]))
    g = out["grants"]
    assert g["excluded"]["named_in_abstract_only"] == {"count": 1, "award_ids": ["S10OD030432"]}
    assert g["records"] == [] and g["kept"] == 0 and g["status"] == "found"
    assert detail_paths(fake) == []


def test_grant_title_with_the_term_tokens_in_any_order_is_kept():
    row = s10_row("S10OD028605")  # title "CYTEK 3-LASER AURORA"; "TWO" only in the abstract
    out, _ = run(3, {"Cytek Aurora": {"grants": [row]}}, details_for([row], 259000.0))
    rec = out["grants"]["records"][0]
    assert rec["class"] == "instrument only", rec["class_reasons"]
    assert rec["laser_count"] == 3
    assert settings.GRANT_TITLE_FLAG in rec["flags"]
    assert rec["description"] == S10["S10OD028605"]["description"]  # still quoted in full


def test_grant_title_ends_at_project_summary():
    row = s10_row("S10OD032325")  # "... FLOW CYTOMETER - PROJECT SUMMARY SANFORD ..."
    out, _ = run(3, {"Cytek Aurora": {"grants": [row]}}, details_for([row]))
    assert out["grants"]["records"][0]["class"] == "instrument only"


def test_grant_sibling_check_on_the_full_text_comes_first():
    row = s10_row("S10OD034193")  # title has no Aurora; the abstract names the Aurora CS
    out, _ = run(3, {"Cytek Aurora": {"grants": [row]}})
    ex = out["grants"]["excluded"]
    assert ex["sibling_model"]["award_ids"] == ["S10OD034193"]
    assert ex["named_in_abstract_only"]["count"] == 0


def test_contracts_are_not_judged_on_a_title():
    row = search_row("C1", "PURCHASE OF FLOW CYTOMETER - PROJECT SUMMARY CYTEK AURORA")
    out, _ = run(3, {"Cytek Aurora": {"contracts": [row]}}, details_for([row]))
    c = out["contracts"]
    assert c["kept"] == 1 and c["excluded"]["named_in_abstract_only"]["count"] == 0


# ---- the real Aurora list (27 Nov search rows), kept_by_class ---------------------------

AURORA_ROWS = json.loads((Path(__file__).resolve().parent / "price_aurora_records.json")
                         .read_text("utf-8"))
CLASS_ORDER = ["instrument only", "bundled", "service", "accessory / consumable", "unclear"]


def test_real_aurora_list_kept_by_class():
    c_rows, g_rows = AURORA_ROWS["contracts"], AURORA_ROWS["grants"]
    out, _ = run(3, {"Cytek Aurora": {"contracts": c_rows, "grants": g_rows}},
                 details_for(c_rows + g_rows))
    c, g = out["contracts"], out["grants"]
    assert (c["api_total"], c["kept"], c["excluded"]["sibling_model"]["count"]) == (86, 76, 10)
    assert c["kept_by_class"] == {"instrument only": 15, "bundled": 7, "service": 51,
                                  "accessory / consumable": 1, "unclear": 2}
    ams = next(r for r in c["records"] if r["award_id"] == "75N91024F00108")
    assert (ams["class"], ams["laser_count"], ams["configuration"]) == ("bundled", 5, "5L")
    assert list(c["kept_by_class"]) == CLASS_ORDER
    assert g["kept"] == 6 and g["excluded"]["named_in_abstract_only"]["award_ids"] == [
        "S10OD030432", "R44GM151936", "S10OD032441", "S10OD038194", "S10OD038286",
        "S10OD038306", "S10OD038346"]
    assert g["kept_by_class"] == {"instrument only": 6, "bundled": 0, "service": 0,
                                  "accessory / consumable": 0, "unclear": 0}
    for lst in (c, g):
        assert sum(lst["kept_by_class"].values()) == lst["kept"] == len(lst["records"])


# Outcome of each of the 18 real "Cytek Aurora" grants (02-05 and F001), price 1.3
# (unchanged since 1.2).
GRANT_OUTCOMES = {
    "S10OD026833": "instrument only", "S10OD026859": "instrument only",
    "S10OD026940": "instrument only", "S10OD028479": "instrument only",
    "S10OD028605": "instrument only", "S10OD032325": "instrument only",
    "S10OD030432": "named_in_abstract_only",   # BD FACSAria Fusion
    "S10OD034193": "sibling_model", "S10OD034336": "sibling_model",
    "S10OD034355": "sibling_model",
    # F001 (signed 2023+)
    "CE160094": "sibling_model",               # renovation; lists a Cytek Aurora-CS 5L
    "R44GM151936": "named_in_abstract_only",   # SBIR for dyes; Aurora named in a list
    "S10OD032441": "named_in_abstract_only",   # Thermo Bigfoot sorter
    "S10OD038286": "named_in_abstract_only",   # buys a Cytek Aurora; title does not say so
    "S10OD038306": "named_in_abstract_only",   # BD Symphony S6 sorter
    "S10OD040289": "sibling_model",            # Cytek Aurora CS
    # BD FACSDiscover S8 grants with no " - PROJECT SUMMARY" marker (" - WE REQUEST ...",
    # " - B. PROJECT ABSTRACT"); the title is the text before the first " - ".
    "S10OD038194": "named_in_abstract_only",
    "S10OD038346": "named_in_abstract_only",
}


def test_real_aurora_grants_all_18_with_f001():
    c_rows, g_rows = AURORA_ROWS["contracts"], AURORA_ROWS["grants"]
    assert len(g_rows) == 18
    out, fake = run(3, {"Cytek Aurora": {"contracts": c_rows, "grants": g_rows}},
                    details_for(c_rows + g_rows))
    g = out["grants"]
    assert (g["api_total"], g["complete"], out["complete"]) == (18, True, True)
    got = {r["award_id"]: r["class"] for r in g["records"]}
    for key, value in g["excluded"].items():
        got.update({a: key for a in value["award_ids"]})
    assert got == GRANT_OUTCOMES
    assert g["kept"] == 6 and g["kept_by_class"] == {
        "instrument only": 6, "bundled": 0, "service": 0, "accessory / consumable": 0,
        "unclear": 0}
    assert {k: v["count"] for k, v in g["excluded"].items()} == {
        "sibling_model": 5, "prefix_only": 0, "must_appear_missing": 0,
        "named_in_abstract_only": 7}
    grant_searches = [b for _, p, b in fake.requests if p.endswith("/spending_by_award/")
                      and "F001" in b["filters"]["award_type_codes"]]
    assert grant_searches and grant_searches[0]["filters"]["award_type_codes"] == [
        "02", "03", "04", "05", "F001", "F002"]


# The real "Cytek Aurora CS" / "Cytek Aurora Cell Sorter" lists (live, 28 Nov): the same rows
# as in the Aurora fixture, by Award ID, as USAspending returned them per term.
CS_LISTS = {
    "Cytek Aurora CS": {
        "contracts": ["36C24921P0944", "75N91024P00195", "75N92021P00233", "75N92B25P00006",
                      "75N92B25P00213", "75N92B25P00255", "75N92B26P00007", "75N93024P00630"],
        "grants": ["CE160094", "S10OD034193", "S10OD034336", "S10OD034355", "S10OD040289"]},
    "Cytek Aurora Cell Sorter": {"contracts": ["75N91021P00815", "75N91023P00315"]},
}


def cs_awards():
    by_id = {r["Award ID"]: r for g in ("contracts", "grants") for r in AURORA_ROWS[g]}
    return {term: {g: [by_id[a] for a in ids] for g, ids in groups.items()}
            for term, groups in CS_LISTS.items()}


def test_real_aurora_cs_list():
    awards = cs_awards()
    rows = [r for groups in awards.values() for lst in groups.values() for r in lst]
    out, _ = run(4, awards, details_for(rows))
    assert out["terms_searched"] == ["Cytek Aurora CS", "Cytek Aurora Cell Sorter"]
    c, g = out["contracts"], out["grants"]
    assert (c["api_total"], c["kept"]) == (10, 10)
    assert {k: v["count"] for k, v in c["excluded"].items()} == {
        "sibling_model": 0, "prefix_only": 0, "must_appear_missing": 0,
        "named_in_abstract_only": 0}
    assert c["kept_by_class"] == {"instrument only": 1, "bundled": 2, "service": 7,
                                  "accessory / consumable": 0, "unclear": 0}
    got = {r["award_id"]: (r["class"], r["laser_count"]) for r in c["records"]}
    assert got == {
        "36C24921P0944": ("bundled", 4),        # Aurora 4 and Aurora CS; "... AURORA CS 4"
        "75N91024P00195": ("service", None),
        "75N92021P00233": ("bundled", 5),       # OR EQUAL, but also names Aurora (bare + Cytek)
        "75N92B25P00006": ("service", 5), "75N92B25P00213": ("service", 5),
        "75N92B25P00255": ("service", 5), "75N92B26P00007": ("service", 5),
        "75N93024P00630": ("service", None),    # "CS5-LASER": kept, no laser count read
        "75N91021P00815": ("instrument only", 5),
        "75N91023P00315": ("service", 5),
    }
    assert (g["api_total"], g["kept"]) == (5, 2)
    assert sorted(g["excluded"]["named_in_abstract_only"]["award_ids"]) == [
        "CE160094", "S10OD034193", "S10OD040289"]
    assert g["kept_by_class"]["instrument only"] == 2


def test_cs5_laser_is_kept_under_aurora_cs_and_a_sibling_under_aurora():
    row = next(r for r in AURORA_ROWS["contracts"] if r["Award ID"] == "75N93024P00630")
    out, _ = run(4, {"Cytek Aurora CS": {"contracts": [row]}})
    c = out["contracts"]
    assert c["excluded"]["prefix_only"]["count"] == 0 and c["kept"] == 1
    rec = c["records"][0]
    assert rec["class"] == "service" and rec["matched_terms"] == ["Cytek Aurora CS"]
    out3, _ = run(3, {"Cytek Aurora": {"contracts": [row]}})
    assert out3["contracts"]["excluded"]["sibling_model"]["award_ids"] == ["75N93024P00630"]


def test_another_row_named_outside_this_rows_names_is_bundled():
    row = next(r for r in AURORA_ROWS["contracts"] if r["Award ID"] == "36C24921P0944")
    out, _ = run(4, {"Cytek Aurora CS": {"contracts": [row]}}, details_for([row]))
    rec = out["contracts"]["records"][0]
    assert rec["class"] == "bundled"
    assert rec["class_reasons"] == ["another Registry product named: Aurora (row 3)"]


def test_or_equal_naming_a_second_product_by_its_bare_name_is_bundled():
    # 75N92021P00233: "... OR EQUAL CYTEK AURORA-CS 5L ... SORTER AND AURORA 5-LASER ...".
    # Aurora (row 3) is named only by its bare name; it counts because its "Must appear
    # with" term (Cytek) is in the description.
    row = next(r for r in AURORA_ROWS["contracts"] if r["Award ID"] == "75N92021P00233")
    out, _ = run(4, {"Cytek Aurora CS": {"contracts": [row]}}, details_for([row]))
    rec = out["contracts"]["records"][0]
    assert rec["class"] == "bundled"
    assert rec["class_reasons"] == ["another Registry product named: Aurora (row 3)"]
    assert (rec["configuration"], rec["laser_count"]) == ("5L; 5-LASER; UV/V/B/YG/R", 5)
    # Aurora view: unchanged, excluded as naming the sibling Aurora CS
    out3, _ = run(3, {"Cytek Aurora": {"contracts": [row]}}, details_for([row]))
    assert out3["contracts"]["excluded"]["sibling_model"]["award_ids"] == ["75N92021P00233"]
    assert out3["contracts"]["kept"] == 0


# Real Aurora records with "CYTEK AURORA 5" (no L / LASER): 3 purchases, 5 services.
AURORA_5 = ("75N93020F00005", "75N93021F00265", "75N93022F00093", "36C24422P0925",
            "75N93023P01198", "75N93024P00421", "75N93024P00719", "75N93025P00252")


def test_real_aurora_digit_after_name_is_lasers():
    rows = AURORA_ROWS["contracts"]
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}}, details_for(rows))
    c = out["contracts"]
    got = {r["award_id"]: (r["class"], r["configuration"], r["laser_count"])
           for r in c["records"] if r["award_id"] in AURORA_5}
    assert got == {
        "75N93020F00005": ("instrument only", "5", 5),
        "75N93021F00265": ("bundled", "5", 5), "75N93022F00093": ("bundled", "5", 5),
        **{a: ("service", "5", 5) for a in AURORA_5[3:]}}
    assert c["kept_by_class"] == {"instrument only": 15, "bundled": 7, "service": 51,
                                  "accessory / consumable": 1, "unclear": 2}


def test_digit_after_name_is_not_read_for_a_row_not_listed(monkeypatch):
    # Same real records; Aurora taken off the list: "<name> 5" gives no laser count.
    monkeypatch.setattr(settings, "DIGIT_AFTER_NAME_ROWS", ("Aurora CS",))
    rows = [r for r in AURORA_ROWS["contracts"] if r["Award ID"] in AURORA_5]
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}}, details_for(rows))
    recs = out["contracts"]["records"]
    assert len(recs) == len(AURORA_5)
    assert {(r["configuration"], r["laser_count"]) for r in recs} == {(None, None)}


def test_digit_after_name_rows_setting():
    assert settings.DIGIT_AFTER_NAME_ROWS == ("Aurora", "Aurora CS")


def test_a_description_naming_only_this_row_is_not_bundled():
    row = next(r for r in AURORA_ROWS["contracts"] if r["Award ID"] == "75N91021P00815")
    out, _ = run(4, {"Cytek Aurora Cell Sorter": {"contracts": [row]}}, details_for([row]))
    rec = out["contracts"]["records"][0]
    assert rec["class"] == "instrument only", rec["class_reasons"]
    assert rec["class_reasons"] == ["instrument word: SORTER"]
    assert (rec["configuration"], rec["laser_count"]) == ("5L", 5)


def test_grants_count_18_search_10_is_still_incomplete():
    # what price 1.1 saw: the count's grants bucket holds F001, the search did not ask for it
    g10 = [r for r in AURORA_ROWS["grants"] if r["Award ID"].startswith("S10OD0")][:10]
    out, _ = run(3, {"Cytek Aurora": {"grants": g10}}, details_for(g10),
                 override=count_says(18))
    g = out["grants"]
    assert g["complete"] is False and "count 18 vs fetched 10" in g["incomplete_reason"]
    assert out["next_step"] == settings.MISMATCH_NEXT


def test_kept_by_class_is_none_when_no_records_are_listed():
    rows = [search_row(f"A{i:05d}", "ATTUNE NXT FLOW CYTOMETER") for i in range(1271)]
    out, _ = run(67, {"Attune NxT": {"contracts": rows}})
    assert out["contracts"]["records"] is None and out["contracts"]["kept_by_class"] is None


def test_price_core_has_no_reporting_rules():
    out, _ = run(3, {})
    assert "reporting_rules" not in out


def test_outlier_flag_names_the_middle_value_not_typical():
    rows, details = outlier_rows()
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}}, details)
    f4 = [f for f in flags_by_id(out)["F4"] if f.startswith("outlier")]
    assert f4 == ["outlier: more than 2× the middle value of comparable records (value not "
                  "shown) (5 instrument-only records with 5 lasers)"]
    assert "typical" not in json.dumps(out)


def test_outlier_low_flag_wording():
    five = [search_row(f"L{i}", "CYTEK AURORA 5 LASER FLOW CYTOMETER") for i in range(5)]
    totals = [400000.0, 410000.0, 420000.0, 430000.0, 100000.0]
    details = {r["generated_internal_id"]: detail_body(r["generated_internal_id"], t)
               for r, t in zip(five, totals)}
    out, _ = run(3, {"Cytek Aurora": {"contracts": five}}, details)
    assert [f for f in flags_by_id(out)["L4"] if f.startswith("outlier")] == [
        "outlier: less than half the middle value of comparable records (value not shown) "
        "(5 instrument-only records with 5 lasers)"]


# ---- count vs search mismatch -----------------------------------------------------------

def count_says(grants):
    def override(request, body):
        if request.url.path.endswith("/spending_by_award_count/"):
            results = {"contracts": 0, "direct_payments": 0, "grants": grants, "idvs": 0,
                       "loans": 0, "other": 0}
            return httpx.Response(200, json={"results": results, "spending_level": "awards",
                                             "messages": []})
    return override


def test_count_search_mismatch_says_calling_again_will_not_help():
    rows = [s10_row("S10OD028605")]
    out, _ = run(3, {"Cytek Aurora": {"grants": rows}}, details_for(rows), override=count_says(18))
    g = out["grants"]
    assert g["complete"] is False and g["api_total"] == 18 and g["kept"] == 1
    assert "count 18 vs fetched 1" in g["incomplete_reason"]
    assert "calling again will not help" in g["incomplete_reason"]
    assert out["complete"] is False
    assert "Call again" not in out["next_step"]
    assert out["next_step"] == settings.MISMATCH_NEXT


def test_mismatch_and_time_limit_together_still_say_call_again():
    rows = [s10_row("S10OD028605")]
    out, _ = run(3, {"Cytek Aurora": {"grants": rows}}, override=count_says(18),
                 before_call=lambda what: TIME_LIMIT if what.startswith("award") else None)
    assert out["next_step"] == settings.CALL_AGAIN


# ---- services with a number word get no amount ------------------------------------------

def test_service_for_two_instruments_gets_no_detail_call():
    row = search_row("75N92B25P00212", "SERVICE AGREEMENTS FOR TWO CYTEK AURORA 5 LASER WITH "
                                       "LOADER - UV/V/B/YG/R - PREMIUM")
    out, fake = run(3, {"Cytek Aurora": {"contracts": [row]}}, details_for([row]))
    rec = out["contracts"]["records"][0]
    assert rec["class"] == "service" and rec["amount"] == {"status": "not fetched: service record"}
    assert detail_paths(fake) == []


# ---- outliers ---------------------------------------------------------------------------

def outlier_rows():
    five = [search_row(f"F{i}", "CYTEK AURORA 5 LASER FLOW CYTOMETER") for i in range(5)]
    four = [search_row(f"Q{i}", "CYTEK AURORA 4 LASER FLOW CYTOMETER") for i in range(4)]
    totals = dict(zip([r["generated_internal_id"] for r in five],
                      [400000.0, 410000.0, 420000.0, 430000.0, 1000000.0]))
    totals.update(zip([r["generated_internal_id"] for r in four],
                      [150000.0, 151000.0, 152000.0, 153000.0]))
    details = {g: detail_body(g, t) for g, t in totals.items()}
    return five + four, details


def flags_by_id(out, group="contracts"):
    return {r["award_id"]: r["flags"] for r in out[group]["records"]}


def test_outlier_high_within_the_same_laser_count():
    rows, details = outlier_rows()
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}}, details)
    flags = flags_by_id(out)
    assert any(f.startswith("outlier: more than 2×") for f in flags["F4"])
    for aid in ("F0", "F1", "F2", "F3", "Q0", "Q1", "Q2", "Q3"):
        assert not any(f.startswith("outlier") for f in flags[aid]), (aid, flags[aid])


def test_outlier_check_not_possible_below_four():
    rows = [search_row(f"T{i}", "CYTEK AURORA FLOW CYTOMETER") for i in range(3)]
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}}, details_for(rows))
    for f in flags_by_id(out).values():
        assert "outlier check not possible (fewer than 4 comparable records)" in f


def test_zero_and_small_amounts_are_flagged_and_kept():
    rows = [search_row("Z0", "CYTEK AURORA FLOW CYTOMETER"),
            search_row("Z1", "CYTEK AURORA 4 LASER FLOW CYTOMETER")]
    details = {rows[0]["generated_internal_id"]: detail_body(rows[0]["generated_internal_id"], 0.0),
               rows[1]["generated_internal_id"]: detail_body(rows[1]["generated_internal_id"], 100.0)}
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}}, details)
    flags = flags_by_id(out)
    assert "zero or negative obligation" in flags["Z0"]
    assert "too small for an instrument (under $5,000)" in flags["Z1"]


def test_consumable_amount_is_not_called_too_small():
    row = search_row("C1", "4569980312!CYTOFLEX MEMBRANE 12X24MM PK5",
                     sub="Defense Logistics Agency")
    out, _ = run(55, {"CytoFLEX": {"contracts": [row]}}, details_for([row], 300.0))
    rec = out["contracts"]["records"][0]
    assert rec["class"] == "accessory / consumable"
    assert not any("too small" in f for f in rec["flags"])


# ---- outcomes ---------------------------------------------------------------------------

def test_nothing_found_makes_no_search_call():
    out, fake = run(99, {})
    for g in ("contracts", "grants"):
        assert out[g]["status"] == "nothing_found" and out[g]["records"] == []
        assert out[g]["api_total"] == 0 and out[g]["complete"] is True
    assert [p for _, p, _ in fake.requests] == ["/api/v2/search/spending_by_award_count/"]


def test_over_the_page_cap_is_incomplete_with_no_records():
    rows = [search_row(f"A{i:05d}", "ATTUNE NXT FLOW CYTOMETER") for i in range(1271)]
    out, fake = run(67, {"Attune NxT": {"contracts": rows}})
    c = out["contracts"]
    assert c["status"] == "found" and c["records"] is None and c["complete"] is False
    assert "1,271" in c["incomplete_reason"] and "page cap" in c["incomplete_reason"]
    assert not any(p.endswith("/spending_by_award/") and b["filters"]["description"] == "Attune NxT"
                   and b["filters"]["award_type_codes"][0] == "A" for _, p, b in fake.requests)
    assert out["complete"] is False and "Call again" in out["next_step"]


def test_count_unavailable_makes_both_lists_unavailable():
    fake_override = (lambda r, b: httpx.Response(503)
                     if r.url.path.endswith("_count/") else None)
    out, _ = run(57, {}, override=fake_override)
    for g in ("contracts", "grants"):
        assert out[g]["status"] == "unavailable" and out[g]["records"] is None
        assert "CytoFLEX LX: http 503" in out[g]["reason"]


def test_time_limit_leaves_amounts_unavailable_and_incomplete():
    rows = [search_row(f"T{i}", "CYTEK AURORA FLOW CYTOMETER") for i in range(3)]
    calls = []

    def before_call(what):
        calls.append(what)
        return TIME_LIMIT if len(calls) > 3 else None
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}}, details_for(rows),
                 before_call=before_call)
    amounts = [r["amount"] for r in out["contracts"]["records"]]
    assert amounts[0]["status"] == "fetched"
    assert amounts[1:] == [{"status": "unavailable", "reason": TIME_LIMIT}] * 2
    assert out["contracts"]["complete"] is False and out["complete"] is False


# ---- labels and provenance --------------------------------------------------------------

def test_ready_labels():
    assert run(3, {})[0]["names_status"] == "names checked"
    assert run(57, {})[0]["names_status"] == "names not yet checked"


def test_provenance_and_notes():
    out, _ = run(3, {})
    assert out["method_version"] == "price 1.4"
    assert out["source"] == "USAspending.gov"
    assert out["endpoint"] == "https://api.usaspending.gov/api/v2/search/spending_by_award/"
    assert out["run_started_at"] == "2026-11-27T10:00:00Z"
    assert out["registry"]["row"] == 3 and out["registry"]["checked_by"] == "SMP"
    assert out["period"] == {"start": "2018-10-01", "end": "2026-11-27", "date_type": "date_signed"}
    assert out["award_groups"] == {"contracts": ["A", "B", "C", "D"],
                                   "grants": ["02", "03", "04", "05", "F001", "F002"]}
    req = out["count_requests"][0]
    assert req["body"]["filters"]["description"] == "Cytek Aurora"
    assert req["fetched_at"] == "2026-11-27T10:00:00Z" and req["from_cache"] is False
    assert "IDVs not searched" in out["notes"]
    assert out["product_type"] == "Instrument" and out["registry_row"] == 3


BANNED_KEYS = {"range", "average", "mean", "median", "sum", "total_amount", "min", "max",
               "rank", "price", "unit_price"}


def keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from keys(v)


def test_no_aggregate_or_price_keys_anywhere():
    rows, details = outlier_rows()
    out, _ = run(3, {"Cytek Aurora": {"contracts": rows}}, details)
    found = {k for k in keys(out) if k.lower() in BANNED_KEYS or "price" in k.lower()}
    assert found == set()
    text = json.dumps(out).lower()
    for word in ("average", "median", "mean ", "unit price"):
        assert word not in text
