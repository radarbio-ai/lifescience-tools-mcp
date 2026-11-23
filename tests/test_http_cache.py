import httpx
import pytest

from lstools_common.cache import Cache
from lstools_common.http import HttpClient, RateLimiter, build_user_agent

from .conftest import FakeClock, make_http

URL = "https://example.invalid/api"


def sequence_handler(responses):
    calls = []

    def handler(request):
        calls.append(request)
        item = responses[min(len(calls) - 1, len(responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return item

    handler.calls = calls
    return handler


def test_success_returns_json():
    h = sequence_handler([httpx.Response(200, json={"ok": 1})])
    assert make_http(h).get_json(URL) == {"ok": 1}


def test_retries_429_then_succeeds_honouring_retry_after():
    clock = FakeClock()
    h = sequence_handler([
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(200, json={"ok": 1}),
    ])
    assert make_http(h, clock).get_json(URL) == {"ok": 1}
    assert len(h.calls) == 2
    assert 7 in clock.sleeps


def test_repeated_503_gives_none_after_max_retries():
    clock = FakeClock()
    h = sequence_handler([httpx.Response(503)])
    assert make_http(h, clock, max_retries=3).get_json(URL) is None
    assert len(h.calls) == 4
    assert [s for s in clock.sleeps if s >= 1] == [1.0, 2.0, 4.0]  # exponential backoff


def test_timeout_retries_then_none():
    h = sequence_handler([httpx.ReadTimeout("slow")])
    assert make_http(h, max_retries=2).get_json(URL) is None
    assert len(h.calls) == 3


def test_timeout_then_success():
    h = sequence_handler([httpx.ConnectError("down"), httpx.Response(200, json=[1])])
    assert make_http(h).get_json(URL) == [1]


def test_404_is_not_retried():
    h = sequence_handler([httpx.Response(404)])
    assert make_http(h).get_json(URL) is None
    assert len(h.calls) == 1


def test_malformed_json_gives_none():
    h = sequence_handler([httpx.Response(200, content=b"<html>oops</html>")])
    assert make_http(h).get_json(URL) is None


def test_rate_limiter_spaces_calls_at_3_per_second():
    clock = FakeClock()
    limiter = RateLimiter(3.0, clock=clock, sleep=clock.sleep)
    for _ in range(4):
        limiter.wait()
    assert clock.sleeps == pytest.approx([1 / 3] * 3)


def test_default_rate_is_3_per_second():
    client = HttpClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    assert client.limiter.interval == pytest.approx(1 / 3)


def test_rate_limit_from_env(monkeypatch):
    monkeypatch.setenv("LSTOOLS_RATE_LIMIT", "1")
    client = HttpClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    assert client.limiter.interval == pytest.approx(1.0)


def test_user_agent_without_and_with_contact(monkeypatch):
    assert "mailto" not in build_user_agent(None)
    seen = {}

    def handler(request):
        seen["ua"] = request.headers["User-Agent"]
        return httpx.Response(200, json={})

    monkeypatch.setenv("LSTOOLS_CONTACT_EMAIL", "someone@example.org")
    make_http(handler).get_json(URL)
    assert seen["ua"].endswith("(mailto:someone@example.org)")


def test_cache_roundtrip_and_expiry():
    now = [100.0]
    cache = Cache(None, clock=lambda: now[0])
    cache.set("k", 0, ttl_seconds=10)
    assert cache.get("k") == 0
    now[0] = 111.0
    assert cache.get("k") is None
    assert cache.get("missing") is None


def test_cache_refuses_none():
    with pytest.raises(ValueError):
        Cache(None).set("k", None, ttl_seconds=10)


def test_cache_persists_to_file(tmp_path):
    path = tmp_path / "sub" / "cache.sqlite"
    c1 = Cache(str(path))
    c1.set("k", {"a": 1}, ttl_seconds=1000)
    c1.close()
    assert Cache(str(path)).get("k") == {"a": 1}


def test_cache_from_env(monkeypatch, tmp_path):
    path = tmp_path / "c.sqlite"
    monkeypatch.setenv("LSTOOLS_CACHE_DB", str(path))
    Cache.from_env().set("k", 1, ttl_seconds=10)
    assert path.exists()
