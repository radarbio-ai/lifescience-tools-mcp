"""Price evidence for one Registry row: USAspending award records that name it.

Steps, per award group (contracts and grants, separate lists):
  1. Terms: the row's name and variants. Ambiguous = Y rows do not send the product name
     or one-word variants on their own (bare names, listed as not sent). A term containing
     a shorter term of the row is
     not sent (its records are a subset); it is listed with covered_by.
  2. One count call per term, then the paged search (skipped when the count is 0, or
     over the page cap, which makes the list incomplete with no records).
  3. Local checks, in order, on the full description: whole-word phrase match, where a
     term ending in a letter may run on into digits ("CS5-LASER") (else "prefix_only"),
     "Must appear with" for ambiguous rows, and siblings named. Then, for grants only:
     every word of one of the row's terms must be in the title (grant_title: the text
     before the first " - "), else "named_in_abstract_only". Excluded records
     are counted and their award IDs listed; they are never silently dropped.
     must_appear_missing.status says whether the "Must appear with" check ran (see
     _must_appear_status); its terms are listed only when it did.
  4. Each kept record is classified (rules; grants on the title only; measured accuracy
     is in class_accuracy, added by the tool wrapper)
     and flagged. Its award total is total_obligation from the award detail, fetched
     unless it is a service record.
No range, average, sum or ranking is computed for output. kept_by_class counts the kept
records per class (records, never amounts). The outlier flag compares one record with the
middle value (median) of comparable records' award totals; that value is not shown.
"""

from __future__ import annotations

import datetime as dt
import statistics

from instrument_adoption.counts import registry_provenance
from instrument_adoption.queries import is_bare
from instrument_adoption.registry import Product

from . import settings
from .classify import (
    ACCESSORY,
    BUNDLED,
    INSTRUMENT_ONLY,
    SERVICE,
    UNCLEAR,
    classify,
    dla_cut_off,
    grant_title,
)
from .siblings import Sibling, find_siblings, siblings_named
from .textmatch import (
    mask_terms,
    must_appear_ok,
    normalize,
    phrase_in,
    phrase_in_digits,
    tokens_in,
)
from .usaspending import BeforeCall, ListOutcome, USAspending

GROUP_ORDER = ("contracts", "grants")
CLASSES = (INSTRUMENT_ONLY, BUNDLED, SERVICE, ACCESSORY, UNCLEAR)  # kept_by_class order


def plan_terms(product: Product) -> tuple[list[str], list[dict], list[dict]]:
    """(terms to send, terms not sent with why, terms covered with covered_by)."""
    not_sent = [{"term": t, "why": settings.WHY_BARE}
                for t in product.all_names if is_bare(product, t)]
    candidates = [t for t in product.all_names if not is_bare(product, t) and normalize(t)]
    searched: list[str] = []
    covered: list[dict] = []
    for t in candidates:
        cover = [u for u in candidates
                 if u is not t and normalize(u) != normalize(t) and phrase_in(u, t)]
        same = [u for u in searched if normalize(u) == normalize(t)]
        if same:
            covered.append({"term": t, "covered_by": same[0]})
        elif cover:
            covered.append({"term": t, "covered_by": min(cover, key=lambda u: len(normalize(u)))})
        else:
            searched.append(t)
    return searched, not_sent, covered


def _other_products(description: str, product: Product, products: list[Product],
                    siblings: list[Sibling]) -> tuple[str, ...]:
    """Other Registry rows named in the description (not this row, not a sibling), outside
    this row's own names: those names are blanked out first (longest first, as in the own
    re-check), so "Cytek Aurora" counts for the Aurora CS row only where it is not part of
    "Cytek Aurora CS" ("CYTEK AURORA 4 AND CYTEK AURORA CS ..."). A bare name of an
    ambiguous row counts only when one of that row's "Must appear with" terms is in the
    description (as in BROAD): "... CYTEK AURORA-CS 5L ... SORTER AND AURORA 5-LASER ..."
    names Aurora (row 3) for the Aurora CS row."""
    sibling_rows = {s.row for s in siblings}
    rest = f" {mask_terms(description, product.all_names)} "
    out: list[str] = []
    for p in products:
        if p.row_number == product.row_number or p.row_number in sibling_rows:
            continue
        for t in p.all_names:
            if not normalize(t):
                continue
            if is_bare(p, t) and not any(phrase_in(m, description) for m in p.must_appear_with):
                continue
            if f" {normalize(t)} " in rest:
                out.append(f"{p.name} (row {p.row_number})")
                break
    return tuple(out)


