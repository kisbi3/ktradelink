"""Answers that broke the first real connection to Kiwoom or Meritz, given by the
four brokers no key has reached yet (ADR 0044). Every value is synthetic.
"""

import json
from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink._error_codes import http_refusal, shown_detail
from tests.test_extended_depth import db_book
from tests.test_public_db_toss import (
    DB_QUOTE,
    DB_TOKEN,
    TOSS_QUOTE,
    TOSS_TOKEN,
    _db_client,
    _toss_client,
)
from tests.test_public_fetch_ticker import (
    UPSTREAM,
    assert_clean,
    body,
    client,
    connection,
    quote_body,
    serve,
    token_body,
)

pytest.importorskip("_ktradelink_native")
NAMED = {"accept": "*/*", "user-agent": "python-http-client/3"}
BROKERS = {
    "kis": (lambda: client("kis"), lambda: token_body("kis"), lambda: quote_body("kis")),
    "ls": (client, lambda: token_body("ls"), lambda: quote_body("ls")),
    "db": (_db_client, lambda: body(DB_TOKEN), lambda: body(DB_QUOTE)),
    "toss": (_toss_client, lambda: body(TOSS_TOKEN), lambda: body(TOSS_QUOTE)),
}
PAGE = b"\r\n<html>" + UPSTREAM.encode() + b"</html>"


def fails(session):
    with pytest.raises(kt.KTradeLinkError) as caught:
        session.fetch_ticker("005930")
    assert_clean(caught.value)
    assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    return caught.value


@pytest.mark.parametrize("broker", BROKERS)
def test_every_request_names_the_program(broker, monkeypatch):
    make, token, quote = BROKERS[broker]
    sent = connection(data=token()), connection(data=quote())
    serve(monkeypatch, *sent)
    make().fetch_ticker("005930")
    for conn in sent:
        assert conn.request.call_args.kwargs["headers"].items() >= NAMED.items()


def test_verified_kiwoom_requests_are_unchanged(monkeypatch):
    sent = connection(data=token_body("kiwoom")), connection(data=quote_body("kiwoom"))
    serve(monkeypatch, *sent)
    client("kiwoom").fetch_ticker("005930")
    for conn in sent:
        assert conn.request.call_args.kwargs["headers"].keys().isdisjoint(NAMED)


@pytest.mark.parametrize("broker", BROKERS)
@pytest.mark.parametrize("stage", ["token", "quote"])
def test_a_web_page_is_named_and_never_shown(broker, stage, monkeypatch):
    make, token, _ = BROKERS[broker]
    answers = [connection(data=PAGE)]
    if stage == "quote":
        answers.insert(0, connection(data=token()))
    factory = serve(monkeypatch, *answers)
    error = fails(make())
    assert (type(error), error.reason, error.stage) == (
        kt.BrokerRejected, "broker_answered_with_web_page", stage)
    assert factory.call_count == len(answers)


@pytest.mark.parametrize("broker,changes", [
    *[(broker, change) for broker in ("ls", "db", "toss") for change in (
        {"refresh_token": "x"}, {"scope": "login"}, {"scope": None}, {"token_type": "bearer"},
        {"token_type": ...}, {"expires_in": "86400"})],
    *[(broker, change) for broker in ("ls", "db") for change in (
        {"scope": ...}, {"rsp_cd": "00000", "rsp_msg": "x"}, {"expire_in": "86400"},
        {"expires_in": ..., "expire_in": 86400})],
])
def test_harmless_differences_in_a_token_answer(broker, changes, monkeypatch):
    make, token, quote = BROKERS[broker]
    answer = {k: v for k, v in (json.loads(token()) | changes).items() if v is not ...}
    factory = serve(monkeypatch, connection(data=body(answer)), connection(data=quote()))
    assert make().fetch_ticker("005930").broker == broker
    assert factory.call_count == 2


