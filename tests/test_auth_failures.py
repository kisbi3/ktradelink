"""Synthetic HTTP only. Broker errors must not leak values, retry or switch origins."""

import pytest

import ktradelink as kt
from ktradelink import _public_client
from ktradelink._error_codes import shown_detail
from ktradelink.diagnostics import diagnose
from tests.test_public_fetch_ticker import (
    HOSTS,
    NOW_MS,
    SECRET,
    SECRETS,
    TOKEN,
    TOKEN_BODIES,
    UPSTREAM,
    Clock,
    assert_clean,
    body,
    client,
    connection,
    serve,
)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", Clock(NOW_MS))
    monkeypatch.setattr(_public_client, "_decoder_preflight", lambda _broker: True)
    serve(monkeypatch)


def _assert_failure(monkeypatch, broker, data, cls, reason, category):
    environment = "live" if broker == "ls" else "paper"
    factory = serve(monkeypatch, connection(data=data))
    session = client(broker, environment)
    with pytest.raises(cls) as caught:
        session.fetch_ticker("005930")
    error = caught.value
    assert error.stage == "token"
    assert error.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    assert error.reason == reason
    assert error.detail == shown_detail(error.detail)  # A field name at most.
    assert_clean(error)
    diagnostic = diagnose(error)
    assert diagnostic.code == reason and diagnostic.category == category
    assert all(value not in repr(diagnostic) for value in SECRETS)
    assert not session._reusable_token()
    assert factory.call_count == 1
    assert factory.call_args.args[0] == HOSTS[broker, environment][0]


@pytest.mark.parametrize("code,cls,reason,category", [
    *[(code, kt.AuthenticationError, "broker_environment_mismatch", "authentication")
      for code in (8030, 8031)],
    *[(code, kt.AuthenticationError, "broker_credentials_rejected", "authentication")
      for code in (8001, 8002, 8020)],
    *[(code, kt.AuthenticationError, "broker_device_authentication_failed", "authentication")
      for code in (8040, 8050)],
    *[(code, kt.RateLimitExceeded, "broker_rate_limit_exceeded", "throttled")
      for code in (1700, 1701, 1702)],
    (8010, kt.PermissionDenied, "broker_ip_mismatch", "permission"),
    (8104, kt.UnsupportedCapability, "broker_paper_route_unsupported", "unsupported"),
])
def test_kiwoom_token_failure(monkeypatch, code, cls, reason, category):
    data = body({"return_code": code, "return_msg": " ".join(SECRETS)})
    _assert_failure(monkeypatch, "kiwoom", data, cls, reason, category)


WRAPPED = {"return_code": 2, "return_msg": SECRET + "[8030:" + UPSTREAM + "] [8001:x]"}


@pytest.mark.parametrize("empty", [
    {}, {"token": ""}, {"token": "", "token_type": "", "expires_dt": ""},
    {"token": None, "token_type": None, "expires_dt": None},
])
def test_kiwoom_wrapped_environment_failure(monkeypatch, empty):
    _assert_failure(monkeypatch, "kiwoom", body({**WRAPPED, **empty}), kt.AuthenticationError,
                    "broker_environment_mismatch", "authentication")


@pytest.mark.parametrize("wrapper", [2, 3])
@pytest.mark.parametrize("code,cls,reason,category", [
    (8001, kt.AuthenticationError, "broker_credentials_rejected", "authentication"),
    (8010, kt.PermissionDenied, "broker_ip_mismatch", "permission"),
    (8030, kt.AuthenticationError, "broker_environment_mismatch", "authentication"),
    (8031, kt.AuthenticationError, "broker_environment_mismatch", "authentication"),
    (1700, kt.RateLimitExceeded, "broker_rate_limit_exceeded", "throttled"),
])
def test_other_wrapped_token_refusals_name_their_cause(
        monkeypatch, wrapper, code, cls, reason, category):
    data = {"return_code": wrapper, "return_msg": f"{SECRET}[{code}:{UPSTREAM}] [8020:x]"}
    _assert_failure(monkeypatch, "kiwoom", body(data), cls, reason, category)


@pytest.mark.parametrize("change", [
    *[{"return_code": code} for code in (0, 1, 4, -2, True, "2", 2.0, None)],
    *[{"return_msg": text} for text in (
        "[8005:x]", "[9999:x]", "[9999:x] [8030:x]", "[8030]", "[8030 :x]", "8030:x",
        "[08030:x]", "[\uff18030:x]", "", None, 8030, ["[8030:x]"])],
    {"token": TOKEN}, {"token_type": "bearer"}, {"expires_dt": "20270102120103"},
    {"token": False}, {"token": 0}, {"token": []}, {"extra": ""},
    {**TOKEN_BODIES["kiwoom"], "return_code": 2},
])
def test_other_wrapped_kiwoom_token_failures_fail_closed(monkeypatch, change):
    _assert_failure(monkeypatch, "kiwoom", body({**WRAPPED, **change}), kt.ResponseSchemaError,
                    "token_response_invalid_or_unverified", "schema")


