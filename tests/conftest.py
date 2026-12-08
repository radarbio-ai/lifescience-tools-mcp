"""Test setup: the network is blocked for every test except ones marked `live`."""

from __future__ import annotations

import socket
from pathlib import Path

import httpx
import pytest

from instrument_adoption.registry import Product
from lstools_common.cache import Cache
from lstools_common.http import HttpClient

SAMPLE_CSV = Path(__file__).resolve().parent.parent / "data" / "registry_sample.csv"

ENV_VARS = (
    "INSTRUMENT_REGISTRY_CSV", "LSTOOLS_CACHE_DB", "LSTOOLS_CONTACT_EMAIL",
    "LSTOOLS_RATE_LIMIT", "INSTRUMENT_BASELINE_TERM", "INSTRUMENT_PARTIAL_CUTOFF",
    "INSTRUMENT_SAMPLES_DIR", "INSTRUMENT_VERDICTS_DIR", "USASPENDING_RATE_LIMIT",
    "PRICE_HANDCHECK_DIR", "LSTOOLS_PUBLISHER_NAME", "LSTOOLS_PUBLISHER_CONTACT",
    "COMPANY_LIST_CSV", "SEC_USER_AGENT", "SEC_RATE_LIMIT",
)


@pytest.fixture(autouse=True)
def _isolate(request, monkeypatch):
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    if request.node.get_closest_marker("live"):
        return

    def _blocked(*args, **kwargs):
        raise RuntimeError("Network access is blocked in offline tests.")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


