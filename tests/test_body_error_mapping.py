"""Offline tests for ADR 0017 broker HTTP-200 body error & rate-limit mapping.

No socket, DNS, broker, account or order call is ever made. All credentials,
tokens and response payloads are synthetic.
"""

from datetime import timedelta, timezone

import pytest

import ktradelink
from ktradelink import _public_client
from ktradelink._error_codes import classify_quote_body_error, shown_detail
from ktradelink.errors import (
    AuthenticationError,
    BrokerRejected,
    DeliveryState,
    RateLimitExceeded,
    UnsupportedCapability,
)
from tests.test_public_fetch_ticker import (
    KEY,
    NOW_MS,
    SECRET,
    SECRETS,
    UPSTREAM,
    Clock,
    body,
    connection,
    serve,
    token_body,
)

KST = timezone(timedelta(hours=9))


def _client(broker: str, *, environment: str = "live") -> ktradelink.BrokerClient:
    kwargs = {"kis_expiry_timezone": KST} if broker == "kis" else {}
    return ktradelink.connect(
        broker,
        environment=environment,
        credentials=ktradelink.Credentials(KEY, SECRET),
        allow_network=True,
        accept_unverified=True,
        **kwargs,
    )


def _assert_clean_error(error: ktradelink.KTradeLinkError, expected_reason: str) -> None:
    assert error.reason == expected_reason
    assert error.stage == "quote"
    assert error.delivery is DeliveryState.RESPONSE_RECEIVED
    assert error.detail in (None, shown_detail(error.detail))  # A short code at most.
    assert error.__cause__ is None
    assert error.__context__ is None
    text = str(error)
    for secret in SECRETS:
        assert secret not in text


# --- unit tests for _error_codes -------------------------------------------

@pytest.mark.parametrize("broker,root,expected_cls,expected_reason,expected_drop", [
    ("kis", {"rt_cd": "1", "msg_cd": "EGW00201", "msg1": UPSTREAM},
     RateLimitExceeded, "broker_rate_limit_exceeded", False),
    ("kis", {"rt_cd": "1", "msg_cd": "EGW00123", "msg1": UPSTREAM},
     AuthenticationError, "broker_token_expired", True),
    ("kis", {"rt_cd": "1", "msg_cd": "MCA00124", "msg1": UPSTREAM},
     AuthenticationError, "broker_environment_mismatch", False),
    ("kis", {"rt_cd": "1", "msg_cd": "UNKNOWN_CODE", "msg1": UPSTREAM},
     BrokerRejected, "quote_status_not_success", False),
    ("kis", {"rt_cd": "1"},
     BrokerRejected, "quote_status_not_success", False),
    ("kis", {"rt_cd": "1", "msg_cd": 1700},
     BrokerRejected, "quote_status_not_success", False),
    ("kiwoom", {"return_code": 1700, "return_msg": UPSTREAM},
     RateLimitExceeded, "broker_rate_limit_exceeded", False),
    ("kiwoom", {"return_code": 1701, "return_msg": UPSTREAM},
     RateLimitExceeded, "broker_rate_limit_exceeded", False),
    ("kiwoom", {"return_code": 1702, "return_msg": UPSTREAM},
     RateLimitExceeded, "broker_rate_limit_exceeded", False),
    ("kiwoom", {"return_code": 8005, "return_msg": UPSTREAM},
     AuthenticationError, "broker_token_rejected", True),
    ("kiwoom", {"return_code": 8031, "return_msg": UPSTREAM},
     AuthenticationError, "broker_token_rejected", True),
    ("kiwoom", {"return_code": 8103, "return_msg": UPSTREAM},
     AuthenticationError, "broker_token_rejected", True),
    ("kiwoom", {"return_code": 8030, "return_msg": UPSTREAM},
     AuthenticationError, "broker_environment_mismatch", False),
    ("kiwoom", {"return_code": 8104, "return_msg": UPSTREAM},
     UnsupportedCapability, "broker_paper_route_unsupported", False),
    ("kiwoom", {"return_code": 3, "return_msg": "[8005:Token이 유효하지 않습니다]"},
     AuthenticationError, "broker_token_rejected", True),
    ("kiwoom", {"return_code": "3", "return_msg": "[8005:x]"},
     BrokerRejected, "quote_status_not_success", False),
    ("kiwoom", {"return_code": 4, "return_msg": "[8005:x]"},
     BrokerRejected, "quote_status_not_success", False),
    ("kiwoom", {"return_code": True},
     BrokerRejected, "quote_status_not_success", False),
    ("kiwoom", {"return_code": "1700"},
     BrokerRejected, "quote_status_not_success", False),
    # LS has no documented REST throttle or token-invalid body code.
    ("ls", {"rsp_cd": "EGW00201", "rsp_msg": UPSTREAM},
     BrokerRejected, "quote_status_not_success", False),
    ("ls", {"rsp_cd": "1700", "rsp_msg": UPSTREAM},
     BrokerRejected, "quote_status_not_success", False),
    ("ls", {"rsp_cd": "8005", "rsp_msg": UPSTREAM},
     BrokerRejected, "quote_status_not_success", False),
    # Cross-broker code transfer must never happen (G-E1).
    ("kis", {"rt_cd": "1", "msg_cd": "IGW00201"},
     BrokerRejected, "quote_status_not_success", False),
    ("kis", {"rt_cd": "1", "msg_cd": "EGW00200"},
     BrokerRejected, "quote_status_not_success", False),
    ("kis", {"rt_cd": "1", "return_code": 1700},
     BrokerRejected, "quote_status_not_success", False),
    ("kiwoom", {"return_code": 1, "msg_cd": "EGW00201"},
     BrokerRejected, "quote_status_not_success", False),
])
def test_classify_quote_body_error(
    broker, root, expected_cls, expected_reason, expected_drop,
):
    decision = classify_quote_body_error(broker, root)
    assert decision.error_cls is expected_cls
    assert decision.reason == expected_reason
    assert decision.drop_token is expected_drop