@pytest.mark.parametrize("field", ["token", "token_type", "expires_dt"])
def test_direct_kiwoom_codes_still_reject_token_fields(monkeypatch, field):
    _assert_failure(monkeypatch, "kiwoom", body({"return_code": 8030, field: ""}),
                    kt.ResponseSchemaError, "token_response_invalid_or_unverified", "schema")


def test_kis_environment_failure(monkeypatch):
    data = body({"rt_cd": "1", "msg_cd": "MCA00124", "msg1": " ".join(SECRETS)})
    _assert_failure(monkeypatch, "kis", data, kt.AuthenticationError,
                    "broker_environment_mismatch", "authentication")


@pytest.mark.parametrize("broker,data", [
    ("kiwoom", body({"return_code": code, "return_msg": "[8030] " + SECRET}))
    for code in (3, True, "8030", 8030.0, -8030, 9999, None)
] + [
    ("kiwoom", b'{"return_code":0,"return_code":8030}'),
    ("kiwoom", body({**TOKEN_BODIES["kiwoom"], "return_code": 8030})),
    ("kiwoom", body({"rt_cd": "1", "msg_cd": "MCA00124"})),
    ("kis", body({"rt_cd": 1, "msg_cd": "MCA00124"})),
    ("kis", body({"rt_cd": "0", "msg_cd": "MCA00124"})),
    ("kis", body({"rt_cd": "1", "msg1": "MCA00124 " + SECRET})),
    ("kis", body({"error_code": "MCA00124", "error_description": UPSTREAM})),
    ("kis", body({**TOKEN_BODIES["kis"], "rt_cd": "1", "msg_cd": "MCA00124"})),
    ("kis", body({**TOKEN_BODIES["kis"], "msg_cd": "MCA00124"})),
    ("kis", body({"return_code": 8030})),
    ("ls", body({"return_code": 8030})),
    ("ls", body({"rt_cd": "1", "msg_cd": "MCA00124"})),
])
def test_ambiguous_or_foreign_envelopes_fail_closed(monkeypatch, broker, data):
    _assert_failure(monkeypatch, broker, data, kt.ResponseSchemaError,
                    "token_response_invalid_or_unverified", "schema")


@pytest.mark.parametrize("broker", ["kis", "kiwoom", "ls"])
@pytest.mark.parametrize("bad", [" ", "\t", "\x7f", "\ud800", "한"])
def test_unusable_header_characters_never_enter_cache(monkeypatch, broker, bad):
    key = "token" if broker == "kiwoom" else "access_token"
    data = body({**TOKEN_BODIES[broker], key: TOKEN + bad})
    _assert_failure(monkeypatch, broker, data, kt.ResponseSchemaError,
                    "token_response_invalid_or_unverified", "schema")


@pytest.mark.parametrize("broker,method,options", [
    ("toss", "load_markets", {"market": "KOSPI"}),
    ("toss", "fetch_ticker", {"symbol": "005930"}),
    ("toss", "fetch_order_book", {"symbol": "005930", "venue": "BROKER_COMPOSITE"}),
    ("db", "fetch_ticker", {"symbol": "005930"}),
    ("kis", "fetch_ticker", {"symbol": "005930"}),
    ("kiwoom", "fetch_ticker", {"symbol": "005930"}),
    ("ls", "fetch_ticker", {"symbol": "005930"}),
    ("toss", "close", {}),
])
def test_inherited_client_detaches_before_locks_or_cache(monkeypatch, broker, method, options):
    factory = serve(monkeypatch)
    acks = {"db_production_key_acknowledged": True,
            "db_no_prior_token_acknowledged": True} if broker == "db" else {}
    session = client(broker, **acks)
    provider, cache = session._provider, session._cache
    session._market_cache["KOSPI"] = (10**25, ())
    # Stand in for a fork without a real subprocess or risking a hung test.
    session._state_lock = session._token_lock = session._market_lock = None
    monkeypatch.setattr(_public_client, "getpid", lambda: session._token_owner_pid + 1)
    assert session.closed and ", closed" in repr(session)
    if method == "close":
        session.close()
    else:
        with pytest.raises(kt.ClientClosed) as caught:
            getattr(session, method)(**options)
        assert diagnose(caught.value).code == "client_inherited_from_another_process"
        assert caught.value.delivery is kt.DeliveryState.NOT_SENT
        assert_clean(caught.value)
    session.close()
    assert session.closed
    assert session._provider is not provider and session._cache is not cache
    assert not session._market_cache and not session._reusable_token()
    factory.assert_not_called()
