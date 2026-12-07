"""get_price_evidence as a plain function (no mcp import), returning a JSON-ready dict.

Only Registry rows with Product Type = Instrument are searched, Ready or not; the result
says "names checked" (Ready = Y) or "names not yet checked". Everything else is refused
with InputError before any USAspending request.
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
    out["notes"].extend(f"Registry: {w}" for w in load.warnings)
    return out