@pytest.mark.parametrize("broker,changes,detail", [
    *[(broker, {"expires_in": None}, "token: expires_in") for broker in BROKERS],
    *[(broker, {"access_token": ""}, "token: access_token") for broker in BROKERS],
    ("kis", {"access_token_token_expired": "soon"}, "token: access_token_token_expired"),
    ("kis", {"rt_cd": "1"}, "token: status"),
    ("ls", {"rsp_cd": "IGW00103"}, "rsp_cd: IGW00103"),
    ("db", {"rsp_cd": UPSTREAM}, "token: rsp_cd"),
    ("toss", {"error": UPSTREAM}, "token: error"),
    ("toss", {"error": "invalid_client"}, "error: invalid_client"),
])
def test_a_refused_token_answer_names_the_field(broker, changes, detail, monkeypatch):
    make, token, _ = BROKERS[broker]
    factory = serve(monkeypatch, connection(data=body(json.loads(token()) | changes)))
    error = fails(make())
    assert (type(error), error.detail) == (kt.ResponseSchemaError, detail)
    assert factory.call_count == 1


def db(code):
    return {"rsp_cd": code, "rsp_msg": UPSTREAM}


def toss(code):
    return {"error": {"requestId": "x", "code": code, "message": UPSTREAM}}


def oauth(code):
    return {"error": code, "error_description": UPSTREAM}


@pytest.mark.parametrize("broker,status,data,cls,reason,detail", [
    ("db", 200, db("IGW00103"), kt.AuthenticationError, "broker_credentials_rejected", "rsp_cd: IGW00103"),
    ("db", 403, db("IGW00105"), kt.AuthenticationError, "broker_credentials_rejected", "rsp_cd: IGW00105"),
    ("db", 403, db("IGW00201"), kt.RateLimitExceeded, "broker_rate_limit_exceeded", "rsp_cd: IGW00201"),
    ("db", 403, db("IGW00303"), kt.PermissionDenied, "broker_ip_mismatch", "rsp_cd: IGW00303"),
    ("db", 403, db("IGW00121"), kt.PermissionDenied, "http_forbidden", "rsp_cd: IGW00121"),
    ("toss", 401, oauth("invalid_client"), kt.AuthenticationError, "broker_credentials_rejected",
     "error: invalid_client"),
    ("toss", 403, oauth("access_denied"), kt.PermissionDenied, "broker_ip_mismatch",
     "error: access_denied"),
    ("toss", 403, oauth(UPSTREAM), kt.PermissionDenied, "http_forbidden", None),
    ("kis", 403, oauth("x") | {"error_code": "EGW00103"}, kt.PermissionDenied, "http_forbidden",
     "error_code: EGW00103"),
    ("ls", 403, db("IGW00103"), kt.PermissionDenied, "http_forbidden", "rsp_cd: IGW00103"),
])
def test_a_refused_token_request_names_its_cause(broker, status, data, cls, reason, detail, monkeypatch):
    factory = serve(monkeypatch, connection(status, body(data)))
    error = fails(BROKERS[broker][0]())
    assert (type(error), error.reason, error.detail, error.stage) == (cls, reason, detail, "token")
    assert factory.call_count == 1


