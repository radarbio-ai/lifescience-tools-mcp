"""Measured accuracy of the automatic price classes, from a hand-check verdict file.

Offline. Fixtures are synthetic but copy the 28 Nov 2026 hand-check's shape: all kept
non-service contracts and all kept grants checked, service contracts a seed-1 sample of 20
drawn from one pool of 58 (Aurora and Aurora CS together).
"""

from __future__ import annotations

import csv
import json

import pytest

from price_evidence.class_accuracy import NOT_HAND_CHECKED, SETS, class_accuracy

CURRENT = "price 1.4"
COLUMNS = ["row", "product", "group", "award_id", "date_signed", "agency", "recipient",
           "auto_class", "auto_reason", "flags", "lasers", "amount", "link",
           "classified_text", "full_description", "verdict", "correct_class", "notes"]
CANARIES = {"notes": "CANARY-NOTE-7f3a", "correct_class": "CANARY-CLASS-7f3a",
            "classified_text": "CANARY-TITLE-7f3a", "full_description": "CANARY-DESC-7f3a",
            "auto_reason": "CANARY-REASON-7f3a", "recipient": "CANARY-RECIPIENT-7f3a"}
VERDICT_NAME = "price_class_handcheck_verdicts_2026-11-28.csv"
SAMPLE_NAME = "service_sample_seed1.json"


def row(product, group, award_id, auto_class, verdict, **extra):
    r = {c: "" for c in COLUMNS}
    r.update(CANARIES)
    r.update(product=product, group=group, award_id=award_id, auto_class=auto_class,
             verdict=verdict, **extra)
    return r


def real_shape_rows():
    """56 rows with the classes and verdicts of the real hand-check."""
    out = []
    aurora_ns = (["instrument only"] * 15 + ["bundled"] * 7 + ["accessory / consumable"]
                 + ["unclear"] * 2)
    out += [row("Aurora", "contract", f"A-NS-{i:02}", c, "y") for i, c in enumerate(aurora_ns)]
    out += [row("Aurora", "grant", f"A-G-{i}", "instrument only", "y") for i in range(6)]
    out += [row("Aurora", "contract", f"A-S-{i:02}", "service", "y") for i in range(17)]
    out += [row("Aurora CS", "contract", "CS-NS-0", "instrument only", "y"),
            row("Aurora CS", "contract", "CS-NS-1", "bundled", "y"),
            row("Aurora CS", "contract", "75N92021P00233", "unclear", "n")]
    out += [row("Aurora CS", "grant", f"CS-G-{i}", "instrument only", "y") for i in range(2)]
    out += [row("Aurora CS", "contract", f"CS-S-{i}", "service", "y") for i in range(3)]
    return out


def sample_for(rows, *, method="price 1.3", pool_size=58, seed=1):
    entries = [{"product": r["product"], "award_id": r["award_id"],
                "generated_internal_id": f"CONT_AWD_{r['award_id']}"}
               for r in rows if r["group"] == "contract" and r["auto_class"] == "service"]
    return {"method_version": method, "search_end_date": "2026-11-28", "seed": seed,
            "pool_size": pool_size,
            "pool_order": "product (Aurora, Aurora CS), award_id, generated_internal_id",
            "draw": "random.Random(seed).sample(pool, 20)", "sample": entries}


def write_folder(tmp_path, rows, *, sample=None, name=VERDICT_NAME, columns=COLUMNS):
    folder = tmp_path / "handcheck_price"
    folder.mkdir(exist_ok=True)
    with (folder / name).open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    (folder / SAMPLE_NAME).write_text(json.dumps(sample if sample is not None
                                                 else sample_for(rows)), encoding="utf-8")
    return folder


@pytest.fixture
def folder(tmp_path):
    return write_folder(tmp_path, real_shape_rows())


def only(block, which):
    entries = block[which]
    assert len(entries) == 1, entries
    return entries[0]


# ---- not hand-checked ---------------------------------------------------------------------

