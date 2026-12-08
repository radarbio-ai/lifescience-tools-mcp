"""MCP server (stdio) for the instrument-adoption, price-evidence and company reported results
tools. The only module that imports mcp.

Run:  uv run --env-file /path/to/.env adoption-mcp
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

import anyio
import anyio.from_thread
import anyio.to_thread
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from instrument_adoption.registry import RegistryError
from lstools_common.config import ConfigError

from . import company_tools, price_tools, tools
from .budget import Budget
from .deps import Deps, from_env
from .publisher import Publisher

log = logging.getLogger(__name__)

DEFAULT_TIME_LIMIT = 45
MAX_TIME_LIMIT = 600

# Lookup reads only the local Registry; the others ask Europe PMC.
LOCAL = ToolAnnotations(read_only_hint=True, open_world_hint=False)
REMOTE = ToolAnnotations(read_only_hint=True, open_world_hint=True)

Product = Annotated[str, Field(min_length=1, max_length=200,
                               description="Registry product name or name variant (exact)")]
Year = Annotated[int | None, Field(ge=1900, le=2100, description="Publication year")]
TimeLimit = Annotated[int, Field(ge=5, le=MAX_TIME_LIMIT,
                                 description="Seconds after which no new Europe PMC request "
                                             "starts")]
Detail = Annotated[bool, Field(description="Include the exact query for every count")]
PriceTimeLimit = Annotated[int, Field(ge=5, le=MAX_TIME_LIMIT,
                                      description="Seconds after which no new USAspending "
                                                  "request starts")]
SecTimeLimit = Annotated[int, Field(ge=5, le=MAX_TIME_LIMIT,
                                    description=company_tools.TIME_FIELD)]

SERVER_TITLE = ("Instrument adoption (Europe PMC Methods counts), price evidence (USAspending) "
                "and company reported results (SEC)")


def _rejected(exc: Exception) -> ToolError:
    return ToolError(str(exc))


def _internal(exc: Exception) -> ToolError:
    """An unexpected failure, never a bare "Error executing tool" and never a file path
    (an OSError's text holds the full path, so only its strerror is kept)."""
    log.exception("tool failed")
    if isinstance(exc, OSError):
        detail = exc.strerror or "operating system error"
    else:
        detail = tools._scrub_paths(str(exc))
    return ToolError(f"internal error ({type(exc).__name__}): {detail}")


PRICE_DESCRIPTION_TAIL = (
    "link, signed date, recipient, agency, the description quoted exactly, an automatic "
    "class (instrument only / bundled / service / accessory / consumable / unclear), laser "
    "configuration when stated, flags, and the award total (total obligation) for "
    "non-service records. Award totals are not prices; nothing is summed, averaged or "
    "ranked. Sibling models are excluded and counted. Lists not fetched within the time "
    "limit are unavailable, never 0.")


@dataclass(frozen=True)
class Texts:
    """What a model reads in tools/list and the instructions (the tool names never change)."""

    server: str
    lookup_title: str
    lookup: str
    count: str
    compare: str
    price: str
    product_field: str
    products_field: str
    sample_id_field: str
    company_title: str
    company: str
    company_field: str


# Publisher not contactable: the wording as it has always been.
REGISTRY_TEXTS = Texts(
    server=("Counts of papers naming a Registry instrument in their Methods section, per "
            "year, from Europe PMC, with coverage and hand-check accuracy; and USAspending.gov "
            "award records naming a Registry instrument, with award totals (total "
            "obligation), never prices."),
    lookup_title="Look up a Registry product",
    lookup=("Finds a product in the instrument Registry by exact name or name variant (case "
            "and TM/R symbols ignored). Returns 'not in Registry', 'in Registry, not yet "
            "checked', 'in Registry, not included' (Product Type is not Instrument), the "
            "product, or every matching row when more than one matches."),
    count=("Counts, per year, papers whose Methods section names a Ready Registry product "
           "(STRICT and BROAD, side by side) and a technology baseline, with coverage (papers "
           "whose full text Europe PMC holds), the queries, method version, fetch times, "
           "Registry label and hand-check accuracy. Counts not fetched within the time limit "
           "are returned as unavailable."),
    compare=(f"Shows 2 to {tools.MAX_COMPARE} Ready Registry products side by side, in the "
             "order given, each with its own per-year counts, method, coverage, labels and "
             "hand-check accuracy. No totals or ranking. \"products\" is a JSON list of "
             "names, e.g. [\"Aurora\", \"Aurora CS\"]."),
    price=("Lists USAspending.gov contract and grant awards (FY2019 to now, by date signed) "
           "whose description names a Registry row with Product Type = Instrument: "
           + PRICE_DESCRIPTION_TAIL),
    product_field="Registry product name or name variant (exact)",
    products_field=(f"JSON list of 2 to {tools.MAX_COMPARE} Registry product names, "
                    "e.g. [\"Aurora\", \"Aurora CS\"]"),
    sample_id_field="Saved sample ID (file name without .json)",
    company_title=company_tools.TITLE,
    company=company_tools.description(Publisher()),
    company_field=company_tools.company_field(Publisher()),
)


def publisher_texts(publisher: Publisher) -> Texts:
    """Publisher contactable: no "Registry", "Ready" or "row"; example names are in
    data/registry_sample.csv."""
    plist, clist = publisher.product_list, publisher.checked_list
    return Texts(
        server=(f"Counts of papers naming an instrument from {clist} in their Methods "
                "section, per year, from Europe PMC, with coverage and hand-check accuracy; "
                f"and USAspending.gov award records naming an instrument in {plist}, with "
                "award totals (total obligation), never prices."),
        lookup_title=f"Look up a product in {plist}",
        lookup=(f"Finds a product in {plist} by exact name or name variant (case and TM/R "
                "symbols ignored; no partial or reordered names). Status: 'ready' (names "
                "checked; the product is returned), 'not_in_list', 'not_yet_checked' "
                "(listed, names not yet checked), 'not_included' (listed, but not an "
                "instrument) or 'several_matches' (every matching product is listed; none is "
                "chosen)."),
        count=(f"Counts, per year, papers whose Methods section names a product from {clist} "
               "(STRICT and BROAD, side by side) and a technology baseline, with coverage "
               "(papers whose full text Europe PMC holds), the queries, method version, fetch "
               "times and hand-check accuracy. Counts not fetched within the time limit are "
               "returned as unavailable."),
        compare=(f"Shows 2 to {tools.MAX_COMPARE} products from {clist} side by side, in the "
                 "order given, each with its own per-year counts, method, coverage, labels "
                 "and hand-check accuracy. No totals or ranking. \"products\" is a JSON list "
                 "of names, e.g. [\"Aurora\", \"CytoFLEX\"]."),
        price=("Lists USAspending.gov contract and grant awards (FY2019 to now, by date "
               f"signed) whose description names an instrument in {plist}: "
               + PRICE_DESCRIPTION_TAIL),
        product_field=("Instrument model name or name variant, e.g. \"Aurora\" or "
                       f"\"ID7000\". Must match an entry in {plist} exactly (case ignored)."),
        products_field=(f"JSON list of 2 to {tools.MAX_COMPARE} product names from {clist}, "
                        "e.g. [\"Aurora\", \"CytoFLEX\"]"),
        sample_id_field="Saved sample ID, as listed in a lookup or count result.",
        company_title=company_tools.TITLE,
        company=company_tools.description(publisher),
        company_field=company_tools.company_field(publisher),
    )


def _annotated(fn: Callable, **types) -> Callable:
    """fn with these parameter types; their field descriptions differ by publisher, so they
    are set here rather than in the signature (which holds string annotations)."""
    fn.__annotations__.update(types)
    return fn


def build_server(deps: Deps) -> MCPServer:
    public = deps.publisher.contactable
    texts = publisher_texts(deps.publisher) if public else REGISTRY_TEXTS
    contact_rule = (tools.CONTACT_RULE + " ") if public else ""
    server = MCPServer(
        "instrument-adoption",
        title=SERVER_TITLE,
        # the company text goes straight after the server sentence, so the existing text is
        # unchanged around it and still ends with the price/adoption rules
        instructions=(texts.server + " " + company_tools.company_text(deps.publisher) + " "
                      + contact_rule + tools.reporting_rules(deps.publisher)),
    )
    product_t = Annotated[str, Field(min_length=1, max_length=200,
                                     description=texts.product_field)]
    products_t = Annotated[list[product_t], Field(min_length=2, max_length=tools.MAX_COMPARE,
                                                  description=texts.products_field)]
    sample_id_t = Annotated[str, Field(min_length=1, max_length=200,
                                       description=texts.sample_id_field)]
    company_t = Annotated[str, Field(min_length=1, max_length=200,
                                     description=texts.company_field)]

    async def run(ctx: Context, seconds: int, work: Callable[[Budget], dict],
                  label: str = "Europe PMC request") -> dict:
        def on_call(n: int) -> None:
            anyio.from_thread.run(ctx.report_progress, n, None, f"{label} {n}")

        budget = Budget(seconds, clock=deps.monotonic, on_call=on_call,
                        check_cancelled=anyio.from_thread.check_cancelled)
        try:
            return await anyio.to_thread.run_sync(work, budget)
        except (tools.InputError, ConfigError, RegistryError) as exc:
            raise _rejected(exc) from exc
        except Exception as exc:  # never a bare "Error executing tool"
            raise _internal(exc) from exc

    def lookup_registry_product(name: Product) -> dict[str, Any]:
        try:
            return tools.lookup_registry_product(deps, name)
        except (tools.InputError, ConfigError, RegistryError) as exc:
            raise _rejected(exc) from exc
        except Exception as exc:
            raise _internal(exc) from exc

    server.tool(name="lookup_registry_product", title=texts.lookup_title,
                description=texts.lookup, annotations=LOCAL)(
        _annotated(lookup_registry_product, name=product_t))

    async def count_platform_adoption(
        ctx: Context, product: Product, start_year: Year = None, end_year: Year = None,
        time_limit_seconds: TimeLimit = DEFAULT_TIME_LIMIT, detail: Detail = False,
    ) -> dict[str, Any]:
        return await run(ctx, time_limit_seconds, lambda b: tools.count_platform_adoption(
            deps, product, start_year, end_year, b, detail))

    server.tool(name="count_platform_adoption", title="Count platform adoption per year",
                description=texts.count, annotations=REMOTE)(
        _annotated(count_platform_adoption, product=product_t))

    async def get_adoption_evidence(
        ctx: Context,
        sample_id: str,
        offset: Annotated[int, Field(ge=0, description="First paper (0-based)")] = 0,
        limit: Annotated[int, Field(ge=1, le=25, description="Papers to return")] = 10,
        time_limit_seconds: TimeLimit = DEFAULT_TIME_LIMIT,
    ) -> dict[str, Any]:
        return await run(ctx, time_limit_seconds, lambda b: tools.get_adoption_evidence(
            deps, sample_id, offset, limit, b))

    server.tool(
        name="get_adoption_evidence", title="Show a saved hand-check sample",
        description=("Shows the papers of a saved sample by its ID: links, and the sentence "
                     "naming the product from Europe PMC's full text or 'quote unavailable' "
                     "with the reason. Pages through the sample with offset and limit."),
        annotations=REMOTE,
    )(_annotated(get_adoption_evidence, sample_id=sample_id_t))

    async def compare_platforms(
        ctx: Context, products: list[str], start_year: Year = None, end_year: Year = None,
        time_limit_seconds: TimeLimit = DEFAULT_TIME_LIMIT, detail: Detail = False,
    ) -> dict[str, Any]:
        return await run(ctx, time_limit_seconds, lambda b: tools.compare_platforms(
            deps, products, start_year, end_year, b, detail))

    server.tool(name="compare_platforms", title="Compare platforms side by side",
                description=texts.compare, annotations=REMOTE)(
        _annotated(compare_platforms, products=products_t))

    async def get_price_evidence(
        ctx: Context, product: Product,
        time_limit_seconds: PriceTimeLimit = DEFAULT_TIME_LIMIT,
    ) -> dict[str, Any]:
        return await run(ctx, time_limit_seconds, lambda b: price_tools.get_price_evidence(
            deps, product, b), label="USAspending request")

    server.tool(name="get_price_evidence",
                title="Show USAspending award records for an instrument",
                description=texts.price, annotations=REMOTE)(
        _annotated(get_price_evidence, product=product_t))

    async def get_company_reported_results(
        ctx: Context, company: str,
        time_limit_seconds: SecTimeLimit = DEFAULT_TIME_LIMIT,
    ) -> dict[str, Any]:
        return await run(ctx, time_limit_seconds,
                         lambda b: company_tools.get_company_reported_results(deps, company, b),
                         label="SEC request")

    server.tool(name=company_tools.TOOL, title=texts.company_title,
                description=texts.company, annotations=REMOTE)(
        _annotated(get_company_reported_results, company=company_t))

    return server


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        deps = from_env()
    except (ConfigError, RegistryError) as exc:
        print(f"adoption-mcp: cannot start: {exc}", file=sys.stderr)
        sys.exit(2)
    build_server(deps).run()  # stdio


if __name__ == "__main__":
    main()