def _agency(row: dict) -> str | None:
    top, sub = row.get("Awarding Agency"), row.get("Awarding Sub Agency")
    if top and sub and sub != top:
        return f"{top} / {sub}"
    return top or sub


def _empty_excluded() -> dict:
    return {"sibling_model": {"count": 0, "award_ids": [], "siblings": []},
            "prefix_only": {"count": 0, "award_ids": []},
            "must_appear_missing": {"count": 0, "award_ids": []},
            "named_in_abstract_only": {"count": 0, "award_ids": []}}


def _must_appear_status(product: Product, reached: int) -> str:
    """Whether the "Must appear with" check ran (as must_appear_ok applies it): only for an
    Ambiguous = Y row with terms, and only when at least one record reached the check. The
    row's own reason comes first."""
    if not product.ambiguous:
        return settings.MUST_APPEAR_NOT_AMBIGUOUS
    if not product.must_appear_with:
        return settings.MUST_APPEAR_NO_TERM
    if not reached:
        return settings.MUST_APPEAR_NO_RECORD
    return settings.MUST_APPEAR_APPLIED


def _must_appear_block(product: Product, block: dict, reached: int) -> dict:
    """status, count, award_ids, and must_appear_with only when the check was applied."""
    status = _must_appear_status(product, reached)
    out = {"status": status, **block}
    if status == settings.MUST_APPEAR_APPLIED:
        out["must_appear_with"] = list(product.must_appear_with)
    return out


def _title_terms(product: Product) -> list[str]:
    """The row's terms a grant title is tested against (bare ambiguous names excluded)."""
    return [t for t in product.all_names if not is_bare(product, t) and normalize(t)]


def _outlier_flags(records: list[dict]) -> None:
    """Adds the outlier flags (rule decided before results were seen)."""
    def amount(r: dict) -> float | None:
        a = r["amount"]
        return a.get("award_total_total_obligation") if a.get("status") == "fetched" else None

    for r in records:
        a = amount(r)
        if a is None or r["class"] in (SERVICE, ACCESSORY):
            continue
        if a <= 0:
            r["flags"].append("zero or negative obligation")
        elif a < settings.SMALL_AMOUNT:
            r["flags"].append("too small for an instrument (under $5,000)")

    pool = [r for r in records if r["class"] == INSTRUMENT_ONLY
            and (amount(r) or 0) >= settings.SMALL_AMOUNT]
    for r in records:
        if r["class"] != INSTRUMENT_ONLY or amount(r) is None:
            continue
        k = r["laser_count"]
        same = [x for x in pool if x["laser_count"] == k] if k is not None else []
        if len(same) >= settings.OUTLIER_MIN_GROUP:
            group, basis = same, f"{len(same)} instrument-only records with {k} lasers"
        else:
            group, basis = pool, f"{len(pool)} instrument-only records in this list"
        if r not in group or len(group) < settings.OUTLIER_MIN_GROUP:
            r["flags"].append("outlier check not possible (fewer than 4 comparable records)")
            continue
        middle = statistics.median(amount(x) for x in group if x is not r)
        a = amount(r)
        if a > settings.OUTLIER_HIGH * middle:
            r["flags"].append(f"outlier: more than 2× {settings.OUTLIER_BASIS} ({basis})")
        elif a < settings.OUTLIER_LOW * middle:
            r["flags"].append(f"outlier: less than half {settings.OUTLIER_BASIS} ({basis})")


