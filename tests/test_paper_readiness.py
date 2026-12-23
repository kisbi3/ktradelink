"""The private readiness table cannot promote documented examples to routes."""

import json
from dataclasses import FrozenInstanceError

import pytest

import ktradelink as kt
from ktradelink import _paper, _request_plan
from ktradelink._account import plan_account
from ktradelink._candle_plan import plan_daily_candle_request
from ktradelink._credential_runtime import CredentialError, CredentialIdentity
from ktradelink._daily_history import plan_regular_daily
from ktradelink._https_transport import (
    DeliveryState,
    HttpsTransport,
    TransportError,
    TransportFailure,
)
from ktradelink._order_book_plan import plan_order_book_request
from ktradelink._paper import paper_profile, plan_db_paper_request
from ktradelink._request_plan import QuotePlanUnavailable, plan_ticker_request

_TICKER = "fetch_ticker"
_BOOK = "fetch_order_book"
_DAILY = "fetch_ohlcv"
_ACCOUNT = {"fetch_balance": "kt00001", "fetch_positions": "kt00018"}
_OTHER = {"fetch_minute_ohlcv", "fetch_tick_ohlcv", "fetch_trades", "load_markets", "fetch_open_orders", "fetch_fills",
          "create_order", "amend_order", "cancel_order"}
_DATES = {"since": "2026-01-02", "until": "2026-01-05", "adjustment": "adjusted"}


@pytest.mark.parametrize("broker,origin,candidates,metadata", [
    ("kis", "https://openapivts.koreainvestment.com:29443", {_TICKER, _BOOK}, set()),
    ("kiwoom", "https://mockapi.kiwoom.com", {_TICKER, _BOOK, _DAILY, *_ACCOUNT, *_OTHER}, set()),
    ("ls", None, set(), set()),
    ("db", None, set(), {_TICKER, _BOOK, _DAILY}),
    ("toss", None, set(), set()),
    ("meritz", None, set(), set()),
])
def test_paper_matrix_matches_sdk_without_promoting_metadata(broker, origin, candidates, metadata):
    assert paper_profile(broker) == paper_profile(broker, _TICKER)
    assert candidates == {
        row.method for row in kt.capabilities(broker)
        if row.environment == "paper" and row.state == "documented_candidate"
    }
    for method in (_TICKER, _BOOK, _DAILY, *_ACCOUNT, *_OTHER):
        profile = paper_profile(broker, method)
        assert (profile.broker, profile.environment, profile.method) == (broker, "paper", method)
        assert profile.reason
        if method in candidates:
            assert profile.state == "documented_candidate"
            if method in _ACCOUNT:
                account = plan_account(broker, "paper", method)
                assert profile.origin == account.origin == origin
                assert ("api-id", _ACCOUNT[method]) in account.public_headers
                continue
            if method in _OTHER:
                assert profile.origin == origin  # Plans: test_kiwoom_bundle.py.
                continue
            if method == _DAILY:
                plan = plan_regular_daily(
                    broker, "005930", environment="paper", venue="KRX",
                    since_ms=1767312000000, until_ms=1767657600000, limit=None,
                )
                assert plan is not None and ("api-id", "ka11081") in plan.public_headers
            else:
                planner = plan_ticker_request if method == _TICKER else plan_order_book_request
                plan = planner(broker, "005930", environment="paper", venue="KRX")
            assert profile.origin == plan.origin == plan.auth.token_origin == origin
            assert plan.environment == plan.auth.environment == "paper"
        else:
            assert profile.origin is None
            assert profile.state == ("metadata_only" if method in metadata else "blocked")


@pytest.mark.parametrize("broker", ["db", "ls", "toss", "meritz"])
def test_no_fallback_to_production(broker):
    with pytest.raises(CredentialError):
        CredentialIdentity(broker, "paper", "sample")
    with pytest.raises(kt.UnsupportedCapability):
        kt.connect(broker, environment="paper", credentials=kt.Credentials("mock", "mock"))
    with pytest.raises(QuotePlanUnavailable):
        plan_ticker_request(broker, "005930", environment="paper", venue="KRX")


