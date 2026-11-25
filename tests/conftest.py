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
    "INSTRUMENT_SAMPLES_DIR", "INSTRUMENT_VERDICTS_DIR",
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
