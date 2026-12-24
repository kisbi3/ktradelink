"""ADR 0035 and 0036. Synthetic values only. Every HTTPS connection is a mock."""

import asyncio
import http.client
import json
import pickle
import ssl
import time
from dataclasses import replace
from decimal import Decimal
from unittest.mock import MagicMock, Mock

import pytest

import ktradelink as kt
from ktradelink import _https_transport as transport
from ktradelink._credential_runtime import (
    CredentialIdentity,
    CredentialPair,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
)
from ktradelink._error_codes import kiwoom_refusal_codes, shown_detail
from ktradelink._order import plan_order
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.catalog import MarketCatalog
from ktradelink.diagnostics import diagnose, recovery_hint
from ktradelink.engine import BrokerEngine
from ktradelink.models import Fill, Market, MinuteCandle, OpenOrder, OrderReceipt
from tests.test_public_fetch_ohlcv import KEY, QUERY, SECRET, connection, page, token
from tests.test_public_fetch_order_book import payload
from tests.test_public_fetch_ticker import QUOTE_BODIES

MESSAGE = "SYNTHETIC_UPSTREAM_TEXT"
ACCOUNT = "9990001112"
CODE = "005930"
DELIVERY = kt.DeliveryState
UNKNOWN = kt.OrderOutcomeUnknown
OK = {"return_code": 0, "return_msg": MESSAGE}
ACCEPTED = {**OK, "ord_no": "0000024"}
CHANGED = {**OK, "ord_no": "0000025", "base_orig_ord_no": "0000024", "mdfy_qty": "000000000001"}
OPEN = {
    "acnt_no": ACCOUNT, "ord_no": "0000069", "stk_cd": "0101N0", "ord_stt": "접수",
    "stk_nm": "가상전자", "ord_qty": "000000000005", "ord_pric": "-000000900", "oso_qty": "3",
    "orig_ord_no": "0000000", "io_tp_nm": "+매수", "trde_tp": "보통", "tm": "154113",
    "stex_tp": "1",
}
FILL = {
    "ord_no": "0000037", "stk_nm": "가상전자", "io_tp_nm": "-매도", "ord_pric": "0",
    "ord_qty": "2", "cntr_pric": "+910", "cntr_qty": "1", "oso_qty": "1", "tdy_trde_cmsn": "310",
    "tdy_trde_tax": "", "ord_stt": "체결", "trde_tp": "시장가", "orig_ord_no": "0000024",
    "ord_tm": "153815", "stk_cd": "A005930", "stex_tp": "1",
}
BAR = {"cur_prc": "-105", "trde_qty": "7", "cntr_tm": "20261222090500", "open_pric": "+100",
       "high_pric": "+110", "low_pric": "-90"}
LISTED = {"code": "0101N0", "name": "가상상장지수", "marketCode": "8", "marketName": "ETF",
          "auditInfo": "정상", "lastPrice": "00001000"}
ORDERS = {
    "buy": ("create_order", (CODE, "buy", 1), {"order_type": "limit", "price": 900}, "kt10000",
            {"dmst_stex_tp": "KRX", "stk_cd": CODE, "ord_qty": "1", "ord_uv": "900",
             "trde_tp": "0", "cond_uv": ""}),
    "sell": ("create_order", ("0101N0", "sell", 12), {"order_type": "market"}, "kt10001",
             {"dmst_stex_tp": "KRX", "stk_cd": "0101N0", "ord_qty": "12", "ord_uv": "",
              "trde_tp": "3", "cond_uv": ""}),
    "amend": ("amend_order", ("0000024", CODE, 1), {"price": Decimal("910")}, "kt10002",
              {"dmst_stex_tp": "KRX", "orig_ord_no": "0000024", "stk_cd": CODE, "mdfy_qty": "1",
               "mdfy_uv": "910", "mdfy_cond_uv": ""}),
    "cancel": ("cancel_order", ("0000024", CODE, 1), {}, "kt10003",
               {"dmst_stex_tp": "KRX", "orig_ord_no": "0000024", "stk_cd": CODE, "cncl_qty": "1"}),
}
ACTIONS = tuple(ORDERS)


@pytest.fixture(autouse=True)
def https(monkeypatch):
    factory = MagicMock(side_effect=AssertionError("unexpected HTTPS connection"))
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: 1798815600000)
    return factory


def reply(data, api_id, *, flag="N", key="", **options):
    return connection(data, api_id=api_id, flag=flag, key=key, **options)


def client(broker="kiwoom", environment="paper", *, account=True, orders=True, enabled=True,
           **options):
    return kt.connect(broker, environment=environment, credentials=kt.Credentials(KEY, SECRET),
                      allow_network=enabled, accept_unverified=enabled, allow_account=account,
                      allow_orders=orders, **options)


def send(session, action):
    method, args, kwargs, *_ = ORDERS[action]
    return getattr(session, method)(*args, **kwargs)