@pytest.mark.parametrize("broker", ["kis", "kiwoom"])
def test_candidate_requires_reviewed_origin_and_current_capability(monkeypatch, broker):
    monkeypatch.setitem(
        _request_plan._PAPER_ORIGINS, broker, _request_plan._LIVE_ORIGINS[broker]
    )
    profile = paper_profile(broker)
    assert (profile.state, profile.origin, profile.reason) == (
        "blocked", None, "paper_origin_mismatch"
    )
    monkeypatch.delitem(_request_plan._PAPER_ORIGINS, broker)
    assert paper_profile(broker).reason == "paper_capability_unavailable"


class _Alias(str):
    pass


@pytest.mark.parametrize("broker,method", [
    ("KIS", _TICKER), (_Alias("ls"), _TICKER), ("kis", _Alias(_BOOK)), ("db", "transfer"),
])
def test_unknown_profiles_are_rejected(broker, method):
    with pytest.raises(QuotePlanUnavailable):
        paper_profile(broker, method)


@pytest.mark.parametrize("method,tr,adjustment,flag", [
    (_TICKER, "PRICE", None, None),
    (_BOOK, "HOGA", None, None),
    (_DAILY, "CHARTDAY", "adjusted", "1"),
    (_DAILY, "CHARTDAY", "raw", "0"),
])
def test_db_inputs_match_publisher_shape_without_binding_a_server(method, tr, adjustment, flag):
    options = {**_DATES, "adjustment": adjustment} if method == _DAILY else {}
    example = plan_db_paper_request(method, "00AB12", environment="paper", **options)
    assert (example.broker, example.environment, example.venue) == ("db", "paper", "KRX")
    assert (example.tr_code, example.symbol, example.method) == (tr, "00AB12", "POST")
    inputs = {"InputCondMrktDivCode": "J", "InputIscd1": "00AB12"}
    if method == _DAILY:
        inputs.update(InputDate1="20260102", InputDate2="20260105", InputOrgAdjPrc=flag)
        reference = plan_daily_candle_request("db", "00AB12", environment="live", **options)
    else:
        planner = plan_ticker_request if method == _TICKER else plan_order_book_request
        reference = planner("db", "00AB12", environment="live", venue="KRX")
    assert json.loads(example.json_body) == {"In": inputs}
    assert (example.path, example.json_body) == (reference.path, reference.json_body)
    assert not hasattr(example, "origin") and not hasattr(example, "auth")
    with pytest.raises(FrozenInstanceError):
        example.environment = "live"
    with pytest.raises(TransportError) as failure:
        HttpsTransport().send(example)
    assert failure.value.kind is TransportFailure.INVALID_REQUEST
    assert failure.value.delivery is DeliveryState.NOT_SENT


@pytest.mark.parametrize("options", [
    {"environment": "live"}, {"environment": _Alias("paper")}, {"venue": "NXT"},
    {"venue": _Alias("KRX")}, {"symbol": "005930_NX"}, {"symbol": "００５９３０"},
    {"symbol": "A005930"}, {"symbol": "00ab12"}, {"method": "load_markets"},
    {"method": _Alias(_TICKER)}, {"since": "2026-01-02"}, {"adjustment": "raw"},
    {"method": _BOOK, "until": "2026-01-05"}, {"method": _DAILY},
    {"method": _DAILY, **_DATES, "since": "2026-01-06"},
    {"method": _DAILY, **_DATES, "until": "2026-02-29"},
    {"method": _DAILY, **_DATES, "since": "20260102"},
    {"method": _DAILY, **_DATES, "since": None},
    {"method": _DAILY, **_DATES, "until": None},
    {"method": _DAILY, **_DATES, "adjustment": None},
    {"method": _DAILY, **_DATES, "adjustment": _Alias("raw")},
])
def test_db_refuses_ambiguous_or_ignored_fields(options):
    args = {"method": _TICKER, "symbol": "005930", "environment": "paper", **options}
    with pytest.raises(QuotePlanUnavailable):
        plan_db_paper_request(**args)


def test_db_requires_explicit_environment_and_has_no_credentials_or_override():
    with pytest.raises(TypeError):
        plan_db_paper_request(_TICKER, "005930")
    for field in ("credentials", "origin", "allow_network", "limit"):
        with pytest.raises(TypeError):
            plan_db_paper_request(_TICKER, "005930", environment="paper", **{field: None})
    assert not hasattr(kt, "plan_db_paper_request")
    assert not hasattr(kt, "paper_profile")
    assert not hasattr(_paper, "connect")