def _record(row: dict, group: str, product: Product, products: list[Product],
            siblings: list[Sibling], fetcher: USAspending,
            before_call: BeforeCall | None) -> dict:
    desc = row.get("Description") or ""
    gid = row.get("generated_internal_id")
    cut = dla_cut_off(desc, row.get("Awarding Sub Agency"))
    own = tuple(product.all_names)
    judged = grant_title(desc) if group == "grants" else desc
    c = classify(judged, own_terms=own, cut_off=cut,
                 other_products=_other_products(judged, product, products, siblings),
                 digit_after_name=product.name in settings.DIGIT_AFTER_NAME_ROWS)
    flags: list[str] = []
    if cut:
        flags.append(settings.CUT_OFF_FLAG)
    if group == "grants":
        flags.append(settings.GRANT_FLAG)
        flags.append(settings.GRANT_TITLE_FLAG)
    signed = row.get(settings.SIGNED_DATE_FIELD)
    if c.label == SERVICE:
        amount: dict = {"status": "not fetched: service record"}
    else:
        d = fetcher.award_detail(gid, before_call=before_call)
        if d.status == "fetched":
            amount = {"status": "fetched", "award_total_total_obligation": d.total_obligation,
                      "fetched_at": d.request.fetched_at, "from_cache": d.request.from_cache}
            if d.date_signed and signed and d.date_signed[:10] != signed[:10]:
                flags.append(f"date_signed in award detail ({d.date_signed[:10]}) differs from "
                             f"{settings.SIGNED_DATE_FIELD} ({signed[:10]})")
        else:
            amount = {"status": d.status, "reason": d.reason}
    return {
        "award_id": row.get("Award ID"), "generated_internal_id": gid,
        "link": settings.AWARD_PAGE_URL.format(id=gid) if gid else None,
        "signed_date": signed, "signed_date_field": settings.SIGNED_DATE_FIELD,
        "recipient": row.get("Recipient Name"), "awarding_agency": _agency(row),
        "description": desc,
        "matched_terms": [t for t in product.all_names
                          if not is_bare(product, t) and phrase_in_digits(t, desc)],
        "class": c.label, "class_reasons": list(c.reasons), "class_basis": c.basis,
        "configuration": c.configuration, "laser_count": c.laser_count,
        "amount": amount, "flags": flags,
    }


def _group_list(group: str, term_outcomes: list[ListOutcome], product: Product,
                products: list[Product], siblings: list[Sibling], searched: list[str],
                fetcher: USAspending, before_call: BeforeCall | None) -> dict:
    requests = [lg.to_dict() for o in term_outcomes for lg in o.requests]
    summary = [{"term": o.term, "status": o.status, "api_total": o.api_total,
                "complete": o.complete, "reason": o.reason} for o in term_outcomes]
    base = {"status": None, "api_total": None, "complete": False, "records": None,
            "kept_by_class": None, "term_outcomes": summary, "requests": requests,
            "calling_again_helps": True}

    failed = [o for o in term_outcomes if o.status in ("unavailable", "rejected")]
    if failed:
        status = "unavailable" if any(o.status == "unavailable" for o in failed) else "rejected"
        return {**base, "status": status,
                "reason": "; ".join(f"{o.term}: {o.reason}" for o in failed)}
    capped = [o for o in term_outcomes if o.records is None]
    if capped:
        return {**base, "status": "found",
                "api_total": sum(o.api_total or 0 for o in capped) or None,
                "incomplete_reason": "; ".join(f"{o.term}: {o.reason}" for o in capped)}
    title_terms = _title_terms(product)

    merged: dict[str, dict] = {}
    for o in term_outcomes:
        for row in o.records:
            merged.setdefault(row["generated_internal_id"], row)
    excluded = _empty_excluded()
    records: list[dict] = []
    reached_must_appear = 0  # records that got as far as the must-appear check
    for row in merged.values():
        desc = row.get("Description") or ""
        aid = row.get("Award ID")
        if not any(phrase_in_digits(t, desc) for t in searched):
            excluded["prefix_only"]["count"] += 1
            excluded["prefix_only"]["award_ids"].append(aid)
            continue
        reached_must_appear += 1
        if not must_appear_ok(product, desc):
            excluded["must_appear_missing"]["count"] += 1
            excluded["must_appear_missing"]["award_ids"].append(aid)
            continue
        named = siblings_named(desc, siblings)
        if named:
            sm = excluded["sibling_model"]
            sm["count"] += 1
            sm["award_ids"].append(aid)
            for s in named:
                if s.label not in sm["siblings"]:
                    sm["siblings"].append(s.label)
            continue
        if group == "grants" and not any(tokens_in(t, grant_title(desc)) for t in title_terms):
            excluded["named_in_abstract_only"]["count"] += 1
            excluded["named_in_abstract_only"]["award_ids"].append(aid)
            continue
        records.append(_record(row, group, product, products, siblings, fetcher, before_call))
    excluded["must_appear_missing"] = _must_appear_block(
        product, excluded["must_appear_missing"], reached_must_appear)
    _outlier_flags(records)

    reasons = [f"{o.term}: {o.reason}" for o in term_outcomes if not o.complete]
    helps = any(not o.complete and o.retry_helps for o in term_outcomes)
    missing = [r for r in records if r["amount"]["status"] in ("unavailable", "rejected")]
    if missing:
        why = sorted({r["amount"]["reason"] for r in missing})
        reasons.append(f"{len(missing)} award total(s) not fetched: " + "; ".join(why))
        helps = True
    no_id = sum(o.rows_without_id for o in term_outcomes)
    out = {**base, "status": "found" if merged or no_id else "nothing_found",
           "api_total": sum(o.api_total or 0 for o in term_outcomes),
           "complete": not reasons, "kept": len(records),
           "kept_by_class": {c: sum(1 for r in records if r["class"] == c) for c in CLASSES},
           "excluded": excluded,
           "rows_without_id": no_id, "records": records, "calling_again_helps": helps}
    if reasons:
        out["incomplete_reason"] = "; ".join(reasons)
    return out


