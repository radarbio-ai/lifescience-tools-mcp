"""POST support in the shared HTTP client, and the named rate setting."""

import json

import httpx
import pytest

from lstools_common import config

from .conftest import FakeClock, make_http
from .test_http_cache import sequence_handler

URL = "https://example.invalid/api"


def test_post_sends_json_body_and_returns_json():
    h = sequence_handler([httpx.Response(200, json={"ok": 1})])
    r = make_http(h).post_json_result(URL, {"filters": {"description": "Cytek Aurora"}})
    assert r.value == {"ok": 1} and r.reason is None and r.status_code == 200
    req = h.calls[0]
    assert req.method == "POST"
    assert json.loads(req.content) == {"filters": {"description": "Cytek Aurora"}}
    assert req.headers["content-type"].startswith("application/json")


def test_post_retries_503_then_succeeds():
    clock = FakeClock()
    h = sequence_handler([httpx.Response(503), httpx.Response(200, json={"ok": 1})])
    r = make_http(h, clock).post_json_result(URL, {"a": 1})
    assert r.value == {"ok": 1} and r.attempts == 2 and len(h.calls) == 2
    assert all(json.loads(c.content) == {"a": 1} for c in h.calls)


def test_post_gives_up_after_retries_with_reason():
    h = sequence_handler([httpx.Response(503)])
    r = make_http(h, max_retries=2).post_json_result(URL, {})
    assert r.value is None and r.reason == "http 503" and r.attempts == 3
    assert r.status_code == 503


def test_post_422_is_not_retried_and_body_is_kept():
    body = {"message": "'award_type_codes' must only contain types from one group."}
    h = sequence_handler([httpx.Response(422, json=body)])
    r = make_http(h).post_json_result(URL, {})
    assert len(h.calls) == 1
    assert r.value is None and r.reason == "http 422" and r.status_code == 422
    assert json.loads(r.error_body) == body


def test_post_transport_error_is_unavailable():
    h = sequence_handler([httpx.ConnectError("boom")])
    r = make_http(h, max_retries=0).post_json_result(URL, {})
    assert r.value is None and r.reason == "connect" and r.status_code is None


def test_post_shares_the_rate_limit_with_get():
    clock = FakeClock()
    h = sequence_handler([httpx.Response(200, json={})])
    http = make_http(h, clock, rate_per_sec=1.0)
    http.get_json_result(URL)
    http.post_json_result(URL, {})
    assert clock.sleeps == [1.0]


def test_get_result_carries_status_code():
    h = sequence_handler([httpx.Response(200, json={"a": 1})])
    assert make_http(h).get_json_result(URL).status_code == 200


def test_named_rate_variable(monkeypatch):
    monkeypatch.setenv("USASPENDING_RATE_LIMIT", "0.5")
    assert config.rate_limit_from_env("USASPENDING_RATE_LIMIT", 1.0) == 0.5
    monkeypatch.delenv("USASPENDING_RATE_LIMIT")
    assert config.rate_limit_from_env("USASPENDING_RATE_LIMIT", 1.0) == 1.0
    assert config.rate_limit_from_env() == 3.0  # the shared default is unchanged


def test_named_rate_variable_invalid(monkeypatch):
    monkeypatch.setenv("USASPENDING_RATE_LIMIT", "fast")
    with pytest.raises(config.ConfigError, match="USASPENDING_RATE_LIMIT"):
        config.rate_limit_from_env("USASPENDING_RATE_LIMIT", 1.0)