def sent(conn):
    conn.request.assert_called_once()
    headers = {k.lower(): v for k, v in dict(conn.request.call_args.kwargs["headers"]).items()}
    return (conn.request.call_args.args[:2], headers["api-id"],
            json.loads(conn.request.call_args.kwargs["body"]))


def wait_in_big_steps(monkeypatch, by_path=True):
    """Slots stay taken, one per path or one for all, and each short wait of the client counts as 100 ms.

    So a deadline ends in the waiting, also on a slow machine, and not in a request before it.
    """
    passed = [0]
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *args: (args[2] + args[3] * by_path, 60_000))
    for clock in ("_public_client.monotonic_ns", "_https_transport._elapsed_ns"):
        monkeypatch.setattr(f"ktradelink.{clock}", lambda: time.monotonic_ns() + passed[0])
    monkeypatch.setattr("ktradelink._public_client.sleep",
                        lambda _seconds: passed.__setitem__(0, passed[0] + 100_000_000))


def failure(call, *args, **kwargs):
    with pytest.raises(kt.KTradeLinkError) as caught:
        call(*args, **kwargs)
    return check(caught.value)


def check(error):
    assert error.__cause__ is error.__context__ is None
    for private in (MESSAGE, KEY, SECRET, "SYNTHETIC_TOKEN", ACCOUNT, "0000024", "가상전자"):
        assert private not in str(error) and private not in repr(error)
    copied = pickle.loads(pickle.dumps(error))
    assert (type(copied), copied.args) == (type(error), error.args)
    return error


# --- orders


@pytest.mark.parametrize("action", ACTIONS)
def test_each_order_is_written_once_with_the_published_body(action, https):
    _, args, _, api_id, body = ORDERS[action]
    answer = ACCEPTED if action in ("buy", "sell") else CHANGED
    https.side_effect = [token(), conn := reply(answer, api_id)]
    receipt = send(client(), action)
    assert sent(conn) == (("POST", "/api/dostk/ordr"), api_id, body)
    assert {call.args[0] for call in https.call_args_list} == {"mockapi.kiwoom.com"}
    symbol = args[1] if action in ("amend", "cancel") else args[0]
    assert receipt == OrderReceipt("kiwoom", "paper", action, symbol, answer["ord_no"],
                                   answer.get("base_orig_ord_no"))


@pytest.mark.parametrize("original", [None, "", 24, "00x", "0000000", "9" * 21])
def test_an_odd_optional_field_never_loses_an_accepted_order(original, https):
    https.side_effect = [token(), reply({**CHANGED, "base_orig_ord_no": original}, "kt10003")]
    receipt = send(client(), "cancel")
    assert (receipt.order_id, receipt.original_order_id) == ("0000025", None)


@pytest.mark.parametrize("status", [201, 302, 400, 401, 403, 404, 408, 429, 500, 502, 503, 504])
@pytest.mark.parametrize("data", [{"return_code": 20, "return_msg": MESSAGE}, ACCEPTED, b"", b"{"])
def test_every_http_error_leaves_the_outcome_unknown(status, data, https):
    https.side_effect = [token(), conn := reply(data, "kt10000", status=status)]
    error = failure(send, client(), "buy")
    assert (type(error), error.stage) == (UNKNOWN, "order")
    assert error.delivery is not DELIVERY.NOT_SENT
    report = diagnose(error)
    assert (report.category, report.stage) == ("order_unknown", "order") and report.code
    assert recovery_hint(report) == "check_open_orders_and_fills"
    conn.request.assert_called_once()
    assert https.call_count == 2


@pytest.mark.parametrize("data,options", [
    (OK, {}), ({**OK, "ord_no": ""}, {}), ({**OK, "ord_no": "0000000"}, {}),
    ({**OK, "ord_no": 24}, {}), ({**OK, "ord_no": " 24"}, {}), ({**OK, "ord_no": "1" * 21}, {}),
    ({"ord_no": "0000024"}, {}), ({**ACCEPTED, "return_code": "0"}, {}),
    ({**ACCEPTED, "return_code": True}, {}), ({**ACCEPTED, "return_code": 20}, {}),
    ({**ACCEPTED, "return_code": 8005}, {}), ([], {}), (b"\xff", {}), (b"{", {}), (b"", {}),
    (b'{"return_code":0,"ord_no":"0000024","ord_no":"0000026"}', {}),
    ({"return_code": 20}, {"api_id": "kt10001"}), (ACCEPTED, {"api_id": None}),
    (ACCEPTED, {"api_id": "kt10000, kt10000"}),
])
def test_an_unclear_answer_is_never_a_refusal_or_a_receipt(data, options, https):
    https.side_effect = [token(), conn := reply(data, **{"api_id": "kt10000", **options})]
    error = failure(send, client(), "buy")
    assert (type(error), error.stage, error.delivery) == (
        UNKNOWN, "order", DELIVERY.RESPONSE_RECEIVED)
    conn.request.assert_called_once()
    assert https.call_count == 2


