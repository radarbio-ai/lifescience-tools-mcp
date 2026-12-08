"""The four tools as plain functions (no mcp import), returning JSON-ready dicts.

Rejected input raises InputError with a specific message; server.py turns it
into an MCP tool error. Count failures are not errors: each count is
counted (a number; 0 = nothing found), unavailable (None + reason) or
rejected (None + message), as in the core.

Nothing here adds STRICT to BROAD, adds a family row to a member row, sums
products, ranks them or describes a trend.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from instrument_adoption import accuracy, families, settings
from instrument_adoption.counts import check_years, count_adoption, is_partial
from instrument_adoption.coverage import (
    LABEL_FULL_TEXT,
    CoverageResult,
    coverage_by_year,
)
from instrument_adoption.europepmc import METHOD_VERSION
from instrument_adoption.handcheck import plain_title
from instrument_adoption.lookup import lookup_product
from instrument_adoption.registry import Product, RegistryLoad, load_registry
from instrument_adoption.sampling import load_paper
from instrument_adoption.saved_samples import ENV_SAMPLES_DIR, read_sample

from . import publisher as pub
from .budget import Budget
from .deps import Deps
from .publisher import Publisher

NEVER_ADD = "STRICT and BROAD are separate numbers; never add them together."
COVERAGE_WORDING = (f"Counts are out of {LABEL_FULL_TEXT} (the Methods search sees only "
                    "those), so they are a lower bound, not a share of all papers.")
NEVER_COMBINE = ("Each product's numbers stand alone, with its own method, coverage and "
                 "labels. Never sum them, rank them or read a trend from them; the order is "
                 "the order requested.")
ACCURACY_NOTE = ("Hand-checked samples, per set. BROAD has no single accuracy figure: the "
                 "broad_only set is BROAD minus STRICT, not all of BROAD. Separate checks are "
                 "listed separately and never pooled.")
ACCURACY_NOTE_ONE_QUERY = ("Hand-checked samples, per set. STRICT and BROAD are the same query "
                           "for this product, so the STRICT check is also the BROAD check. "
                           "Separate checks are listed separately and never pooled.")
FAMILY_ACCURACY_NOTE = "A real use here means any model of this family (members: {members})."
# For the model reading a result: appended to the server instructions and returned as
# "reporting_rules" by count_platform_adoption, compare_platforms and get_price_evidence (and
# by lookup_registry_product when the publisher is contactable); see reporting_rules().
REPORTING_RULES = (
    "Report figures one by one, exactly as given. Do not compute or state ranges ('from X to "
    "Y', 'about X-Y'), minimum or maximum, averages or medians, totals or sums, differences, "
    "ratios, growth rates or percentage changes, 'typical' values, or rankings, even "
    "approximately. Give counts only as this result states them (per year, per set, per "
    "class); never add counts across years, classes, sets or products. Describe each award "
    "record by its class as given: only 'instrument only' and 'bundled' records may be called "
    "purchases of the instrument; 'service', 'accessory / consumable' and 'unclear' records "
    "are not, and a grant's amount is the whole grant. Never combine an accuracy figure with "
    "counts or amounts: do not apply it to kept_by_class or to award totals (no 'about N "
    "real purchases'), and do not restate it as a percentage. If asked for a range, total, "
    "average or trend, say the tool does not give one and list the figures.")
# Added to the server instructions, before REPORTING_RULES, only when the publisher name and
# contact are both set (the not-covered messages then end with the contact sentence).
CONTACT_RULE = ("When a tool message gives a contact for reporting a missing or wrong "
                "product or company, give that contact to the user as written.")
# Appended after REPORTING_RULES (reporting_rules in output and the server instructions)
# only when the publisher name and contact are both set.
TELL_USER_RULE = "If a result has a tell_user field, give that text to the user word for word."


def reporting_rules(publisher: Publisher) -> str:
    """REPORTING_RULES, plus TELL_USER_RULE as the last rule when the publisher is
    contactable."""
    if publisher.contactable:
        return f"{REPORTING_RULES} {TELL_USER_RULE}"
    return REPORTING_RULES
PRE_LAUNCH_NOT_SEARCHED = "not checked: no year before launch was searched"
PRE_LAUNCH_NO_LAUNCH_YEAR = "not checked: launch year empty"
MAX_COMPARE = 4
_SAMPLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,200}")
_PER_CELL_NOTE = re.compile(r"^\d{4} \w+: unavailable \(not attempted: ")
LOCAL_FILE = "a local file"
_URL = re.compile(r"https?://\S+")
_FILE_EXT = r"(?:md|csv|tsv|json|txt|prev|bak|log|xlsx?|py|env)"
_LOCAL_PATH = re.compile(
    r"(?<![\w.:/~-])/[\w.~-]+(?:/[\w.~-]*)+"                # /abs/path (2+ parts)
    r"|(?<![\w/])(?:~|\.\.?)/[\w.~/-]*"                       # ~/x, ./x, ../x
    r"|\blocal/[\w.~/-]*"                                     # local/...
    rf"|(?<![\w/.-])[\w~-][\w.~-]*(?:/[\w.~-]+)*\.{_FILE_EXT}\b"  # name.ext, dir/name.ext
)


class InputError(ValueError):
    """The request was rejected before any Europe PMC call; message says why."""


class NotCovered(InputError):
    """A product that is not covered, in publisher wording. sentence: the message without
    the contact and relay sentences (compare_platforms gives those once for all products)."""

    def __init__(self, publisher: Publisher, sentence: str, what: str = "product"):
        super().__init__(f"{sentence} {publisher.refusal_ending(what)}")
        self.sentence = sentence


def _scrub_paths(text: str) -> str:
    """Note or error text with every file path or file name replaced by "a local file".

    For free text only (saved-sample notes, internal error text): never apply it to
    links, URLs, quotes or IDs. URLs inside the text are kept as they are.
    """
    def scrub(part: str) -> str:
        def repl(m: re.Match) -> str:
            tail = m.group(0)[len(m.group(0).rstrip(".")):]  # keep a sentence's full stop
            return LOCAL_FILE + tail
        return _LOCAL_PATH.sub(repl, part)

    out, pos = [], 0
    for m in _URL.finditer(text):
        out += [scrub(text[pos:m.start()]), m.group(0)]
        pos = m.end()
    out.append(scrub(text[pos:]))
    return "".join(out)


# ---- publisher contactable: no Registry details -----------------------------------------
# With the publisher name and contact set, output shows no Registry file or counts, row
# numbers, Checked-by initials or As-of dates, and no "Registry" or "row" in text or keys.
# Registry warnings go to the log (stderr) instead.

log = logging.getLogger(__name__)
PUBLIC_STATUS = {"not_in_registry": "not_in_list", "several_rows": "several_matches"}
# Fixed core texts that say "row", reworded (exact substrings).
_PUBLIC_TEXT = (
    ("Ambiguous row with no 'Must appear with'", "Ambiguous name with no 'Must appear with'"),
    (" family row", " family"),          # hand-check problem: "...allowed for the X family row"
)


def _public_text(text: str) -> str:
    for old, new in _PUBLIC_TEXT:
        text = text.replace(old, new)
    return text


def _public_notes(product_name: str, notes: list[str]) -> list[str]:
    """Notes with the hand-written ones replaced by their public variant, the rest reworded."""
    swap = dict(zip(settings.product_notes(product_name),
                    settings.product_notes(product_name, public=True)))
    return [_public_text(swap.get(n, n)) for n in notes]


def _public_matches(matches: list[dict]) -> list[dict]:
    return [{k: v for k, v in m.items() if k != "row"} for m in matches]


def _replace_key(d: dict, old: str, new: str, value) -> dict:
    """d with key old replaced, in place, by new = value; old is dropped when value is
    None."""
    out = {}
    for k, v in d.items():
        if k != old:
            out[k] = v
        elif value is not None:
            out[new] = value
    return out


def _log_registry_warnings(warnings: list[str]) -> None:
    for w in warnings:
        log.warning("Registry: %s", w)


def _public_accuracy(block: dict) -> dict:
    for entries in block.values():
        if isinstance(entries, list):
            for e in entries:
                if isinstance(e.get("text"), str):
                    e["text"] = _public_text(e["text"])
    return block


# ---- Registry ---------------------------------------------------------------------------

def _load(deps: Deps) -> RegistryLoad:
    return load_registry(deps.registry_path, include_not_ready=True)


def _lookup(load: RegistryLoad, name: str):
    """lookup_product, refusing non-Instrument rows when the Registry has Product Type."""
    return lookup_product(name, load.products, product_types=load.has_product_type)


_NOT_COVERED = (pub.NOT_IN_REGISTRY, pub.NOT_YET_CHECKED, pub.NOT_INCLUDED)


def _matched_type(r) -> str:
    """The product type of the single matching row ("" when none or not known)."""
    return r.matches[0].get("product_type", "") if len(r.matches) == 1 else ""


def _families(load: RegistryLoad) -> list[families.FamilyLink]:
    return families.derive_families(load.products, product_types=load.has_product_type)


def _product_dict(p: Product, product_type: bool = False,
                  links: list[families.FamilyLink] | None = None,
                  publisher: Publisher | None = None) -> dict:
    """With a contactable publisher: no registry_row, checked_by, as_of_date, ambiguous or
    must_appear_with (the must-appear term applies only to an ambiguous name, which users
    read as a mismatch); "checked" ("names checked by <name>") when the Checked by cell is
    filled; notes and family without rows."""
    links = links or []
    public = publisher is not None and publisher.contactable
    out = {
        "name": p.name, "label": settings.DISPLAY_LABELS.get(p.name, p.name),
        "company": p.company, "subcategory": p.subcategory,
        "technology_type": p.technology_type, "variants": list(p.variants),
        "ambiguous": p.ambiguous, "must_appear_with": list(p.must_appear_with),
        "launch_year": p.launch_year,
    }
    if public:
        del out["ambiguous"], out["must_appear_with"]
        checked = publisher.names_checked(p.checked_by)
        if checked:
            out["checked"] = checked
    else:
        out.update(registry_row=p.row_number, checked_by=p.checked_by,
                   as_of_date=p.as_of_date)
    out["notes"] = [*settings.product_notes(p.name, public=public),
                    *families.family_notes(p, links, rows=not public)]
    out["family"] = families.family_dict(p.row_number, links, rows=not public)
    if product_type:
        out["product_type"] = p.product_type
    return out


def resolve_ready(load: RegistryLoad, name: str, publisher: Publisher | None = None) -> Product:
    """The Ready product with exactly this name or variant, or InputError. When the
    Registry has a Product Type column, a row that is not Instrument is refused. With a
    contactable publisher, a product not covered raises NotCovered and several matches name
    the products only (no row, no "Registry")."""
    if not name or not name.strip():
        raise InputError("product name is empty")
    r = _lookup(load, name)
    if r.status == "ready" and r.product is not None:
        return r.product
    if publisher is not None and publisher.contactable:
        if r.status in _NOT_COVERED:
            raise NotCovered(publisher, publisher.not_covered(
                name, r.status, pub.NOT_COUNTED, _matched_type(r)))
        raise InputError(publisher.several_matches(
            name, [m["name"] for m in r.matches], pub.NOT_COUNTED))
    where = load.info.label if load.info else "Registry"
    if r.status == "not_in_registry":
        raise InputError(f"{name!r}: not in Registry ({where}). Names must match a product "
                         "name or variant exactly.")
    if r.status == "not_included":
        raise InputError(f"{name!r}: {r.message} (row {r.matches[0]['row']}); not counted.")
    if r.status == "not_yet_checked":
        row = r.matches[0]["row"]
        raise InputError(f"{name!r}: in Registry, not yet checked (row {row}: Ready for "
                         "server 1 is not Y); not counted.")
    rows = ", ".join(f"row {m['row']} ({m['name']}, matched on {m['matched_on']})"
                     for m in r.matches)
    raise InputError(f"{name!r}: in Registry more than once ({rows}); not choosing one.")


def _sample_ids(deps: Deps, product: str) -> list[str] | None:
    if deps.samples_dir is None or not deps.samples_dir.is_dir():
        return None
    samples, _ = accuracy.list_samples(deps.samples_dir)
    return [s.sample_id for s in samples if s.product.casefold() == product.casefold()]


def lookup_registry_product(deps: Deps, name: str) -> dict:
    if not name or not name.strip():
        raise InputError("name is empty")
    load = _load(deps)
    r = _lookup(load, name)
    publisher = deps.publisher
    public = publisher.contactable
    message = r.message
    if public:
        if r.status in _NOT_COVERED:
            message = publisher.message(name, r.status, pub.NOT_COVERED, _matched_type(r))
        elif r.status == "ready":
            message = publisher.ready_message(name)
        else:  # several_rows
            message = publisher.several_matches(name, [m["name"] for m in r.matches])
    out = {"query": name, "status": PUBLIC_STATUS.get(r.status, r.status) if public
           else r.status, "message": message}
    if not public:
        out["registry"] = load.info.to_dict() if load.info else None
    out["product"] = (_product_dict(r.product, load.has_product_type, _families(load),
                                    publisher) if r.product else None)
    out["matches"] = _public_matches(r.matches) if public else r.matches
    if r.product is not None:
        ids = _sample_ids(deps, r.product.name)
        out["saved_sample_ids"] = ids if ids is not None else (
            f"not available: {ENV_SAMPLES_DIR} is not set or its folder does not exist")
    if load.warnings:
        if public:
            _log_registry_warnings(load.warnings)
        else:
            out["registry_warnings"] = load.warnings
    if public:
        out["reporting_rules"] = reporting_rules(deps.publisher)
        if r.status in _NOT_COVERED:
            out["tell_user"] = message  # last key: the text the model is to pass on
    return out


# ---- counts -----------------------------------------------------------------------------

def _cell(o: dict | None, *, detail: bool, undefined_reason: str | None = None) -> dict:
    if o is None:
        return {"count": None, "status": "not_defined", "reason": undefined_reason}
    cell = {"count": o["count"], "status": o["status"]}
    if o["status"] != "counted":
        cell["reason"] = o["reason"]
    if o.get("fetched_at"):
        cell["fetched_at"] = o["fetched_at"]
    if o.get("from_cache"):
        cell["from_cache"] = True
    if detail:
        cell["query"] = o["query"]
    return cell


def _template(clause: str | None) -> str | None:
    return None if clause is None else f"{clause} AND PUB_YEAR:{{year}} AND NOT SRC:PPR"


def _last_complete_year(deps: Deps) -> int:
    today = deps.today()
    cutoff = settings.resolve_partial_cutoff()
    year = today.year - 1
    return year if not is_partial(year, today, cutoff) else year - 1


def _check_years(deps: Deps, start_year: int | None, end_year: int | None) -> None:
    if start_year is None and end_year is None:
        return
    current = deps.today().year
    try:
        check_years(start_year if start_year is not None else 1900,
                    end_year if end_year is not None else current, current)
    except ValueError as exc:
        raise InputError(str(exc)) from exc


def _with_years_note(entries: list[dict], counted: list[int]) -> list[dict]:
    """Each measured entry whose sample did not cover every counted year gets the note at
    the end of its text."""
    for e in entries:
        note = (accuracy.years_note(e.get("years_searched"), counted)
                if e.get("status") == "measured" else None)
        if note:
            e["text"] = f"{e['text']}. {note}"
    return entries


def _accuracy_block(deps: Deps, product: Product, counted: list[int], one_query: bool,
                    links: list[families.FamilyLink]) -> tuple[dict, list[str]]:
    """Accuracy per set. counted: the years this count covers (pre_launch entries are
    compared with the ones before the launch year only). one_query: STRICT = BROAD, so
    BROAD shows the strict check and no broad_only line."""
    report = accuracy.hand_checks(product.name, deps.samples_dir, deps.verdicts_dir,
                                  checked_by=deps.publisher_name)
    pre = ([y for y in counted if y < product.launch_year]
           if product.launch_year is not None else [])

    def strict() -> list[dict]:
        return _with_years_note(report.for_set("strict"), counted)

    broad = strict() if one_query else strict() + _with_years_note(
        report.for_set("broad_only"), counted)
    note = ACCURACY_NOTE_ONE_QUERY if one_query else ACCURACY_NOTE
    members = families.member_names(product, links)
    if members:
        note += " " + FAMILY_ACCURACY_NOTE.format(members=", ".join(members))
    return {
        "STRICT": strict(),
        "BROAD": broad,
        "pre_launch": _with_years_note(report.for_set("pre_launch"), pre),
        "note": note,
    }, report.problems


def _pre_launch(product: Product, res) -> dict:
    """pre_launch_years_with_hits, and pre_launch_years_not_counted when years before the
    launch year were searched. A string says the check was not made, so an empty list
    always means "searched, counted, no hits"."""
    if product.launch_year is None:
        return {"pre_launch_years_with_hits": PRE_LAUNCH_NO_LAUNCH_YEAR}
    pre = [yc for yc in res.years if yc.year < product.launch_year]
    if not pre:
        return {"pre_launch_years_with_hits": PRE_LAUNCH_NOT_SEARCHED}
    hits, not_counted = [], []
    for yc in pre:
        if any(c is not None and c > 0 for c in (yc.strict, yc.broad)):
            hits.append(yc.year)
        elif any(o["status"] != "counted" for k, o in yc.outcomes.items()
                 if k in ("strict", "broad")):
            not_counted.append(yc.year)  # no hit seen, and a STRICT or BROAD count missing
    return {"pre_launch_years_with_hits": hits, "pre_launch_years_not_counted": not_counted}


def _count_one(deps: Deps, product: Product, load: RegistryLoad, start_year: int | None,
               end_year: int | None, budget: Budget, detail: bool,
               links: list[families.FamilyLink]) -> dict:
    public = deps.publisher.contactable
    skipped_before = budget.calls_skipped
    res = count_adoption(product, deps.epmc, today=deps.today, start_year=start_year,
                         end_year=end_year, before_call=budget.before_call,
                         family_notes=families.family_notes(product, links, rows=not public))
    years = [yc.year for yc in res.years]
    cov: CoverageResult = coverage_by_year(
        deps.epmc, years, check_year=_last_complete_year(deps),
        partial_years={yc.year for yc in res.years if yc.partial},
        before_call=budget.before_call)
    cov_by_year = {c.year: c for c in cov.years}
    acc, acc_problems = _accuracy_block(deps, product, years, res.strict_equals_broad, links)

    rows = []
    for yc in res.years:
        o = yc.outcomes
        row = {
            "year": yc.year, "partial": yc.partial,
            "pre_launch": product.launch_year is not None and yc.year < product.launch_year,
            "strict": _cell(o.get("strict"), detail=detail,
                            undefined_reason="no STRICT terms (every name is bare)"),
            "broad": _cell(o.get("broad"), detail=detail,
                           undefined_reason="nothing queryable for BROAD"),
            "baseline": _cell(o.get("baseline"), detail=detail),
        }
        c = cov_by_year.get(yc.year)
        if c is None:
            reason = ("coverage not reported: field check did not pass ("
                      + "; ".join(cov.field_check.problems) + ")")
            row["coverage"] = {"status": "unavailable", "reason": reason}
        else:
            row["coverage"] = {
                "papers_whose_full_text_europe_pmc_holds": _cell(
                    c.outcomes.get("full_text"), detail=detail),
                "records_in_europe_pmc": _cell(c.outcomes.get("total"), detail=detail),
                "open_access_share_of_full_text": c.open_access_share,
            }
        rows.append(row)

    skipped = budget.calls_skipped - skipped_before
    notes = [n for n in [*res.notes, *cov.notes] if not _PER_CELL_NOTE.match(n)]
    if skipped:
        notes.insert(0, f"{skipped} Europe PMC call(s) not attempted: {budget.reason}. "
                        "Those counts are unavailable (None), not 0.")
    notes.extend(f"hand-check: {p}" for p in acc_problems)
    if public:
        notes = _public_notes(product.name, notes)
        _public_accuracy(acc)
        _log_registry_warnings(load.warnings)
    else:
        notes.extend(f"Registry: {w}" for w in load.warnings)
    out = {
        "product": res.product, "label": res.label, "company": res.company,
        "launch_year": res.launch_year,
        "family": families.family_dict(product.row_number, links, rows=not public),
        "complete": skipped == 0,
        "never_add": NEVER_ADD,
        "coverage_wording": COVERAGE_WORDING,
        "baseline_term": res.baseline_term,
        "method_version": res.provenance["method_version"],
        "source": res.provenance["source"], "endpoint": res.provenance["endpoint"],
        "run_started_at": res.provenance["run_started_at"],
        "registry": res.provenance["registry"],
        "queries": {
            "strict": _template(res.strict_clause), "broad": _template(res.broad_clause),
            "baseline": _template(res.baseline_clause),
            "full_text": "PUB_YEAR:{year} AND NOT SRC:PPR AND HAS_FT:Y",
            "records": "PUB_YEAR:{year} AND NOT SRC:PPR",
            "open_access": "PUB_YEAR:{year} AND NOT SRC:PPR AND HAS_FT:Y AND OPEN_ACCESS:Y",
        },
        **_pre_launch(product, res),
        "years": rows,
        "coverage_field_check": {"ok": cov.field_check.ok, "year": cov.field_check.year,
                                 "problems": cov.field_check.problems},
        "accuracy": acc,
        "notes": list(dict.fromkeys(notes)),
    }
    if res.strict_equals_broad:
        out["strict_equals_broad"] = True
    if public:
        out = _replace_key(out, "registry", "checked",
                           deps.publisher.names_checked(product.checked_by))
    return out


def _incomplete_hint(deps: Deps) -> str:
    where = ("in the cache file" if deps.cache_is_persistent
             else "in memory while this server runs")
    return (f"Call again with the same arguments: counts already fetched are kept {where} "
            "and come back without a new request.")


def count_platform_adoption(deps: Deps, product: str, start_year: int | None,
                            end_year: int | None, budget: Budget, detail: bool = False) -> dict:
    _check_years(deps, start_year, end_year)
    load = _load(deps)
    p = resolve_ready(load, product, deps.publisher)
    out = _count_one(deps, p, load, start_year, end_year, budget, detail, _families(load))
    out["reporting_rules"] = reporting_rules(deps.publisher)
    out["time_limit_seconds"] = budget.seconds
    if not out["complete"]:
        out["next_step"] = _incomplete_hint(deps)
    return out


def compare_platforms(deps: Deps, products: list[str], start_year: int | None,
                      end_year: int | None, budget: Budget, detail: bool = False) -> dict:
    if not 2 <= len(products) <= MAX_COMPARE:
        raise InputError(f"give 2 to {MAX_COMPARE} products; got {len(products)}")
    _check_years(deps, start_year, end_year)
    load = _load(deps)
    resolved: list[Product] = []
    errors: list[InputError] = []
    for name in products:
        try:
            resolved.append(resolve_ready(load, name, deps.publisher))
        except InputError as exc:
            errors.append(exc)
    public = deps.publisher.contactable
    if errors and any(isinstance(e, NotCovered) for e in errors):
        # one contact sentence and one relay request for all products, after their own
        raise InputError(" ".join(e.sentence if isinstance(e, NotCovered) else str(e)
                                  for e in errors) + " " + deps.publisher.refusal_ending())
    if errors:  # with the publisher contactable every message is whole sentences
        raise InputError((" " if public else "; ").join(str(e) for e in errors))
    rows = [p.row_number for p in resolved]
    dupes = sorted({p.name for p in resolved if rows.count(p.row_number) > 1})
    if dupes:
        what = "product" if public else "Registry row"
        raise InputError(f"the same {what} was asked for twice: {dupes}")

    notes: list[str] = []
    names = {p.name for p in resolved}
    for family, members in settings.FAMILY_MEMBERS.items():
        for member in members:
            if family in names and member in names:
                label = settings.DISPLAY_LABELS.get(family, family)
                notes.append(f"{label} already includes {member} papers; never add the "
                             f"{family} and {member} {'counts' if public else 'rows'}.")
    links = _families(load)
    notes.extend(families.compare_notes(resolved, links, rows=not public))
    results = [_count_one(deps, p, load, start_year, end_year, budget, detail, links)
               for p in resolved]
    out = {
        "never_combine": NEVER_COMBINE,
        "never_add": NEVER_ADD,
        "reporting_rules": reporting_rules(deps.publisher),
        "complete": all(r["complete"] for r in results),
        "time_limit_seconds": budget.seconds,
        "notes": notes,
        "products": results,
    }
    if not out["complete"]:
        out["next_step"] = _incomplete_hint(deps)
    return out


# ---- evidence ---------------------------------------------------------------------------

def _sample_path(deps: Deps, sample_id: str) -> Path:
    if deps.samples_dir is None:
        raise InputError(f"{ENV_SAMPLES_DIR} is not set, so saved samples cannot be read")
    if not deps.samples_dir.is_dir():
        raise InputError(f"the {ENV_SAMPLES_DIR} folder does not exist")
    if not _SAMPLE_ID.fullmatch(sample_id or "") or ".." in sample_id:
        raise InputError(f"{sample_id!r} is not a sample ID (letters, digits, '.', '_', '-'; "
                         "the saved sample's file name without .json)")
    known = {p.stem: p for p in deps.samples_dir.glob("*.json")}
    if sample_id not in known:
        if deps.publisher.contactable:  # IDs of other products are not listed
            raise InputError(f"no saved sample with ID {sample_id!r}; take the sample ID from "
                             "the lookup or count result for that product.")
        shown = sorted(known)[:20]
        raise InputError(f"no saved sample with ID {sample_id!r}; saved samples: {shown}")
    return known[sample_id]


def get_adoption_evidence(deps: Deps, sample_id: str, offset: int, limit: int,
                          budget: Budget) -> dict:
    path = _sample_path(deps, sample_id)
    try:
        saved = read_sample(path)
    except (ValueError, KeyError, TypeError) as exc:
        raise InputError(f"saved sample {sample_id!r} cannot be read: {exc}") from exc
    if offset >= len(saved.papers) and saved.papers:
        raise InputError(f"offset {offset} is past the end; the sample has "
                         f"{len(saved.papers)} papers (offsets 0-{len(saved.papers) - 1})")
    load = _load(deps)
    r = _lookup(load, saved.product)
    if r.status not in ("ready", "not_yet_checked") or len(r.matches) != 1:
        if deps.publisher.contactable and r.status in _NOT_COVERED:
            raise NotCovered(deps.publisher, f"saved sample {sample_id!r}: " + (
                deps.publisher.not_covered(saved.product, r.status,
                                           pub.SENTENCES_NOT_SEARCHED, _matched_type(r))))
        if deps.publisher.contactable:  # several matches
            raise InputError(f"saved sample {sample_id!r}: " + deps.publisher.several_matches(
                saved.product, [m["name"] for m in r.matches], pub.SENTENCES_NOT_SEARCHED,
                full_name=False))
        raise InputError(f"saved sample {sample_id!r} is of {saved.product!r}, which is "
                         f"{r.message} ({load.info.label if load.info else 'Registry'}); "
                         "its sentences cannot be searched")
    product = next(p for p in load.products if p.row_number == r.matches[0]["row"])

    page = saved.papers[offset:offset + limit]
    papers = []
    for i, selected in enumerate(page, start=offset):
        stop = budget.before_call(selected.id)
        if stop is not None:
            p = selected
            p.quote_note = f"not loaded: {stop}; call again with offset={i}"
        else:
            p = load_paper(deps.epmc, product, selected)
        papers.append({
            "index": i, "source": p.source, "id": p.id, "pmcid": p.pmcid,
            "title": plain_title(p.title), "year": p.year, "journal": p.journal,
            "europepmc_url": p.europepmc_url, "doi_url": p.doi_url,
            "open_access": p.open_access, "quote": p.quote,
            "quote_note": p.quote_note or None,
        })
    end = offset + len(page)
    notes = [_scrub_paths(n) for n in saved.notes]  # free text written at save time
    if saved.method_version != METHOD_VERSION:
        notes.append(f"sample was drawn under method {saved.method_version}; counts now use "
                     f"method {METHOD_VERSION}, so the set it was drawn from may differ")
    check = accuracy.hand_checks(saved.product, deps.samples_dir, deps.verdicts_dir,
                                 checked_by=deps.publisher_name)
    mine = [e.text for e in check.by_set.get(saved.which, []) if e.sample_id == sample_id]
    if deps.publisher.contactable:
        mine = [_public_text(t) for t in mine]
    out = {
        "sample_id": sample_id, "product": saved.product,
        "label": settings.DISPLAY_LABELS.get(saved.product, saved.product),
        "set": saved.which, "measures": accuracy.SET_MEANING.get(saved.which, saved.which),
        "seed": saved.seed, "method_version": saved.method_version,
        "set_size": saved.population, "years_searched": saved.years_searched,
        "query": saved.query, "papers_in_sample": len(saved.papers),
        "offset": offset, "returned": len(papers),
        "next_offset": end if end < len(saved.papers) else None,
        "complete": budget.complete,
        "hand_check": mine or [accuracy.NOT_HAND_CHECKED],
        "quote_source": ("Sentences come from Europe PMC's full text, fetched now; "
                         "\"quote unavailable\" when it cannot be fetched or has no "
                         "matching sentence."),
        "notes": notes,
        "papers": papers,
    }
    if not budget.complete:
        out["time_limit_seconds"] = budget.seconds
    return out