@pytest.mark.parametrize("message", [
    None, 8005, ["[8005:x]"], "8005", "CODE=8005", "[8005]", "8005:x]",
    "[8005 :x]", "[80050:x]", "[08005:x]", "[８００５:x]", "[8001:x]",
    "[8030:x] [8005:y]",
])
def test_kiwoom_unverified_wrappers_cannot_revoke(message):
    decision = classify_quote_body_error("kiwoom", {"return_code": 3, "return_msg": message})
    assert decision.error_cls is BrokerRejected and not decision.drop_token


@pytest.mark.parametrize("code", ["8031", "8103"])
def test_kiwoom_wrapped_token_codes_revoke(code):
    decision = classify_quote_body_error(
        "kiwoom", {"return_code": 3, "return_msg": f"x[{code}:y] [8030:z]"})
    assert (decision.reason, decision.drop_token) == ("broker_token_rejected", True)


@pytest.mark.parametrize("message,cls,reason", [
    ("[2000](RC4058:x)", BrokerRejected, "broker_paper_market_closed"),
    ("[2000](RC5006:x)", BrokerRejected, "broker_paper_account_not_for_orders"),
    ("[2000](RC4091:x)", BrokerRejected, "broker_paper_account_ended"),
    ("[2000](RC7006:x)", UnsupportedCapability, "broker_paper_route_unsupported"),
    ("(RC9000:x)", UnsupportedCapability, "broker_paper_route_unsupported"),
    ("(RC1234:x)", BrokerRejected, "quote_status_not_success"),
    ("RC4058", BrokerRejected, "quote_status_not_success"),
    (4058, BrokerRejected, "quote_status_not_success"),
])
def test_kiwoom_business_refusals(message, cls, reason):
    decision = classify_quote_body_error("kiwoom", {"return_code": 20, "return_msg": message})
    assert (decision.error_cls, decision.reason, decision.drop_token) == (cls, reason, False)


# --- mocked-HTTPS BrokerClient integration tests ----------------------------