def test_unset_folder_is_not_hand_checked_and_never_an_error():
    block = class_accuracy("Aurora", None, current_method=CURRENT)
    for s in SETS:
        e = only(block, s)
        assert e["status"] == "not_hand_checked"
        assert e["text"] == "not hand-checked (PRICE_HANDCHECK_DIR is not set)"


def test_missing_folder_is_not_hand_checked_and_names_no_path(tmp_path):
    missing = tmp_path / "nowhere"
    block = class_accuracy("Aurora", missing, current_method=CURRENT)
    for s in SETS:
        assert only(block, s)["text"] == ("not hand-checked (the PRICE_HANDCHECK_DIR folder "
                                          "does not exist)")
    assert str(tmp_path) not in json.dumps(block)


def test_product_with_no_rows_is_not_hand_checked(folder):
    block = class_accuracy("Borealis", folder, current_method=CURRENT)
    for s in SETS:
        e = only(block, s)
        assert e["status"] == "not_hand_checked" and e["text"] == NOT_HAND_CHECKED == \
            "not hand-checked"


def test_folder_without_verdict_files_is_not_hand_checked(tmp_path):
    folder = tmp_path / "empty"
    folder.mkdir()
    block = class_accuracy("Aurora", folder, current_method=CURRENT)
    assert all(only(block, s)["text"] == "not hand-checked" for s in SETS)


# ---- the expected values ------------------------------------------------------------------

def test_aurora_values(folder):
    block = class_accuracy("Aurora", folder, current_method=CURRENT)
    ns, g, sv = (only(block, s) for s in SETS)
    assert (ns["correct"], ns["checked"], ns["unclear"]) == (25, 25, 0)
    assert ns["correct_classed_unclear"] == 2
    assert ns["design"] == "all kept non-service contracts checked"
    assert ns["text"].startswith("25 of 25 checked were correct (incl. 2 classed unclear) "
                                 "(0 '?' excluded); all kept non-service contracts checked")
    assert (g["correct"], g["checked"], g["unclear"]) == (6, 6, 0)
    assert g["text"].startswith("6 of 6 checked were correct (0 '?' excluded); "
                                "all kept grants checked")
    assert (sv["correct"], sv["checked"], sv["unclear"]) == (17, 17, 0)
    assert (sv["seed"], sv["sample_size"], sv["draw_size"], sv["pool_size"]) == (1, 17, 20, 58)
    assert sv["design"] == "random sample"
    assert sv["pool"] == "service contracts of Aurora and Aurora CS together"
    assert sv["text"].startswith(
        "17 of 17 checked were correct (0 '?' excluded); random sample: 17 of this product's "
        "records were in a seed-1 draw of 20 from 58 service contracts of Aurora and "
        "Aurora CS together")
    for e in (ns, g, sv):
        assert e["status"] == "measured"
        assert e["method_version"] == "price 1.3" and e["current_method_version"] == CURRENT
        assert e["search_end_date"] == "2026-11-28" and e["judged"] == "2026-11-28"
        assert ("method price 1.3, search end date 2026-11-28, judged 2026-11-28; "
                "measured on price 1.3; current method price 1.4") in e["text"]


def test_aurora_cs_values(folder):
    block = class_accuracy("Aurora CS", folder, current_method=CURRENT)
    ns, g, sv = (only(block, s) for s in SETS)
    assert (ns["correct"], ns["checked"]) == (2, 3)
    assert ns["correct_classed_unclear"] == 0
    assert ns["text"].startswith("2 of 3 checked were correct (0 '?' excluded)")
    assert "classed unclear" not in ns["text"]
    assert (g["correct"], g["checked"]) == (2, 2)
    assert (sv["correct"], sv["checked"], sv["sample_size"]) == (3, 3, 3)
    assert "3 of this product's records were in a seed-1 draw of 20 from 58" in sv["text"]


def test_product_match_ignores_case(folder):
    assert only(class_accuracy("aurora cs", folder, current_method=CURRENT),
                "grants")["checked"] == 2