@pytest.mark.parametrize("where", ["request", "getresponse", "read"])
@pytest.mark.parametrize("cause", [TimeoutError, ConnectionResetError, ssl.SSLError, RuntimeError])
def test_a_lost_connection_leaves_the_outcome_unknown(where, cause, https):
    conn = reply(ACCEPTED, "kt10000")
    target = conn.getresponse.return_value.read if where == "read" else getattr(conn, where)
    target.side_effect = cause(MESSAGE)
    https.side_effect = [token(), conn]
    error = failure(send, client(), "buy")
    assert (type(error), error.stage) == (UNKNOWN, "order")
    assert error.delivery is not DELIVERY.NOT_SENT
    assert https.call_count == 2


def test_a_failure_before_the_write_is_reported_as_not_sent(https):
    conn = reply(ACCEPTED, "kt10000")
    conn.connect.side_effect = ConnectionRefusedError(MESSAGE)
    https.side_effect = [token(), conn]
    error = failure(send, client(), "buy")
    assert (type(error), error.stage, error.delivery) == (
        kt.TransportError, "order", DELIVERY.NOT_SENT)
    conn.request.assert_not_called()


def test_a_token_failure_never_reaches_the_order(https):
    conn = token()
    conn.getresponse.side_effect = TimeoutError(MESSAGE)
    https.side_effect = [conn]
    error = failure(send, client(), "buy")
    assert type(error) is not UNKNOWN and error.stage == "token"
    assert https.call_count == 1


def test_an_unexpected_exception_after_the_write_is_unknown(https, monkeypatch):
    https.side_effect = [token(), reply(ACCEPTED, "kt10000")]
    monkeypatch.setattr("ktradelink._public_client.status_failure", Mock(side_effect=OSError(SECRET)))
    error = failure(send, client(), "buy")
    assert (type(error), error.reason, error.delivery) == (
        UNKNOWN, "order_result_unavailable", DELIVERY.UNKNOWN)


@pytest.mark.parametrize("body,cls,reason,detail", [
    ({"return_code": 20, "return_msg": f"[2000](RC4058:{MESSAGE})"}, kt.BrokerRejected,
     "broker_paper_market_closed", "return_code: 20 [2000] RC4058"),
    ({"return_code": 20, "return_msg": f"[2000](RC5006:{MESSAGE})"}, kt.BrokerRejected,
     "broker_paper_account_not_for_orders", "return_code: 20 [2000] RC5006"),
    ({"return_code": 20, "return_msg": f"[2000](RC4091:{MESSAGE})"}, kt.BrokerRejected,
     "broker_paper_account_ended", "return_code: 20 [2000] RC4091"),
    ({"return_code": 20, "return_msg": f"[2000](RC4123:{MESSAGE})"}, kt.BrokerRejected,
     "order_refused_by_broker", "return_code: 20 [2000] RC4123"),
    ({"return_code": 7, "return_msg": MESSAGE, "ord_no": ""}, kt.BrokerRejected,
     "order_refused_by_broker", "return_code: 7"),
    ({"return_code": 1700}, kt.RateLimitExceeded, "broker_rate_limit_exceeded",
     "return_code: 1700"),
    ({"return_code": 8104}, kt.UnsupportedCapability, "broker_paper_route_unsupported",
     "return_code: 8104"),
    ({"return_code": 3, "return_msg": f"[8005:{MESSAGE}]"}, kt.AuthenticationError,
     "broker_token_rejected", "return_code: 3 [8005]"),
])
@pytest.mark.parametrize("action", ACTIONS)
def test_a_clear_refusal_names_its_codes(action, body, cls, reason, detail, https):
    https.side_effect = [token(), reply(body, ORDERS[action][3])]
    session = client()
    error = failure(send, session, action)
    assert (type(error), error.reason, error.detail, error.stage, error.delivery) == (
        cls, reason, detail, "order", DELIVERY.RESPONSE_RECEIVED)
    assert diagnose(error).code == reason
    assert session._token_ready() is (reason != "broker_token_rejected")
    assert https.call_count == 2


@pytest.mark.parametrize("text", [
    "[]", "{}", '{"return_code":"3"}', '{"return_code":true}', '{"return_code":9990001112}'])
def test_refusal_codes_accept_only_short_integers(text):
    assert kiwoom_refusal_codes(text) is None


@pytest.mark.parametrize("number", [24, 0, " 0000024", "24x", "0000000", " ", [], False, "1" * 30])
@pytest.mark.parametrize("code", [20, 1700, 8005])
@pytest.mark.parametrize("action", ACTIONS)
def test_a_refusal_with_any_order_number_is_unknown(action, code, number, https):
    https.side_effect = [token(), conn := reply(
        {"return_code": code, "return_msg": MESSAGE, "ord_no": number}, ORDERS[action][3])]
    error = failure(send, client(), action)
    assert (type(error), error.reason) == (UNKNOWN, "order_answer_contradictory")
    assert recovery_hint(diagnose(error)) == "check_open_orders_and_fills"
    conn.request.assert_called_once()
    assert https.call_count == 2