def price_evidence(product: Product, products: list[Product], fetcher: USAspending, *,
                   today: dt.date, groups: tuple[str, ...] = GROUP_ORDER,
                   before_call: BeforeCall | None = None) -> dict:
    start, end = settings.START_DATE, today.isoformat()
    searched, not_sent, covered = plan_terms(product)
    siblings = find_siblings(product, products)
    out: dict = {
        "product": product.name, "company": product.company,
        "registry_row": product.row_number, "product_type": product.product_type,
        "ready": product.ready,
        "names_status": settings.NAMES_CHECKED if product.ready else settings.NAMES_NOT_CHECKED,
        "method_version": settings.METHOD_VERSION, "source": settings.SOURCE_NAME,
        "endpoint": settings.SEARCH_URL,
        "endpoints": {"search": settings.SEARCH_URL, "count": settings.COUNT_URL,
                      "award": settings.AWARD_URL},
        "run_started_at": fetcher.now(), "registry": registry_provenance(product),
        "period": {"start": start, "end": end, "date_type": settings.DATE_TYPE},
        "award_groups": {g: list(settings.GROUPS[g]) for g in groups},
        "terms_searched": searched, "terms_not_sent": not_sent, "terms_covered": covered,
        "siblings": list({s.row: {"row": s.row, "name": s.name, "product_type": s.product_type}
                          for s in siblings}.values()),
        "amount_label": settings.AMOUNT_LABEL, "never": settings.NEVER,
        "count_requests": [],
        "notes": [settings.IDVS_NOTE, settings.AMOUNT_NOTE],
    }
    if not searched:
        reason = settings.ALL_BARE_REASON
        for g in groups:
            out[g] = {"status": "rejected", "api_total": None, "complete": False,
                      "records": None, "kept_by_class": None, "reason": reason,
                      "term_outcomes": [], "requests": []}
        out["complete"] = False
        return out

    per_group: dict[str, list[ListOutcome]] = {g: [] for g in groups}
    for term in searched:
        c = fetcher.count(term, start=start, end=end, before_call=before_call)
        if c.request is not None:
            out["count_requests"].append(c.request.to_dict())
        for g in groups:
            if c.status != "counted":
                per_group[g].append(ListOutcome(g, term, c.status, None, None, False, c.reason))
                continue
            n = c.counts.get(g, 0)
            cap = settings.PAGE_CAP * settings.PAGE_SIZE
            if n == 0:
                per_group[g].append(ListOutcome(g, term, "nothing_found", [], 0, True))
            elif n > cap:
                per_group[g].append(ListOutcome(
                    g, term, "found", None, n, False,
                    f"{n:,} awards match; the page cap is {settings.PAGE_CAP} pages of "
                    f"{settings.PAGE_SIZE} ({cap:,}). Records were not fetched; no partial "
                    "list is given"))
            else:
                per_group[g].append(fetcher.search(term, g, start=start, end=end,
                                                   expected_total=n, before_call=before_call))
    for g in groups:
        out[g] = _group_list(g, per_group[g], product, products, siblings, searched, fetcher,
                             before_call)
    out["complete"] = all(out[g]["complete"] for g in groups)
    if not out["complete"]:
        helps = any(out[g]["calling_again_helps"] for g in groups if not out[g]["complete"])
        out["next_step"] = settings.CALL_AGAIN if helps else settings.MISMATCH_NEXT
    return out