def test_question_marks_are_excluded(tmp_path):
    rows = real_shape_rows()
    rows[0]["verdict"] = "?"
    rows[1]["verdict"] = "N"
    rows[2]["verdict"] = "Y"
    e = only(class_accuracy("Aurora", write_folder(tmp_path, rows), current_method=CURRENT),
             "non_service_contracts")
    assert (e["correct"], e["checked"], e["unclear"]) == (23, 24, 1)
    assert e["text"].startswith("23 of 24 checked were correct (incl. 2 classed unclear) "
                                "(1 '?' excluded)")


def test_same_method_has_no_current_method_wording(folder):
    block = class_accuracy("Aurora", folder, current_method="price 1.3")
    for s in SETS:
        e = only(block, s)
        assert "current method" not in e["text"] and "measured on" not in e["text"]


def test_judged_date_comes_from_the_file_name(tmp_path):
    folder = write_folder(tmp_path, real_shape_rows(),
                          name="price_class_handcheck_verdicts_2026-12-02.csv")
    assert only(class_accuracy("Aurora", folder, current_method=CURRENT),
                "grants")["judged"] == "2026-12-02"


def test_service_product_not_in_draw(tmp_path):
    rows = [r for r in real_shape_rows()
            if not (r["product"] == "Aurora CS" and r["auto_class"] == "service")]
    e = only(class_accuracy("Aurora CS", write_folder(tmp_path, rows), current_method=CURRENT),
             "service_contracts")
    assert e["status"] == "not_hand_checked"
    assert e["text"].startswith("not hand-checked (none of this product's service contracts "
                                "were in the seed-1 draw of 17 from 58")


# ---- compared with the current classes ----------------------------------------------------

def current_from(rows, changes=None, drop=()):
    """Current records as price_evidence lists them: {"contracts": [...], "grants": [...]}."""
    changes = changes or {}
    out = {"contracts": [], "grants": []}
    for r in rows:
        if r["award_id"] in drop:
            continue
        out[r["group"] + "s"].append({"award_id": r["award_id"],
                                      "class": changes.get(r["award_id"], r["auto_class"])})
    return out


def test_changed_class_under_current_method(folder):
    rows = real_shape_rows()
    current = current_from(rows, {"75N92021P00233": "bundled"})
    block = class_accuracy("Aurora CS", folder, current_method=CURRENT, current_records=current)
    ns = only(block, "non_service_contracts")
    assert ns["changed_under_current"] == 1 and ns["not_in_current_list"] == 0
    assert ns["text"].endswith(
        "; 1 of the 3 records in this check has a different class under price 1.4; "
        "its verdict was on the price 1.3 class")
    g = only(block, "grants")
    assert g["changed_under_current"] == 0
    assert "different class" not in g["text"]
    assert g["text"].endswith("; measured on price 1.3; current method price 1.4")


def test_record_no_longer_kept_alone_adds_the_line(folder):
    current = current_from(real_shape_rows(), drop={"CS-G-0"})
    g = only(class_accuracy("Aurora CS", folder, current_method=CURRENT,
                            current_records=current), "grants")
    assert g["not_in_current_list"] == 1 and g["changed_under_current"] == 0
    assert "different class" not in g["text"]
    assert g["text"].endswith("; current method price 1.4; 1 of the 2 records in this check "
                              "is not in the current list")


def test_two_records_no_longer_kept_use_are(folder):
    current = current_from(real_shape_rows(), drop={"CS-G-0", "CS-G-1"})
    g = only(class_accuracy("Aurora CS", folder, current_method=CURRENT,
                            current_records=current), "grants")
    assert g["text"].endswith("; 2 of the 2 records in this check are not in the current list")


def test_incomplete_list_still_says_not_compared_with_same_method(folder):
    current = current_from(real_shape_rows())
    current["grants"] = None
    g = only(class_accuracy("Aurora", folder, current_method="price 1.3",
                            current_records=current), "grants")
    assert g["compared_with_current"] is False
    assert g["text"].endswith("; not compared with price 1.3: the current list is incomplete")