@pytest.mark.parametrize("detail,shown", [
    ("return_code: 20 [2000] RC4058", True), ("return_code: -3", True),
    ("ord_no: MissingField", True), ("return_code: 9990001112", False),
    ("return_code: 20 text", False), ("ord_no: 0000024", False), (SECRET, False), (None, False)])
def test_only_known_details_leave_an_async_worker(detail, shown):
    assert shown_detail(detail) == (detail if shown else None)


@pytest.mark.parametrize("args,kwargs,cls", [
    (("005930_NX", "buy", 1), {}, kt.InvalidSymbol), (("A005930", "buy", 1), {}, kt.InvalidSymbol),
    ((CODE, "BUY", 1), {}, kt.InvalidParameter), ((CODE, None, 1), {}, kt.InvalidParameter),
    *(((CODE, "buy", count), {}, kt.InvalidParameter)
      for count in (0, -1, True, 1.0, "1", None, Decimal(1), 10**12)),
    *(((CODE, "buy", 1), {"price": price}, kt.InvalidParameter)
      for price in (None, 0, -900, True, 900.0, "900", Decimal("900.5"), Decimal("NaN"),
                    Decimal("Infinity"), 10**12)),
    *(((CODE, "buy", 1), {"order_type": kind}, kt.InvalidParameter)
      for kind in (None, "0", "LIMIT", [])),
    ((CODE, "buy", 1), {"order_type": "market"}, kt.InvalidParameter),
])
def test_invalid_new_orders_send_nothing(args, kwargs, cls, https):
    error = failure(client().create_order, *args, **{"order_type": "limit", "price": 900, **kwargs})
    assert (type(error), error.delivery) == (cls, DELIVERY.NOT_SENT)
    https.assert_not_called()


@pytest.mark.parametrize("number", [None, "", 24, "24 ", "A24", "0000000", "２４２４２４２", "00024",
                                    "00000024", "1" * 20])
def test_invalid_order_numbers_send_nothing(number, https):
    session = client()
    assert failure(session.amend_order, number, CODE, 1, price=900).reason == "invalid_order_id"
    assert failure(session.cancel_order, number, CODE, 1).reason == "invalid_order_id"
    assert failure(session.cancel_order, "0000024", CODE, 0).reason == (
        "explicit_share_count_required")
    assert failure(session.amend_order, "0000024", CODE, 1, price=None).reason == (
        "positive_whole_won_price_required")
    https.assert_not_called()


@pytest.mark.parametrize("action", ACTIONS)
def test_orders_need_their_own_opt_in(action, https):
    assert failure(send, client(orders=False), action).reason == "order_access_not_enabled"
    assert type(failure(send, client(enabled=False), action)) is kt.NetworkDisabled
    closed = client()
    closed.close()
    assert type(failure(send, closed, action)) is kt.ClientClosed
    for account in (True, False):
        session = client("kiwoom", "live", account=account, orders=False)
        assert failure(send, session, action).reason == "order_access_not_enabled"
    session = client("ls", "live", account=False, orders=False)
    assert failure(send, session, action).reason == "order_route_not_enabled"
    https.assert_not_called()


@pytest.mark.parametrize("broker,environment", [
    ("kis", "paper"), ("kis", "live"), ("ls", "live"), ("db", "live"), ("toss", "live"), ("meritz", "paper")])
def test_other_brokers_cannot_enable_orders(broker, environment, https):
    for account in (True, False):
        with pytest.raises(kt.UnsupportedCapability):
            client(broker, environment, account=account)
    with pytest.raises(ValueError):
        plan_order(broker, environment, "buy", CODE, quantity=1, order_type="market")
    with pytest.raises(kt.InvalidParameter, match="orders_require_account_access"):
        client(account=False)
    with pytest.raises(kt.InvalidParameter):
        client(orders=1)
    https.assert_not_called()


LIVE = {"environment": "live", "allow_live_orders": True}


@pytest.mark.parametrize("action", ACTIONS)
def test_live_orders_are_written_once_to_the_live_server(action, https):
    _, _, _, api_id, body = ORDERS[action]
    answer = ACCEPTED if action in ("buy", "sell") else CHANGED
    https.side_effect = [token(), conn := reply(answer, api_id)]
    receipt = send(client(**LIVE), action)
    assert sent(conn) == (("POST", "/api/dostk/ordr"), api_id, body)
    assert [call.args[0] for call in https.call_args_list] == ["api.kiwoom.com"] * 2
    assert (receipt.environment, receipt.order_id) == ("live", answer["ord_no"])