class FakeClock:
    """Monotonic clock whose sleep() just advances time."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeEuropePMC:
    """httpx handler that answers Europe PMC searches from a function of the query."""

    def __init__(self, count_for):
        self.count_for = count_for  # query -> int | httpx.Response
        self.queries: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = request.url.params["query"]
        self.queries.append(query)
        result = self.count_for(query)
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json={"hitCount": result, "resultList": {"result": []}})


def make_http(handler, clock: FakeClock | None = None, **kwargs) -> HttpClient:
    clock = clock or FakeClock()
    return HttpClient(
        rate_per_sec=kwargs.pop("rate_per_sec", 3.0),
        transport=httpx.MockTransport(handler),
        clock=clock,
        sleep=clock.sleep,
        **kwargs,
    )


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def memory_cache() -> Cache:
    cache = Cache(None)
    yield cache
    cache.close()


@pytest.fixture
def aurora() -> Product:
    return Product(
        name="Aurora",
        company="Cytek Biosciences",
        variants=("Cytek Aurora",),
        ambiguous=True,
        must_appear_with=("Cytek",),
        launch_year=2017,
        row_number=3,
    )


# ---- USAspending (price evidence) -------------------------------------------------------

COUNT_GROUPS = ("contracts", "direct_payments", "grants", "idvs", "loans", "other")
CONTRACT_CODES = ["A", "B", "C", "D"]
GRANT_CODES = ["02", "03", "04", "05", "F001", "F002"]  # USAspending's grants group


def search_row(award_id, description, *, amount=100000.0, signed="2023-08-29",
               recipient="CYTEK BIOSCIENCES, INC.",
               agency="Department of Health and Human Services",
               sub="National Institutes of Health", grant=False):
    """One spending_by_award result row, with the field names the API returns."""
    gid = f"ASST_NON_{award_id}_7529" if grant else f"CONT_AWD_{award_id}_7529_-NONE-_-NONE-"
    return {"internal_id": len(award_id), "Award ID": award_id, "Description": description,
            "Award Amount": amount, "Start Date": signed, "End Date": "2027-01-01",
            "Base Obligation Date": signed, "Recipient Name": recipient,
            "Awarding Agency": agency, "Awarding Sub Agency": sub, "generated_internal_id": gid}


def detail_body(gid, total, *, signed="2023-08-29", options=None):
    """One /api/v2/awards/<id>/ body."""
    return {"id": 1, "generated_unique_award_id": gid, "total_obligation": total,
            "base_and_all_options": total if options is None else options,
            "base_exercised_options": total, "date_signed": signed, "description": "x"}


class FakeUSAspending:
    """httpx handler for spending_by_award_count, spending_by_award (paged) and awards/<id>.

    awards:  description term -> {"contracts": [rows], "grants": [rows]}
    details: generated id -> detail body (dict) or an httpx.Response
    override(request, body) may return a Response (or raise) to replace the answer.
    """

    def __init__(self, awards=None, details=None, override=None):
        self.awards = awards or {}
        self.details = details or {}
        self.override = override
        self.requests: list[tuple[str, str, dict | None]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content) if request.content else None
        path = request.url.path
        self.requests.append((request.method, path, body))
        if self.override is not None:
            r = self.override(request, body)
            if r is not None:
                return r
        if path.endswith("/search/spending_by_award_count/"):
            groups = self.awards.get(body["filters"]["description"], {})
            results = {g: len(groups.get(g, [])) for g in COUNT_GROUPS}
            return httpx.Response(200, json={"results": results, "spending_level": "awards",
                                             "messages": []})
        if path.endswith("/search/spending_by_award/"):
            # Any codes from one group are accepted (rows are not split by code); a list
            # mixing groups, or holding an unknown code, gets USAspending's 422.
            codes = set(body["filters"]["award_type_codes"])
            if codes and codes <= set(CONTRACT_CODES):
                group = "contracts"
            elif codes and codes <= set(GRANT_CODES):
                group = "grants"
            else:
                return httpx.Response(422, json={
                    "message": "'award_type_codes' must only contain types from one group.",
                    "award_type_groups": {}})
            rows = self.awards.get(body["filters"]["description"], {}).get(group, [])
            page, limit = body["page"], body["limit"]
            chunk = rows[(page - 1) * limit: page * limit]
            return httpx.Response(200, json={
                "results": chunk, "messages": [],
                "page_metadata": {"page": page, "hasNext": page * limit < len(rows)}})
        if "/api/v2/awards/" in path:
            gid = path.rstrip("/").split("/")[-1]
            d = self.details.get(gid)
            if isinstance(d, httpx.Response):
                return d
            if d is None:
                return httpx.Response(404, json={"detail": "No award found"})
            return httpx.Response(200, json=d)
        return httpx.Response(404, json={"detail": "unknown path"})


def price_products() -> list[Product]:
    """Registry rows (shapes copied from the real Nov 26 export; row 4's variant "Cytek Aurora
    Cell Sorter" from the Nov 27 export) for price tests."""
    def p(row, name, *variants, ptype="Instrument", ambiguous=False, must=(), ready=False):
        return Product(name=name, company="Co", variants=variants, row_number=row,
                       product_type=ptype, ambiguous=ambiguous, must_appear_with=must,
                       ready=ready, checked_by="SMP" if ready else "", as_of_date="2026-10-15")
    cytek = {"ambiguous": True, "must": ("Cytek",)}
    return [
        p(3, "Aurora", "Cytek Aurora", ready=True, **cytek),
        p(4, "Aurora CS", "Cytek Aurora CS", "Cytek Aurora Cell Sorter", ready=True, **cytek),
        p(5, "Borealis", "Cytek Borealis", "Borealis Cytometer", ready=True, **cytek),
        p(6, "Northern Lights", "Cytek Northern Lights", **cytek),
        p(7, "Solo", ambiguous=True, must=("Solo Inc",)),
        p(16, "ID7000 Spectral Cell Analyzer", "Sony ID7000", "ID7000"),
        p(40, "BD FACSymphony A5", "FACSymphony A5", "Symphony A5"),
        p(41, "BD FACSymphony A5 SE", "FACSymphony A5 SE", "Symphony A5 SE", "FACSymphony A5-SE"),
        p(55, "CytoFlex Flow Cytometer", "CytoFLEX", "Beckman CytoFLEX"),
        p(56, "CytoFlex S Flow Cytometer", "CytoFLEX S", "Beckman CytoFLEX S"),
        p(57, "CytoFlex LX Flow Cytometer", "CytoFLEX LX"),
        p(58, "CytoFlex nano Flow Cytometer", "CytoFLEX nano"),
        p(59, "CytoFlex mosaic Spectral Detection Module", "CytoFLEX mosaic", "CytExpert Spectral",
          ptype="Module"),
        p(60, "CytoFlex SRT Benchtop Cell Sorter", "CytoFLEX SRT"),
        p(67, "Attune NxT Flow Cytometer", "Attune NxT", "Attune AFC2"),
        p(70, "Cytek Reagents", ptype="Consumable"),
        p(84, "Aurora Evo", "Cytek Aurora Evo", must=("Cytek",)),
        p(85, "Northern Lights-CLC", "Cytek Northern Lights-CLC", "NL-CLC", must=("Cytek",)),
        p(99, "Zorblax 9000"),
    ]