def test_changed_and_no_longer_kept_share_the_line(folder):
    current = current_from(real_shape_rows(), {"CS-NS-0": "unclear", "CS-NS-1": "service"},
                           drop={"75N92021P00233"})
    ns = only(class_accuracy("Aurora CS", folder, current_method=CURRENT,
                             current_records=current), "non_service_contracts")
    assert (ns["changed_under_current"], ns["not_in_current_list"]) == (2, 1)
    assert ns["text"].endswith(
        "; 2 of the 3 records in this check have a different class under price 1.4; "
        "their verdicts were on the price 1.3 classes; 1 of the 3 records in this check "
        "is not in the current list")


def test_no_change_under_newer_method_adds_no_line(folder):
    current = current_from(real_shape_rows())
    block = class_accuracy("Aurora", folder, current_method=CURRENT, current_records=current)
    for s in SETS:
        e = only(block, s)
        assert e["changed_under_current"] == 0
        assert "different class" not in e["text"]
        assert e["text"].endswith("; measured on price 1.3; current method price 1.4")


def test_incomplete_current_list_is_not_compared(folder):
    current = current_from(real_shape_rows())
    current["contracts"] = None
    block = class_accuracy("Aurora", folder, current_method=CURRENT, current_records=current)
    ns = only(block, "non_service_contracts")
    assert ns["compared_with_current"] is False
    assert ns["text"].endswith("; not compared with price 1.4: the current list is incomplete")
    assert only(block, "grants")["compared_with_current"] is True


def test_same_method_unchanged_has_no_comparison_line(folder):
    current = current_from(real_shape_rows())
    e = only(class_accuracy("Aurora", folder, current_method="price 1.3",
                            current_records=current), "grants")
    assert "different class" not in e["text"]


# ---- rejection ----------------------------------------------------------------------------

def rejected_everywhere(block):
    for s in SETS:
        e = only(block, s)
        assert e["status"] == "rejected", e
        assert e["text"].startswith("hand-check file rejected: ")
    return only(block, SETS[0])["text"]


@pytest.mark.parametrize("bad", ["", "  ", "yes", "maybe", "CS", "Y?"])
def test_blank_or_unknown_verdict_rejects_the_file(tmp_path, bad):
    rows = real_shape_rows()
    rows[4]["verdict"] = bad
    folder = write_folder(tmp_path, rows)
    text = rejected_everywhere(class_accuracy("Aurora", folder, current_method=CURRENT))
    assert "A-NS-04" in text
    # the whole file is rejected, so other products in it are rejected too
    rejected_everywhere(class_accuracy("Aurora CS", folder, current_method=CURRENT))
    assert all(only(class_accuracy("Borealis", folder, current_method=CURRENT), s)["status"]
               == "not_hand_checked" for s in SETS)


def test_unknown_verdict_value_is_not_echoed(tmp_path):
    rows = real_shape_rows()
    rows[4]["verdict"] = "ECHO-ME-PLEASE"
    block = class_accuracy("Aurora", write_folder(tmp_path, rows), current_method=CURRENT)
    assert "ECHO-ME" not in json.dumps(block)
    assert "not one of Y, y, N, n, ?" in rejected_everywhere(block)


@pytest.mark.parametrize("field,value,why", [
    ("group", "idv", "group is not contract or grant"),
    ("auto_class", "purchase", "auto_class is not a known class"),
    ("award_id", "", "award_id is empty"),
])
def test_bad_cells_reject_the_file(tmp_path, field, value, why):
    rows = real_shape_rows()
    rows[3][field] = value
    folder = write_folder(tmp_path, rows, sample=sample_for(real_shape_rows()))
    assert why in rejected_everywhere(class_accuracy("Aurora", folder, current_method=CURRENT))