@pytest.mark.parametrize("data,options,cls", [
    ({"return_code": 20, "return_msg": MESSAGE}, {}, kt.BrokerRejected),
    (OK, {}, UNKNOWN), (ACCEPTED, {"status": 500}, UNKNOWN), (b"", {}, UNKNOWN),
])
def test_a_live_order_is_never_repeated(data, options, cls, https):
    https.side_effect = [token(), conn := reply(data, "kt10000", **options)]
    assert type(failure(send, client(**LIVE), "buy")) is cls
    conn.request.assert_called_once()
    assert https.call_count == 2


@pytest.mark.parametrize("orders,options,reason", [
    (True, {"environment": "live"}, "live_orders_not_acknowledged"),
    (True, {"environment": "live", "allow_live_orders": 1}, "flags_must_be_bool"),
    (False, LIVE, "live_orders_opt_in_without_live_orders"),
    (True, {"allow_live_orders": True}, "live_orders_opt_in_without_live_orders"),
    (False, {"allow_live_orders": True}, "live_orders_opt_in_without_live_orders"),
])
def test_live_orders_need_an_exact_declaration(orders, options, reason, https):
    error = failure(client, orders=orders, **options)
    assert (type(error), error.reason) == (kt.InvalidParameter, reason)
    with pytest.raises(kt.InvalidParameter, match="orders_require_account_access"):
        client(account=False, **LIVE)
    https.assert_not_called()


@pytest.mark.parametrize("method", ["fetch_open_orders", "fetch_fills"])
def test_live_order_lookups_use_the_live_server(method, https):
    api_id, field, row = (("ka10075", "oso", OPEN) if method == "fetch_open_orders"
                          else ("ka10076", "cntr", FILL))
    https.side_effect = [token(), reply({**OK, field: [row]}, api_id)]
    result, = getattr(client(environment="live", orders=False), method)()
    assert result.environment == "live"
    assert {call.args[0] for call in https.call_args_list} == {"api.kiwoom.com"}


def test_engines_pass_the_live_declaration_on(https):
    options = dict(credentials=kt.Credentials(KEY, SECRET), allow_network=True,
                   accept_unverified=True, allow_account=True, allow_orders=True)
    with BrokerEngine(environment="live") as engine:
        with pytest.raises(kt.InvalidParameter, match="live_orders_not_acknowledged"):
            engine.add_broker("kiwoom", **options)
        assert engine.brokers == ()
        engine.add_broker("kiwoom", allow_live_orders=True, **options)

    async def register():
        async with AsyncBrokerEngine(environment="live") as engine:
            with pytest.raises(kt.InvalidParameter, match="live_orders_not_acknowledged"):
                engine.add_broker("kiwoom", **options)
            engine.add_broker("kiwoom", allow_live_orders=True, **options)

    asyncio.run(register())
    https.assert_not_called()


@pytest.mark.parametrize("change", [
    {"origin": "https://api.kiwoom.com"}, {"environment": "live"}, {"path": "/api/dostk/acnt"},
    {"action": "sell"}, {"quantity": 2}, {"price": 901}, {"symbol": "000660"},
    {"order_type": "market"}, {"order_id": "0000024"}, {"json_body": "{}"},
    {"public_headers": (("api-id", "kt10001"),)}, {"query": (("x", "1"),)},
])
def test_transport_rebuilds_every_order(change, https):
    provider, cache = InMemoryCredentialProvider(), InMemoryTokenCache()
    identity = CredentialIdentity("kiwoom", "paper", "test")
    pair = provider.put(identity, CredentialPair(KEY, SECRET))
    cache.put(provider, pair, access_token="SYNTHETIC_TOKEN", expires_at_ms=200, now_ms=1)
    plan = plan_order("kiwoom", "paper", "buy", CODE, quantity=1, price=900, order_type="limit")
    assert transport.build_quote_request(plan, identity, provider, cache, now_ms=2).source == plan
    with pytest.raises(transport.TransportError) as caught:
        transport.build_quote_request(replace(plan, **change), identity, provider, cache, now_ms=2)
    assert caught.value.kind is transport.TransportFailure.INVALID_REQUEST
    https.assert_not_called()


def test_an_order_can_follow_a_read_but_not_another_order(https):
    https.side_effect = [token(), reply({**OK, "oso": []}, "ka10075"), reply(ACCEPTED, "kt10000")]
    session = client(rate_limit=True)
    session.fetch_open_orders()
    send(session, "buy")
    error = failure(send, session, "buy")
    assert (type(error), error.reason, error.stage, error.delivery) == (
        kt.RateLimitExceeded, "local_rate_limit", "order", DELIVERY.NOT_SENT)
    assert https.call_count == 3


# --- open orders and fills


