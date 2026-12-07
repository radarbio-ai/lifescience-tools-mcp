"""Measured accuracy of the automatic price classes, from hand-check verdict files.

The folder is named by PRICE_HANDCHECK_DIR (no default). It holds:
  - verdict files, <anything>_verdicts_<YYYY-MM-DD>.csv (the date is the date judged), and
  - service sample JSON files (method_version, search_end_date, seed, pool_size, sample).

Only the award_id, product, group, auto_class and verdict columns of a verdict file are read.
Every other column (notes, correct_class, descriptions, ...) is dropped as each row is read
and never returned. File names and paths are never returned either.

Sets, per product, from group and auto_class:
  non_service_contracts  contracts not classed "service" (all kept ones were checked)
  grants                 grants (all kept ones were checked)
  service_contracts      contracts classed "service": a random sample. A verdict file is
                         linked to the sample file whose (product, award_id) pairs are exactly
                         its service rows; the seed, draw size, pool size, method and search
                         end date come from that sample file. One draw covers every product
                         in the file (one pool), so the text says so.

Verdicts: Y/y = the automatic class was correct, N/n = it was not, ? = unclear (excluded).
An empty or unknown verdict, an unknown group or class, an empty award_id, a missing column,
one award listed twice with different values, no date in the file name, or service rows
that match no sample file rejects the whole file, for every product in it. A rejected cell's
value is never echoed. Separate verdict files are listed separately, never pooled.

With current_records (the current price_evidence lists), each set gives
changed_under_current and not_in_current_list. Its text adds a line only when at least one
checked record has a different class now or is no longer in the current list (either is
enough). An incomplete current list says "not compared".
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import settings
from .classify import ACCESSORY, BUNDLED, INSTRUMENT_ONLY, SERVICE, UNCLEAR

SETS = ("non_service_contracts", "grants", "service_contracts")
DESIGN = {"non_service_contracts": "all kept non-service contracts checked",
          "grants": "all kept grants checked",
          "service_contracts": "random sample"}
NOT_HAND_CHECKED = "not hand-checked"
NOTE = ("Hand-check of the automatic classes, per set; sets and separate checks are never "
        "pooled. Accuracy is not applied to kept_by_class or to award totals.")
COLUMNS = ("award_id", "product", "group", "auto_class", "verdict")
VERDICTS = {"Y": True, "y": True, "N": False, "n": False, "?": None}
GROUPS = {"contract": "contracts", "grant": "grants"}
KNOWN_CLASSES = (INSTRUMENT_ONLY, BUNDLED, SERVICE, ACCESSORY, UNCLEAR)
VERDICT_FILE_GLOB = "*_verdicts_*.csv"
_JUDGED = re.compile(r"_verdicts_(\d{4}-\d{2}-\d{2})(?:_(\d+))?\.csv$")
_SAMPLE_KEYS = ("method_version", "search_end_date", "seed", "pool_size", "sample")


@dataclass(frozen=True)
class Row:
    product: str        # as written in the file
    group: str          # "contract" | "grant"
    award_id: str
    auto_class: str
    verdict: bool | None

    @property
    def set(self) -> str:
        if self.group == "grant":
            return "grants"
        return "service_contracts" if self.auto_class == SERVICE else "non_service_contracts"


@dataclass
class VerdictFile:
    judged: str | None
    label: str
    rows: list[Row] = field(default_factory=list)
    products: list[str] = field(default_factory=list)  # first appearance order, as written
    problems: list[str] = field(default_factory=list)  # any problem rejects the file


@dataclass(frozen=True)
class Sample:
    method_version: str
    search_end_date: str
    seed: object
    pool_size: object
    pairs: frozenset[tuple[str, str]]  # (product casefold, award_id)
    draw_size: int


def read_verdict_file(path: Path) -> VerdictFile:
    m = _JUDGED.search(path.name)
    judged = m.group(1) if m else None
    label = ("verdict file judged " + judged + (f" (#{m.group(2)})" if m.group(2) else "")
             if m else "a verdict file")
    vf = VerdictFile(judged, label)
    if judged is None:
        vf.problems.append(f"{label}: no _verdicts_YYYY-MM-DD date in the file name")
    seen: dict[tuple[str, str, str], Row] = {}
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            names = reader.fieldnames or []
            missing = [c for c in COLUMNS if c not in names]
            if missing:
                vf.problems.append(f"{label}: missing column(s) {missing}")
            for line_no, raw in enumerate(reader, start=2):
                cells = {c: (raw.get(c) or "").strip() for c in COLUMNS}
                raw.clear()  # nothing but the five columns leaves this loop
                if missing:
                    if cells["product"] and cells["product"] not in vf.products:
                        vf.products.append(cells["product"])
                    continue
                where = f"{label} line {line_no}" + (f" (award {cells['award_id']})"
                                                     if cells["award_id"] else "")
                bad = []
                if not cells["product"]:
                    bad.append("product is empty")
                elif cells["product"] not in vf.products:
                    vf.products.append(cells["product"])
                if not cells["award_id"]:
                    bad.append("award_id is empty")
                group = cells["group"].lower()
                if group not in GROUPS:
                    bad.append("group is not contract or grant")
                if cells["auto_class"] not in KNOWN_CLASSES:
                    bad.append("auto_class is not a known class")
                if not cells["verdict"]:
                    bad.append("verdict is empty")
                elif cells["verdict"] not in VERDICTS:
                    bad.append("verdict is not one of Y, y, N, n, ?")
                if bad:
                    vf.problems.append(f"{where}: " + ", ".join(bad))
                    continue
                r = Row(cells["product"], group, cells["award_id"], cells["auto_class"],
                        VERDICTS[cells["verdict"]])
                key = (r.product.casefold(), r.group, r.award_id)
                old = seen.get(key)
                if old is None:
                    seen[key] = r
                    vf.rows.append(r)
                elif old != r:
                    vf.problems.append(f"{label}: award {r.award_id} ({r.product}, {r.group}) "
                                       "appears twice with different values")
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        vf.problems.append(f"{label}: could not be read ({type(exc).__name__})")
    return vf


def read_samples(folder: Path) -> tuple[list[Sample], list[str]]:
    samples: list[Sample] = []
    problems: list[str] = []
    for path in sorted(folder.glob("*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            problems.append(f"a JSON file in the folder is not readable ({type(exc).__name__})")
            continue
        if (not isinstance(rec, dict) or any(k not in rec for k in _SAMPLE_KEYS)
                or not isinstance(rec["sample"], list)
                or not all(isinstance(e, dict) and "product" in e and "award_id" in e
                           for e in rec["sample"])):
            problems.append("a JSON file in the folder is not a service sample (ignored)")
            continue
        samples.append(Sample(
            method_version=str(rec["method_version"]),
            search_end_date=str(rec["search_end_date"]), seed=rec["seed"],
            pool_size=rec["pool_size"],
            pairs=frozenset((str(e["product"]).casefold(), str(e["award_id"]))
                            for e in rec["sample"]),
            draw_size=len(rec["sample"])))
    return samples, problems


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _pool(products: list[str]) -> str:
    return f"service contracts of {_and(products)}" + (" together" if len(products) > 1 else "")


def _comparison(rows: list[Row], which: str, current_records: dict | None, method: str,
                current_method: str) -> tuple[dict, str]:
    if current_records is None:
        return {}, ""
    group = "grants" if which == "grants" else "contracts"
    records = current_records.get(group)
    if records is None:
        return ({"compared_with_current": False},
                f"; not compared with {current_method}: the current list is incomplete")
    now = {str(r.get("award_id")): r.get("class") for r in records}
    changed = sum(1 for r in rows if r.award_id in now and now[r.award_id] != r.auto_class)
    gone = sum(1 for r in rows if r.award_id not in now)
    fields = {"compared_with_current": True, "changed_under_current": changed,
              "not_in_current_list": gone}
    n = len(rows)
    text = ""  # a line only when a checked record changed class or is no longer listed
    if changed == 1:
        text = (f"; 1 of the {n} records in this check has a different class under "
                f"{current_method}; its verdict was on the {method} class")
    elif changed:
        text = (f"; {changed} of the {n} records in this check have a different class under "
                f"{current_method}; their verdicts were on the {method} classes")
    if gone:
        text += (f"; {gone} of the {n} records in this check "
                 f"{'is' if gone == 1 else 'are'} not in the current list")
    return fields, text


def _entry(which: str, rows: list[Row], vf: VerdictFile, s: Sample, current_method: str,
           current_records: dict | None, checked_by: str | None = None) -> dict:
    if not rows:
        if which == "service_contracts":
            return {"status": "not_hand_checked",
                    "text": (f"{NOT_HAND_CHECKED} (none of this product's service contracts "
                             f"were in the seed-{s.seed} draw of {s.draw_size} from "
                             f"{s.pool_size} {_pool(vf.products)})")}
        return {"status": "not_hand_checked", "text": NOT_HAND_CHECKED}
    correct = sum(1 for r in rows if r.verdict is True)
    wrong = sum(1 for r in rows if r.verdict is False)
    unclear = sum(1 for r in rows if r.verdict is None)
    classed_unclear = sum(1 for r in rows if r.verdict is True and r.auto_class == UNCLEAR)
    checked = correct + wrong
    phrase = f"hand-checked by {checked_by}" if checked_by else "checked"
    text = (f"{correct} of {checked} {phrase} were correct"
            + (f" (incl. {classed_unclear} classed unclear)" if classed_unclear else "")
            + f" ({unclear} '?' excluded); ")
    out: dict = {"status": "measured", "design": DESIGN[which], "correct": correct,
                 "checked": checked, "unclear": unclear,
                 "correct_classed_unclear": classed_unclear}
    if which == "service_contracts":
        out.update(seed=s.seed, sample_size=len(rows), draw_size=s.draw_size,
                   pool_size=s.pool_size, pool=_pool(vf.products))
        text += (f"random sample: {len(rows)} of this product's records were in a "
                 f"seed-{s.seed} draw of {s.draw_size} from {s.pool_size} {_pool(vf.products)}")
    else:
        text += DESIGN[which]
    out.update(method_version=s.method_version, current_method_version=current_method,
               search_end_date=s.search_end_date, judged=vf.judged)
    text += (f"; method {s.method_version}, search end date {s.search_end_date}, "
             f"judged {vf.judged}")
    if s.method_version != current_method:
        text += f"; measured on {s.method_version}; current method {current_method}"
    fields, line = _comparison(rows, which, current_records, s.method_version, current_method)
    out.update(fields)
    out["text"] = text + line
    return out


def _not_checked(text: str, problems: list[str] | None = None) -> dict:
    block: dict = {s: [{"status": "not_hand_checked", "text": text}] for s in SETS}
    block["note"] = NOTE
    if problems:
        block["problems"] = problems
    return block


def class_accuracy(product: str, folder: Path | None, *, current_method: str,
                   current_records: dict | None = None, checked_by: str | None = None) -> dict:
    """The class_accuracy block for one product. Never raises for a missing or bad file.
    checked_by: the publisher name; the text then reads "N of M hand-checked by <name>
    were correct"."""
    var = settings.ENV_HANDCHECK_DIR
    if folder is None:
        return _not_checked(f"{NOT_HAND_CHECKED} ({var} is not set)")
    if not folder.is_dir():
        return _not_checked(f"{NOT_HAND_CHECKED} (the {var} folder does not exist)")
    samples, problems = read_samples(folder)
    want = product.casefold()
    by_set: dict[str, list[dict]] = {s: [] for s in SETS}
    for path in sorted(folder.glob(VERDICT_FILE_GLOB)):
        vf = read_verdict_file(path)
        mine = [r for r in vf.rows if r.product.casefold() == want]
        if not any(p.casefold() == want for p in vf.products):
            if vf.problems and not vf.products:
                problems.append("a verdict file was not used: " + "; ".join(vf.problems))
            continue
        service = frozenset((r.product.casefold(), r.award_id) for r in vf.rows
                            if r.set == "service_contracts")
        sample = next((s for s in samples if s.pairs == service), None)
        if sample is None and not vf.problems:
            vf.problems.append(f"{vf.label}: its service rows match no service sample file "
                               "in the folder")
        if vf.problems:
            text = "hand-check file rejected: " + "; ".join(vf.problems)
            for s in SETS:
                by_set[s].append({"status": "rejected", "judged": vf.judged, "text": text})
            continue
        for s in SETS:
            rows = [r for r in mine if r.set == s]
            by_set[s].append(_entry(s, rows, vf, sample, current_method, current_records,
                                    checked_by))
    for s in SETS:
        by_set[s].sort(key=lambda e: e.get("judged") or "")
        if not by_set[s]:
            by_set[s] = [{"status": "not_hand_checked", "text": NOT_HAND_CHECKED}]
    block: dict = {**by_set, "note": NOTE}
    if problems:
        block["problems"] = problems
    return block