def test_two_different_verdicts_for_one_award_reject(tmp_path):
    rows = real_shape_rows()
    rows.append(dict(rows[0], verdict="n"))
    text = rejected_everywhere(class_accuracy("Aurora", write_folder(tmp_path, rows),
                                              current_method=CURRENT))
    assert "A-NS-00" in text and "twice" in text


def test_identical_duplicate_counts_once(tmp_path):
    rows = real_shape_rows()
    rows.append(dict(rows[0]))
    e = only(class_accuracy("Aurora", write_folder(tmp_path, rows), current_method=CURRENT),
             "non_service_contracts")
    assert e["checked"] == 25


def test_missing_column_is_not_used_and_says_so(tmp_path):
    cols = [c for c in COLUMNS if c != "auto_class"]
    folder = write_folder(tmp_path, real_shape_rows(), columns=cols,
                          sample=sample_for(real_shape_rows()))
    block = class_accuracy("Aurora", folder, current_method=CURRENT)
    text = rejected_everywhere(block)
    assert "missing column(s) ['auto_class']" in text


def test_missing_product_column_goes_to_problems(tmp_path):
    cols = [c for c in COLUMNS if c != "product"]
    folder = write_folder(tmp_path, real_shape_rows(), columns=cols,
                          sample=sample_for(real_shape_rows()))
    block = class_accuracy("Aurora", folder, current_method=CURRENT)
    assert all(only(block, s)["status"] == "not_hand_checked" for s in SETS)
    assert any("missing column(s) ['product']" in p for p in block["problems"])


def test_service_rows_must_match_the_sample(tmp_path):
    rows = real_shape_rows()
    sample = sample_for(rows)
    sample["sample"] = sample["sample"][:-1]
    text = rejected_everywhere(class_accuracy("Aurora", write_folder(tmp_path, rows,
                                                                     sample=sample),
                                              current_method=CURRENT))
    assert "service rows match no service sample file" in text


def test_no_date_in_name_rejects(tmp_path):
    folder = write_folder(tmp_path, real_shape_rows(),
                          name="price_class_handcheck_verdicts_latest.csv")
    # not matched by the date pattern, but still a verdict file by its name
    assert "no _verdicts_YYYY-MM-DD date" in rejected_everywhere(
        class_accuracy("Aurora", folder, current_method=CURRENT))


# ---- what is read and what is shown -------------------------------------------------------

def test_canary_text_never_in_output(tmp_path, folder):
    outputs = [class_accuracy(p, folder, current_method=CURRENT,
                              current_records=current_from(real_shape_rows()))
               for p in ("Aurora", "Aurora CS", "Borealis")]
    rows = real_shape_rows()
    rows[4]["verdict"] = ""
    rej = tmp_path / "rej"
    rej.mkdir()
    outputs.append(class_accuracy("Aurora", write_folder(rej, rows), current_method=CURRENT))
    dumped = json.dumps(outputs)
    for value in CANARIES.values():
        assert value not in dumped, value
    assert "CANARY" not in dumped


def test_only_the_five_columns_are_needed(tmp_path):
    cols = ["award_id", "product", "group", "auto_class", "verdict"]
    folder = write_folder(tmp_path, real_shape_rows(), columns=cols)
    e = only(class_accuracy("Aurora", folder, current_method=CURRENT), "non_service_contracts")
    assert (e["correct"], e["checked"]) == (25, 25)


def test_no_file_name_or_path_in_output(folder, tmp_path):
    dumped = json.dumps([class_accuracy(p, folder, current_method=CURRENT)
                         for p in ("Aurora", "Aurora CS", "Borealis")])
    assert VERDICT_NAME not in dumped and SAMPLE_NAME not in dumped
    assert str(tmp_path) not in dumped and ".csv" not in dumped and ".json" not in dumped


def test_block_has_the_note(folder):
    note = class_accuracy("Aurora", folder, current_method=CURRENT)["note"]
    assert "never pooled" in note and "not applied to kept_by_class or to award totals" in note