def test_open_orders_keep_rows_and_hide_the_account(https):
    https.side_effect = [token(), conn := reply({**OK, "oso": [OPEN]}, "ka10075")]
    row, = client().fetch_open_orders()
    assert row == OpenOrder("kiwoom", "paper", "0000069", None, "0101N0", "0101N0", "가상전자",
                            "buy", "+매수", "보통", "접수", 5, 3, Decimal(900), "154113")
    assert sent(conn) == (("POST", "/api/dostk/acnt"), "ka10075",
                          {"all_stk_tp": "0", "trde_tp": "0", "stk_cd": "", "stex_tp": "1"})
    values = [getattr(row, name) for name in OpenOrder.__slots__]
    assert ACCOUNT not in values
    assert repr(row) == object.__repr__(row)  # Type and address only.


def test_fills_keep_rows_and_the_symbol_filter(https):
    https.side_effect = [token(), conn := reply({**OK, "cntr": [FILL, FILL]}, "ka10076")]
    rows = client().fetch_fills(CODE)
    assert rows == (Fill(
        "kiwoom", "paper", "0000037", "0000024", "A005930", CODE, "가상전자", "sell", "-매도",
        "시장가", "체결", Decimal(910), 1, 2, 1, Decimal(310), None, "153815"),) * 2
    assert sent(conn)[2] == {"stk_cd": CODE, "qry_tp": "1", "sell_tp": "0", "ord_no": "",
                             "stex_tp": "1"}
    assert repr(rows[0]) == object.__repr__(rows[0])


@pytest.mark.parametrize("label,side", [
    ("매수", "buy"), ("-매도", "sell"), ("+매수정정", "buy"), ("-매도정정", "sell"),
    ("매수정정", "buy"), ("+매수취소", None), ("-매도취소", None), ("매수정정취소", None), ("", None),
    ("+-매수", None), ("--매도", None), ("+", None)])
def test_only_known_side_labels_are_classified(label, side, https):
    https.side_effect = [token(), reply({**OK, "oso": [{**OPEN, "io_tp_nm": label}]}, "ka10075")]
    row, = client().fetch_open_orders()
    assert (row.side, row.side_label) == (side, label or None)


@pytest.mark.parametrize("method,field,api_id,row", [
    ("fetch_open_orders", "oso", "ka10075", OPEN), ("fetch_fills", "cntr", "ka10076", FILL)])
def test_order_lookups_fail_without_part_of_a_list(method, field, api_id, row, https):
    for bad in ({**row, "ord_no": "0000000"}, {**row, "ord_no": "x"}, {**row, "ord_no": None},
                {**row, "stk_cd": ""}, {**row, "oso_qty" if field == "oso" else "cntr_qty": ""},
                {**row, "orig_ord_no": "1" * 21}, [], None):
        https.side_effect = [token(), reply({**OK, field: [row, bad]}, api_id)]
        error = failure(getattr(client(), method))
        assert type(error) is kt.ResponseSchemaError and error.detail
    https.side_effect = [token(), reply({**OK, field: [row]}, api_id, flag="Y", key="NEXT")]
    assert type(failure(getattr(client(), method))) is kt.IncompleteAccountData
    https.side_effect = [token(), reply(OK, api_id)]
    assert failure(getattr(client(), method)).detail == f"{field}: MissingField"
    https.side_effect = [token(), reply({**OK, field: []}, api_id)]
    assert getattr(client(), method)() == ()
    https.reset_mock()
    assert type(failure(getattr(client(), method), "A005930")) is kt.InvalidSymbol
    assert failure(getattr(client(account=False, orders=False), method)).reason == (
        "account_access_not_enabled")
    https.assert_not_called()


# --- minute bars, listings, symbols


def test_minutes_are_sorted_and_otherwise_untouched(https):
    late = {**BAR, "cntr_tm": "20261222195500", "trde_qty": ""}
    data = {**OK, "stk_cd": CODE, "stk_min_pole_chart_qry": [late, BAR]}
    https.side_effect = [token(), conn := reply(data, "ka10080", flag="Y", key="NEXT")]
    bars = client().fetch_minute_ohlcv(CODE, 5, until_date="2026-12-22")
    first = MinuteCandle(CODE, "KRX", "kiwoom", 5, 1797897900000, Decimal(100), Decimal(110),
                         Decimal(90), Decimal(105), 7, "adjusted")
    assert bars == (first, replace(first, timestamp=1797936900000, volume=None))
    assert sent(conn) == (("POST", "/api/dostk/chart"), "ka10080", {
        "stk_cd": CODE, "tic_scope": "5", "upd_stkpc_tp": "1", "base_dt": "20261222"})
    https.side_effect = [token(), conn := reply(data, "ka10080")]
    assert client("kiwoom", "live", account=False, orders=False).fetch_minute_ohlcv(
        CODE, 60, limit=1) == (replace(bars[1], minutes=60),)
    assert "base_dt" not in sent(conn)[2]


