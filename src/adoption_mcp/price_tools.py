"""get_price_evidence as a plain function (no mcp import), returning a JSON-ready dict.

Only Registry rows with Product Type = Instrument are searched, Ready or not; the result
says "names checked" (Ready = Y) or "names not yet checked". Everything else is refused
with InputError before any USAspending request.

With the publisher name and contact set, the result shows no Registry details (see
tools.py): no registry block or row numbers (registry_row, siblings, sibling labels, class
reasons), "names checked by <name>" in place of Checked by, rows_without_id renamed
records_without_id, and Registry warnings logged instead of returned.
"""

from __future__ import annotations

from instrument_adoption.lookup import lookup_product
from instrument_adoption.registry import COL_PRODUCT_TYPE, Product, RegistryLoad
from price_evidence import settings as price_settings
from price_evidence.class_accuracy import class_accuracy
from price_evidence.evidence import price_evidence

from . import publisher as pub
from . import tools
from .budget import Budget
from .deps import Deps
from .publisher import Publisher
from .tools import InputError, NotCovered


def resolve_instrument(load: RegistryLoad, name: str,
                       publisher: Publisher | None = None) -> Product:
    """The single Registry row with this exact name or variant whose Product Type is
    Instrument, or InputError saying why not. With a contactable publisher, a name not in
    the Registry or a row that is not Instrument raises NotCovered (no row, no "Registry");
    a Ready = N Instrument row is searched and labelled, as always."""
    contactable = publisher is not None and publisher.contactable
    if not name or not name.strip():
        raise InputError("product name is empty")
    where = load.info.label if load.info else "Registry"
    if not load.has_product_type:
        if contactable:  # a setup fault: no contact sentence
            raise InputError(f"{publisher.product_list} cannot show which products are "
                             "instruments, so no price evidence is given.")
        raise InputError(f"{name!r}: this Registry ({where}) has no \"{COL_PRODUCT_TYPE}\" "
                         "column, so no row can be confirmed as an instrument. Add the column "
                         f"with the exact header \"{COL_PRODUCT_TYPE}\".")
    r = lookup_product(name, load.products)
    if r.status == "not_in_registry":
        if contactable:
            raise NotCovered(publisher, publisher.not_covered(
                name, pub.NOT_IN_REGISTRY, pub.NO_PRICE_EVIDENCE))
        raise InputError(f"{name!r}: not in Registry ({where}). Names must match a product "
                         "name or variant exactly.")
    if r.status == "several_rows":
        if contactable:
            raise InputError(publisher.several_matches(
                name, [m["name"] for m in r.matches], pub.NO_PRICE_EVIDENCE))
        rows = ", ".join(f"row {m['row']} ({m['name']}, matched on {m['matched_on']})"
                         for m in r.matches)
        raise InputError(f"{name!r}: in Registry more than once ({rows}); not choosing one.")
    row = r.matches[0]["row"]
    product = next(p for p in load.products if p.row_number == row)
    if product.product_type.casefold() != price_settings.INSTRUMENT.casefold():
        if contactable:
            raise NotCovered(publisher, publisher.not_covered(
                name, pub.NOT_INCLUDED, pub.NO_PRICE_EVIDENCE, product.product_type))
        shown = f"is {product.product_type!r}" if product.product_type else "is empty"
        raise InputError(f"{name!r}: Registry row {row} ({product.name}): Product Type "
                         f"{shown}; price evidence is only for rows with Product Type = "
                         f"{price_settings.INSTRUMENT}.")
    return product


def get_price_evidence(deps: Deps, product: str, budget: Budget) -> dict:
    if deps.usaspending is None:
        raise InputError("USAspending is not configured for this server")
    load = tools._load(deps)
    p = resolve_instrument(load, product, deps.publisher)
    out = price_evidence(p, load.products, deps.usaspending, today=deps.today(),
                         before_call=budget.before_call)
    out["class_accuracy"] = class_accuracy(
        p.name, deps.price_handcheck_dir, current_method=price_settings.METHOD_VERSION,
        current_records={g: out[g].get("records") for g in ("contracts", "grants") if g in out},
        checked_by=deps.publisher_name)
    out["reporting_rules"] = tools.reporting_rules(deps.publisher)
    out["time_limit_seconds"] = budget.seconds
    if budget.calls_skipped:
        out["notes"].insert(0, f"{budget.calls_skipped} USAspending call(s) not attempted: "
                               f"{budget.reason}. Those lists or award totals are unavailable, "
                               "not 0.")
    if deps.publisher.contactable:
        tools._log_registry_warnings(load.warnings)
        return _public_price(out, p, load, deps.publisher)
    out["notes"].extend(f"Registry: {w}" for w in load.warnings)
    return out


_NO_ID_ROWS = ("row(s) without generated_internal_id", "record(s) without generated_internal_id")
_OTHER_PRODUCT = ("another Registry product named: ", "another listed product named: ")


def _public_price(out: dict, p: Product, load: RegistryLoad, publisher: Publisher) -> dict:
    """The price result without Registry details (publisher contactable)."""
    out = {k: v for k, v in out.items() if k not in ("registry_row", "registry")}
    if p.ready:
        out["names_status"] = publisher.names_checked(p.checked_by) or out["names_status"]
    out["siblings"] = [{k: v for k, v in s.items() if k != "row"} for s in out["siblings"]]
    # "<name> (row N)", as written by Sibling.label and the bundled class reason
    labels = {f"{q.name} (row {q.row_number})": q.name for q in load.products}

    def unlabel(text: str) -> str:
        for label, name in labels.items():
            text = text.replace(label, name)
        return text.replace(*_OTHER_PRODUCT).replace(*_NO_ID_ROWS)

    for g in ("contracts", "grants"):
        group = out.get(g)
        if not isinstance(group, dict):
            continue
        sibling_model = (group.get("excluded") or {}).get("sibling_model")
        if sibling_model:
            sibling_model["siblings"] = [unlabel(x) for x in sibling_model["siblings"]]
        for rec in group.get("records") or []:
            rec["class_reasons"] = [unlabel(x) for x in rec["class_reasons"]]
        for key in ("reason", "incomplete_reason"):
            if isinstance(group.get(key), str):
                group[key] = unlabel(group[key])
        for t in group.get("term_outcomes") or []:
            if isinstance(t.get("reason"), str):
                t["reason"] = unlabel(t["reason"])
        if "rows_without_id" in group:
            out[g] = tools._replace_key(group, "rows_without_id", "records_without_id",
                                        group["rows_without_id"])
    return out
