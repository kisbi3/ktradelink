"""Only the canonical regular daily route may use the opt-in transport."""

import http.client
from dataclasses import replace
from datetime import date
from unittest.mock import MagicMock, call

import pytest

from ktradelink._candle_plan import plan_daily_candle_request
from ktradelink._credential_runtime import (
    CredentialIdentity,
    CredentialPair,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
)
from ktradelink._daily_history import DailyContinuation, continuation_hint, plan_regular_daily
from ktradelink._https_transport import (
    DeliveryState,
    HttpsTransport,
    TransportError,
    TransportFailure,
    build_quote_request,
)
from ktradelink.models.candle import _session_anchor


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    factory = MagicMock(side_effect=AssertionError("No network allowed"))
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: 2)
    return factory


def fixtures():
    provider = InMemoryCredentialProvider()
    identity = CredentialIdentity("kiwoom", "paper", "test")
    pair = provider.put(identity, CredentialPair("SYNTHETIC_KEY", "SYNTHETIC_SECRET"))
    cache = InMemoryTokenCache()
    cache.put(provider, pair, access_token="SYNTHETIC_TOKEN", expires_at_ms=200, now_ms=1)
    plan = plan_regular_daily(
        "kiwoom", "005930", environment="paper", venue="KRX", limit=1,
        since_ms=_session_anchor("2026-11-02"), until_ms=_session_anchor("2026-11-04"),
    )
    return plan, identity, provider, cache


@pytest.mark.parametrize("change", [
    {"last_day": date(2026, 11, 2)}, {"first_day": date(2026, 11, 3)},
    {"limit": True}, {"since_ms": 0}, {"until_ms": 10**80},
    {"json_body": "{}"}, {"path": "/api/dostk/stkinfo"}, {"symbol": "005930_NX"},
    {"venue": "NXT"}, {"query": (("x", "1"),)}, {"origin": "https://api.kiwoom.com"},
    {"environment": "live"}, {"broker": "db"}, {"public_headers": (("api-id", "ka10081"),)},
])
def test_wire_recomputes_the_entire_plan(change, offline):
    plan, identity, provider, cache = fixtures()
    with pytest.raises(TransportError) as caught:
        build_quote_request(replace(plan, **change), identity, provider, cache, now_ms=2)
    assert caught.value.kind is TransportFailure.INVALID_REQUEST
    offline.assert_not_called()


def test_offline_ka10081_stays_offline(offline):
    _, identity, provider, cache = fixtures()
    legacy = plan_daily_candle_request(
        "kiwoom", "005930", environment="paper", adjustment="adjusted", until="2026-11-03"
    )
    with pytest.raises(TransportError) as caught:
        build_quote_request(legacy, identity, provider, cache, now_ms=2)
    assert caught.value.kind is TransportFailure.INVALID_REQUEST
    offline.assert_not_called()


@pytest.mark.parametrize("mutation", ["wire", "source", "credential"])
def test_wire_rechecked_before_connect(mutation, offline):
    plan, identity, provider, cache = fixtures()
    request = build_quote_request(plan, identity, provider, cache, now_ms=2)
    if mutation == "wire":
        object.__setattr__(request, "body", b"{}")
    elif mutation == "source":
        object.__setattr__(plan, "limit", False)
    else:
        provider.clear(identity)
    with pytest.raises(TransportError) as caught:
        HttpsTransport(network_enabled=True).send(request)
    assert caught.value.delivery is DeliveryState.NOT_SENT
    assert caught.value.kind is (TransportFailure.STALE_CREDENTIAL if mutation == "credential"
                                 else TransportFailure.INVALID_REQUEST)
    offline.assert_not_called()


@pytest.mark.parametrize("header", ["ka11081", None, "ka10081", "ka11081, ka11081", "SYNTHETIC"])
def test_wire_retains_only_header_classifications(header, offline):
    conn = MagicMock()
    response = conn.getresponse.return_value
    response.status, response.length = 200, None
    response.getheader.side_effect = {
        "api-id": header, "cont-yn": "Y", "next-key": "SYNTHETIC_CURSOR",
    }.get
    response.read.return_value = b"{}"
    offline.side_effect = [conn]
    request = build_quote_request(*fixtures(), now_ms=2)
    result = HttpsTransport(network_enabled=True).send(request)
    assert result.regular_daily_api_matched is (header == "ka11081")
    assert response.getheader.call_args_list == [call("api-id"), call("cont-yn"), call("next-key")]
    assert result.daily_continuation is DailyContinuation.MORE
    assert not hasattr(result, "next_key")
    assert "SYNTHETIC" not in repr(result)
    assert "SYNTHETIC" not in repr(request)
    assert not hasattr(result, "headers")
    assert result.request is request
    assert offline.call_count == 1


@pytest.mark.parametrize(("flag", "key"), [
    ("N", ""), ("", None), (None, ""), (None, None), ("N", None),
])
def test_no_continuation_hint(flag, key):
    assert continuation_hint(flag, key) is DailyContinuation.NONE


@pytest.mark.parametrize("key", ["x", "abc+/==", "k" * 50])
def test_continuation_hint_requires_a_bounded_key(key):
    assert continuation_hint("Y", key) is DailyContinuation.MORE


@pytest.mark.parametrize(("flag", "key"), [
    ("Y", None), ("Y", ""), ("Y", "k" * 51), ("Y", 1), ("Y", "a b"), ("Y", "a,b"),
    ("Y", "a\nb"), ("Y", "a\tb"), ("Y", "가"), ("Y, Y", "A"), ("y", "A"),
    (True, "A"), ("N", "A"), (None, "A"), ("X", None), ("Y", "a\x7f"),
])
def test_invalid_continuation_hint(flag, key):
    assert continuation_hint(flag, key) is DailyContinuation.INVALID