@pytest.mark.parametrize("broker,status,data,cls,reason,renewed", [
    ("db", 500, db("IGW00201"), kt.RateLimitExceeded, "broker_rate_limit_exceeded", False),
    ("db", 500, db("IGW40013"), kt.BrokerRejected, "broker_request_rejected", False),
    ("db", 500, db("IGW50005"), kt.BrokerUnavailable, "http_server_error", False),
    ("db", 403, db("IGW40342"), kt.PermissionDenied, "broker_permission_denied", False),
    ("toss", 401, toss("expired-token"), kt.AuthenticationError, "broker_token_expired", True),
    ("toss", 401, toss("rate-limit-exceeded"), kt.AuthenticationError, "http_unauthorized", True),
    ("toss", 429, toss("rate-limit-exceeded"), kt.RateLimitExceeded, "broker_rate_limit_exceeded", False),
    ("toss", 503, toss("maintenance"), kt.BrokerUnavailable, "http_server_error", False),
    ("kis", 500, {"rt_cd": "1", "msg_cd": "EGW00201"}, kt.RateLimitExceeded,
     "broker_rate_limit_exceeded", False),
    ("kis", 500, {"rt_cd": "1", "msg_cd": "EGW00123"}, kt.AuthenticationError, "broker_token_expired", True),
    ("ls", 500, db("IGW00201"), kt.BrokerUnavailable, "http_server_error", False),
    ("db", 500, None, kt.BrokerUnavailable, "http_server_error", False),
    # A throttle keeps its class. Only a code that rejects the token drops it.
    ("db", 429, db("IGW00121"), kt.RateLimitExceeded, "http_rate_limited", True),
    ("db", 429, db("IGW00122"), kt.RateLimitExceeded, "http_rate_limited", True),
    ("db", 429, db("IGW00123"), kt.RateLimitExceeded, "http_rate_limited", True),
    ("db", 429, db("IGW00201"), kt.RateLimitExceeded, "broker_rate_limit_exceeded", False),
    ("db", 429, db("IGW40013"), kt.RateLimitExceeded, "http_rate_limited", False),
    ("db", 429, None, kt.RateLimitExceeded, "http_rate_limited", False),
    ("db", 403, db("IGW40013"), kt.PermissionDenied, "http_forbidden", False),
    ("kis", 429, {"rt_cd": "1", "msg_cd": "EGW00123"}, kt.RateLimitExceeded, "http_rate_limited", True),
    ("kis", 429, {"rt_cd": "1", "msg_cd": "EGW00201"}, kt.RateLimitExceeded,
     "broker_rate_limit_exceeded", False),
    ("kis", 429, None, kt.RateLimitExceeded, "http_rate_limited", False),
    ("toss", 429, toss("expired-token"), kt.RateLimitExceeded, "http_rate_limited", True),
    ("ls", 429, db("IGW00123"), kt.RateLimitExceeded, "http_rate_limited", False),
])
def test_a_refused_quote_uses_the_brokers_own_code(
        broker, status, data, cls, reason, renewed, monkeypatch):
    make, token, quote = BROKERS[broker]
    bad = connection(status, PAGE if data is None else body(data))
    fresh = body(json.loads(token()) | {"access_token": "SYNTHETIC-NEXT-TOKEN"})
    after = [connection(data=fresh)] if renewed else []
    factory = serve(monkeypatch, connection(data=token()), bad, *after, last := connection(data=quote()))
    session = make()
    error = fails(session)
    assert (type(error), error.reason, error.stage) == (cls, reason, "quote")
    assert factory.call_count == 2  # Never repeated by itself.
    session.fetch_ticker("005930")
    assert factory.call_count == 3 + renewed
    headers = {k.lower(): v for k, v in dict(last.request.call_args.kwargs["headers"]).items()}
    assert ("SYNTHETIC-NEXT-TOKEN" in headers["authorization"]) is renewed


@pytest.mark.parametrize("code,reason", [
    ("IGW00121", "broker_token_rejected"), ("IGW00123", "broker_token_expired")])
def test_a_db_token_refused_under_http_403_is_dropped(code, reason, monkeypatch):
    serve(monkeypatch, connection(data=body(DB_TOKEN)), connection(403, body(db(code))))
    session = _db_client()
    error = fails(session)
    assert (type(error), error.reason) == (kt.AuthenticationError, reason)
    assert session._reusable_token() is False


def test_codes_are_read_only_in_their_published_form():
    assert http_refusal("db", {"rsp_cd": 201}) is None
    assert http_refusal("ls", db("IGW00201")) is None  # DB's table is not LS's.
    assert http_refusal("db", [db("IGW00201")]) is None
    assert shown_detail(f"error: {UPSTREAM}") is None


def test_an_empty_db_side_is_a_book(monkeypatch):
    data = db_book()
    for rank in range(1, 6):
        data["Out"][f"Askp{rank}"] = data["Out"][f"AskpRsqn{rank}"] = "0"
    serve(monkeypatch, connection(data=body(DB_TOKEN)), connection(data=body(data)))
    book = _db_client().fetch_order_book("005930")
    assert book.asks == () and len(book.bids) == 5


@pytest.mark.parametrize("limit,prices", [(None, ("101", "102", "103")), (1, ("101",))])
def test_toss_asks_may_come_highest_first(limit, prices, monkeypatch):
    asks = [{"price": price, "volume": "1"} for price in ("103", "102", "101")]
    data = {"result": {"currency": "KRW", "asks": asks, "bids": [{"price": "100", "volume": "1"}]}}
    serve(monkeypatch, connection(data=body(TOSS_TOKEN)), connection(data=body(data)))
    book = _toss_client().fetch_order_book(
        "005930", venue="BROKER_COMPOSITE", limit=limit)
    assert tuple(level.price for level in book.asks) == tuple(map(Decimal, prices))