@pytest.mark.parametrize("broker,quote_payload,expected_cls,expected_reason", [
    ("kis", {"rt_cd": "1", "msg_cd": "EGW00201", "msg1": UPSTREAM},
     RateLimitExceeded, "broker_rate_limit_exceeded"),
    ("kis", {"rt_cd": "1", "msg_cd": "MCA00124", "msg1": UPSTREAM},
     AuthenticationError, "broker_environment_mismatch"),
    ("kiwoom", {"return_code": 1700, "return_msg": UPSTREAM},
     RateLimitExceeded, "broker_rate_limit_exceeded"),
    ("kiwoom", {"return_code": 1701, "return_msg": UPSTREAM},
     RateLimitExceeded, "broker_rate_limit_exceeded"),
    ("kiwoom", {"return_code": 1702, "return_msg": UPSTREAM},
     RateLimitExceeded, "broker_rate_limit_exceeded"),
    ("kiwoom", {"return_code": 8030, "return_msg": UPSTREAM},
     AuthenticationError, "broker_environment_mismatch"),
    ("kiwoom", {"return_code": 8104, "return_msg": UPSTREAM},
     UnsupportedCapability, "broker_paper_route_unsupported"),
])
def test_public_fetch_ticker_maps_non_token_body_errors_and_keeps_token(
    broker, quote_payload, expected_cls, expected_reason, monkeypatch,
):
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", Clock(NOW_MS))
    monkeypatch.setattr(_public_client, "_decoder_preflight", lambda _b: True)
    # 1st call: token + error quote; 2nd call: reuses cached token (no 2nd token call!)
    factory = serve(
        monkeypatch,
        connection(data=token_body(broker)),
        connection(data=body(quote_payload)),
        connection(data=body(quote_payload)),
    )
    client = _client(broker)
    with pytest.raises(expected_cls) as first:
        client.fetch_ticker("005930")
    _assert_clean_error(first.value, expected_reason)
    assert factory.call_count == 2  # token + quote, zero retries

    with pytest.raises(expected_cls) as second:
        client.fetch_ticker("005930")
    _assert_clean_error(second.value, expected_reason)
    assert factory.call_count == 3  # cached token reused; only 1 quote call added


@pytest.mark.parametrize("broker,quote_payload,expected_reason", [
    ("kis", {"rt_cd": "1", "msg_cd": "EGW00123", "msg1": UPSTREAM},
     "broker_token_expired"),
    ("kiwoom", {"return_code": 8005, "return_msg": UPSTREAM},
     "broker_token_rejected"),
    ("kiwoom", {"return_code": 3, "return_msg": f"인증 실패 [8005:{UPSTREAM}]"},
     "broker_token_rejected"),
    ("kiwoom", {"return_code": 8031, "return_msg": UPSTREAM},
     "broker_token_rejected"),
    ("kiwoom", {"return_code": 8103, "return_msg": UPSTREAM},
     "broker_token_rejected"),
])
def test_in_body_token_rejection_drops_cached_token_without_retrying(
    broker, quote_payload, expected_reason, monkeypatch,
):
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", Clock(NOW_MS))
    monkeypatch.setattr(_public_client, "_decoder_preflight", lambda _b: True)
    # Call 1: token #1 + rejected quote (must NOT retry inside call 1).
    # Call 2: must issue token #2 because token #1 was dropped, then quote #2.
    factory = serve(
        monkeypatch,
        connection(data=token_body(broker)),
        connection(data=body(quote_payload)),
        connection(data=token_body(broker)),
        connection(data=body(quote_payload)),
    )
    client = _client(broker)
    with pytest.raises(AuthenticationError) as first:
        client.fetch_ticker("005930")
    _assert_clean_error(first.value, expected_reason)
    assert factory.call_count == 2  # token #1 + quote #1 only; zero retry

    with pytest.raises(AuthenticationError) as second:
        client.fetch_ticker("005930")
    _assert_clean_error(second.value, expected_reason)
    assert factory.call_count == 4  # token #2 + quote #2 (token #1 was dropped)