def test_until_date_never_returns_a_later_bar(https):
    times = ("20261222090000", "20261219000000", "20261218235900", "20261218090000")
    data = {**OK, "stk_cd": CODE,
            "stk_min_pole_chart_qry": [{**BAR, "cntr_tm": time} for time in times]}
    https.side_effect = [token(), reply(data, "ka10080")]
    bar, = client().fetch_minute_ohlcv(CODE, until_date="2026-12-18", limit=1)
    assert bar.timestamp == 1797605940000
    https.side_effect = [token(), reply(data, "ka10080")]
    assert client().fetch_minute_ohlcv(CODE, until_date="2026-12-17") == ()
    https.side_effect = [token(), reply(data, "ka10080")]
    assert len(client().fetch_minute_ohlcv(CODE, until_date="9999-12-31")) == 4


@pytest.mark.parametrize("method,field,api_id,row", [
    ("fetch_open_orders", "oso", "ka10075", OPEN), ("fetch_fills", "cntr", "ka10076", FILL)])
def test_a_filtered_page_with_another_symbol_is_refused(method, field, api_id, row, https):
    for code in ("A000660", "0101N0", "ODD_CODE"):
        rows = [{**row, "stk_cd": "A005930"}, {**row, "stk_cd": code}]
        https.side_effect = [token(), reply({**OK, field: rows}, api_id)]
        assert failure(getattr(client(), method), CODE).detail == "stk_cd: SymbolMismatch"
        https.side_effect = [token(), reply({**OK, field: rows}, api_id)]
        assert len(getattr(client(), method)()) == 2


@pytest.mark.parametrize("change", [
    {"cntr_tm": "20261322090500"}, {"cntr_tm": "202612220905"}, {"cntr_tm": None}, {"cur_prc": ""},
    {"open_pric": "x"}, {"trde_qty": "1.5"}])
def test_one_bad_bar_rejects_the_page(change, https):
    https.side_effect = [token(), reply(
        {**OK, "stk_cd": CODE, "stk_min_pole_chart_qry": [BAR, {**BAR, **change}]}, "ka10080")]
    assert type(failure(client().fetch_minute_ohlcv, CODE)) is kt.ResponseSchemaError


def test_minutes_of_another_symbol_are_refused(https):
    https.side_effect = [token(), reply(
        {**OK, "stk_cd": "000660", "stk_min_pole_chart_qry": [BAR]}, "ka10080")]
    assert type(failure(client().fetch_minute_ohlcv, CODE)) is kt.ResponseSchemaError


@pytest.mark.parametrize("args,kwargs", [
    ((2,), {}), ((True,), {}), (("5",), {}), ((5,), {"limit": 0}), ((5,), {"limit": 901}),
    ((5,), {"limit": True}), ((5,), {"until_date": "20261222"}), ((5,), {"until_date": 20261222}),
    ((5,), {"until_date": "2026-02-30"})])
def test_invalid_minute_options_send_nothing(args, kwargs, https):
    assert failure(client().fetch_minute_ohlcv, CODE, *args, **kwargs).reason == (
        "invalid_minute_options")
    assert failure(client("ls", "live", account=False, orders=False).fetch_minute_ohlcv,
                   CODE).reason == "minute_route_not_enabled"
    https.assert_not_called()


@pytest.mark.parametrize("market,code", [("KOSPI", "0"), ("KOSDAQ", "10")])
def test_listings_leave_unreported_facts_empty(market, code, https):
    plain = {**LISTED, "code": "005930", "marketCode": "0", "marketName": "거래소", "auditInfo": ""}
    https.side_effect = [token(), conn := reply({**OK, "list": [LISTED, plain]}, "ka10099")]
    session = client()
    rows = session.load_markets(market=market)
    assert rows == (
        Market("kiwoom", market, "005930", "가상상장지수", None, None, None, "거래소", None),
        Market("kiwoom", market, "0101N0", "가상상장지수", "ETF", None, None, "ETF", "정상"))
    assert sent(conn) == (("POST", "/api/dostk/stkinfo"), "ka10099", {"mrkt_tp": code})
    assert session.load_markets(market=market) is rows


@pytest.mark.parametrize("data,options,cls", [
    ({**OK, "list": [LISTED, LISTED]}, {}, kt.ResponseSchemaError),
    ({**OK, "list": [{**LISTED, "code": "A005930"}]}, {}, kt.ResponseSchemaError),
    ({**OK, "list": [{**LISTED, "name": ""}]}, {}, kt.ResponseSchemaError),
    ({**OK, "list": [{**LISTED, "marketName": 8}]}, {}, kt.ResponseSchemaError),
    ({**OK, "list": [None]}, {}, kt.ResponseSchemaError), (OK, {}, kt.ResponseSchemaError),
    ({**OK, "list": [LISTED]}, {"flag": "Y", "key": "NEXT"}, kt.IncompleteMarketData),
    ({**OK, "list": [LISTED]}, {"api_id": "ka10001"}, kt.ResponseSchemaError)])
def test_a_doubtful_listing_is_refused(data, options, cls, https):
    https.side_effect = [token(), reply(data, **{"api_id": "ka10099", **options})]
    assert type(failure(client().load_markets, market="KOSPI")) is cls


def test_letter_codes_reach_every_quote_method(https):
    pytest.importorskip("_ktradelink_native")
    bars = {**page("20261030", "20261102", "20261103"), "stk_cd": "0101N0"}
    https.side_effect = [
        token(), reply({**QUOTE_BODIES["kiwoom"], "stk_cd": "0101N0"}, "ka10001"),
        reply(payload("kiwoom"), "ka10004"), reply(bars, "ka11081")]
    session = client()
    assert session.fetch_ticker("0101N0").symbol == "0101N0"
    assert session.fetch_order_book("0101N0").symbol == "0101N0"
    assert {bar.symbol for bar in session.fetch_ohlcv(**{**QUERY, "symbol": "0101N0"})} == {"0101N0"}


def test_listings_fit_the_offline_catalog(https):
    https.side_effect = [token(), reply({**OK, "list": [LISTED]}, "ka10099")]
    catalog = MarketCatalog.from_markets(client().load_markets(market="KOSPI"), environment="paper")
    assert [row.broker for row in catalog.find("0101N0")] == ["kiwoom"]


def test_only_kiwoom_listings_may_omit_facts():
    for change in ({"security_type": None}, {"isin": None}, {"is_common_share": None}):
        fields = dict(broker="toss", market="KOSPI", symbol=CODE, name="x", security_type="STOCK",
                      is_common_share=True, isin="KR0000000000")
        Market(**fields)
        with pytest.raises((ValueError, TypeError, kt.KTradeLinkError)):
            Market(**{**fields, **change})


# --- engines


def options():
    return dict(credentials=kt.Credentials(KEY, SECRET), allow_network=True,
                accept_unverified=True, allow_account=True, allow_orders=True)


CALLS = (
    ("fetch_minute_ohlcv", (CODE, 5), {}, "ka10080",
     {**OK, "stk_cd": CODE, "stk_min_pole_chart_qry": [BAR]}),
    ("load_markets", (), {"market": "KOSPI"}, "ka10099", {**OK, "list": [LISTED]}),
    ("fetch_open_orders", (), {}, "ka10075", {**OK, "oso": [OPEN]}),
    ("fetch_fills", (CODE,), {}, "ka10076", {**OK, "cntr": [FILL]}),
    *((*ORDERS[action][:4], CHANGED) for action in ACTIONS),
)


def test_sync_and_async_engines_agree(https, monkeypatch):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("bundle-test", 0))

    def replies():
        return [token(), *(reply(data, api_id) for *_, api_id, data in CALLS)]

    https.side_effect = replies()
    with BrokerEngine(environment="paper") as engine:
        engine.add_broker("kiwoom", **options())
        expected = [getattr(engine, name)("kiwoom", *args, **kwargs)
                    for name, args, kwargs, *_ in CALLS]

    async def run():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", **options())
            return [await getattr(engine, name)("kiwoom", *args, **kwargs)
                    for name, args, kwargs, *_ in CALLS]

    https.side_effect = replies()
    assert asyncio.run(run()) == expected and all(expected)


@pytest.mark.parametrize("answer,cls,detail", [
    ({"return_code": 20, "return_msg": "(RC4058:x)"}, kt.BrokerRejected, "return_code: 20 RC4058"),
    (OK, UNKNOWN, "ord_no: MissingField"), (TimeoutError(), UNKNOWN, None)])
def test_async_orders_keep_the_outcome(answer, cls, detail, https):
    conn = reply(OK if isinstance(answer, Exception) else answer, "kt10000")
    if isinstance(answer, Exception):
        conn.getresponse.side_effect = answer
    https.side_effect = [token(), conn]

    async def run():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", **options())
            method, args, kwargs, *_ = ORDERS["buy"]
            await getattr(engine, method)("kiwoom", *args, **kwargs)

    error = failure(asyncio.run, run())
    assert (type(error), error.stage, error.detail) == (cls, "order", detail)
    conn.request.assert_called_once()


def test_async_account_refusals_keep_their_codes(https):
    https.side_effect = [token(), reply(
        {"return_code": 20, "return_msg": f"[2000](RC4058:{MESSAGE})"}, "kt00001")]

    async def run():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", **options())
            await engine.fetch_balance("kiwoom")

    assert failure(asyncio.run, run()).detail == "return_code: 20 [2000] RC4058"


def test_an_async_worker_fault_is_an_unknown_order(monkeypatch):
    async def run():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", **options())
            monkeypatch.setattr(BrokerEngine, "create_order", Mock(side_effect=OSError(SECRET)))
            await engine.create_order("kiwoom", CODE, "buy", 1, order_type="market")

    error = failure(asyncio.run, run())
    assert (type(error), error.reason, error.delivery) == (
        UNKNOWN, "async_read_failed", DELIVERY.UNKNOWN)
