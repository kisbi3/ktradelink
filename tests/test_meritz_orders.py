"""ADR 0048. Meritz limit orders. Synthetic values, every connection is a mock."""

import asyncio
import json
from dataclasses import replace
from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink._order import plan_order
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.diagnostics import diagnose
from ktradelink.engine import BrokerEngine
from ktradelink.models import OrderReceipt
from tests.test_meritz_client import DEVICE, MESSAGE, TOKEN, credentials
from tests.test_meritz_history import USA
from tests.test_meritz_reads import answer, client, fails, replies
from tests.test_meritz_wire import setup_wire
from tests.test_public_fetch_ticker import body, connection, serve

NO = "1234567"
BUY = dict(order_type="limit", price=50_000)
LIVE = dict(allow_orders=True, allow_live_orders=True)
KRX = "/trading/v1/orders/"
US = "/trading/v1/overseas/orders/"
NEW = {"oder_cls_code": "01", "oder_cond_cls_code": "0", "orgl_oder_no": 0, "whol_rctf_cncl_yn": "N",
       "warn_cnfr_yn": "N", "exch_kind_code": "01"}
OPEN = {**USA, "oder_no": 1234567, "ovrs_stck_symb_iscd": "KO"}
ORDERS = {
    "buy": (("create_order", "005930", "buy", 1), BUY, KRX + "buy",
            {"iscd": "A005930", "oder_unpr": 50000, "odqt": 1, **NEW}),
    "sell": (("create_order", "005930", "sell", 2), {"order_type": "limit", "price": Decimal(90000)},
             KRX + "sell", {"iscd": "A005930", "oder_unpr": 90000, "odqt": 2, **NEW}),
    "amend": (("amend_order", NO, "005930", 1), {"price": 51_000}, KRX + "modify",
              {"iscd": "A005930", "oder_unpr": 51000, "odqt": 1, **NEW, "orgl_oder_no": 1234567}),
    "cancel": (("cancel_order", NO, "005930", 1), {}, KRX + "cancel",
               {"iscd": "A005930", "odqt": 1, **NEW, "orgl_oder_no": 1234567}),
    "cancel_all": (("cancel_order", NO, "005930"), {}, KRX + "cancel",
                   {"iscd": "A005930", **NEW, "orgl_oder_no": 1234567, "whol_rctf_cncl_yn": "Y"}),
    "us_buy": (("create_order", "KO", "buy", 1), {"order_type": "limit", "price": Decimal("50.25"),
                                                 "venue": "NYSE"}, US + "buy",
               {"ovrs_stck_symb_iscd": "KO", "ovrs_exch_vndr_idno": "0321", "oder_cls_code": "01", "odqt": 1,
                "oder_cond_cls_code": "0", "ovrs_stck_oder_prc": "50.25", "warn_cnfr_yn": "N"}),
}


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("meritz-test", 0))


def accepted(number=7654321, warning="0", code="0001", **data):
    return {"data": {"oder_no": number, "warn_cls_code": warning, "warn_msg": MESSAGE, **data},
            "rsp_cd": code, "rsp_msg": MESSAGE, "tr_cont": "0"}


def send(kind, session=None, call=lambda f, *a, **k: f(*a, **k)):
    (method, *args), options, *_ = ORDERS[kind]
    return call(getattr(session or client(**LIVE), method), *args, **options)


def written(conn):
    conn.request.assert_called_once()
    method, path = conn.request.call_args.args
    options = conn.request.call_args.kwargs
    assert method == "POST" and options["headers"]["mac_address"] == DEVICE
    return path, json.loads(options["body"])


@pytest.mark.parametrize("kind", ORDERS)
def test_each_order_is_written_once_exactly_as_published(kind, monkeypatch):
    factory, (order,) = replies(monkeypatch, accepted())
    receipt = send(kind)
    assert written(order) == ORDERS[kind][2:]
    action = {"cancel_all": "cancel", "us_buy": "buy"}.get(kind, kind)
    us = kind == "us_buy"
    assert receipt == OrderReceipt("meritz", "live", action, "KO" if us else "005930", "7654321", None,
                                   "NYSE" if us else "KRX")
    assert factory.call_count == 2  # the token and the order


@pytest.mark.parametrize("method,options,leaf,extra", [
    ("amend_order", {"price": Decimal("51.5")}, "modify",
     {"oder_cond_cls_code": "0", "ovrs_stck_oder_prc": "51.5"}),
    ("cancel_order", {}, "cancel", {}),
])
@pytest.mark.parametrize("venue", ["US", "NYSE"])
def test_a_us_change_takes_count_and_date_from_the_open_list(method, options, leaf, extra, venue, monkeypatch):
    other = {**OPEN, "oder_no": 99, "ncnt_qty": 9}
    _, (listed, order) = replies(monkeypatch, answer([other, OPEN], "5766"), accepted())
    receipt = getattr(client(**LIVE), method)(NO, "KO", venue=venue, **options)
    assert listed.request.call_args.args[0] == "GET"
    assert written(order) == (US + leaf, {"oder_date": "20261222", "orgl_oder_no": 1234567,
                                          "oder_cls_code": "01", "odqt": 2, "warn_cnfr_yn": "N", **extra})
    assert (receipt.order_id, receipt.symbol, receipt.venue) == ("7654321", "KO", venue)


@pytest.mark.parametrize("rows", [
    [], [{**OPEN, "oder_no": 5}], [OPEN, OPEN], [{**OPEN, "ovrs_stck_symb_iscd": "AAPL"}],
    [{**OPEN, "ncnt_qty": 0}], [{**OPEN, "ncnt_qty": 10**12}], [{**OPEN, "oder_date": ""}],
    [{**OPEN, "oder_date": "2026-12-22"}], [{**OPEN, "oder_date": "19991222"}],
])
@pytest.mark.parametrize("engine_type", [None, BrokerEngine, AsyncBrokerEngine])
def test_a_us_change_of_an_unlisted_order_writes_nothing(rows, engine_type, monkeypatch):
    factory, _ = replies(monkeypatch, answer(rows, "5766"))
    options = dict(credentials=credentials(), allow_network=True, accept_unverified=True,
                   allow_account=True, **LIVE)

    async def run():
        async with AsyncBrokerEngine(environment="live") as engine:
            engine.add_broker("meritz", **options)
            await engine.cancel_order("meritz", NO, "KO", venue="US")

    if engine_type is None:
        error = fails(client(**LIVE).cancel_order, NO, "KO", venue="US")
    elif engine_type is AsyncBrokerEngine:
        error = fails(lambda: asyncio.run(run()))
    else:
        with BrokerEngine(environment="live") as engine:
            engine.add_broker("meritz", **options)
            error = fails(engine.cancel_order, "meritz", NO, "KO", venue="US")
    assert (type(error), error.reason, error.stage, error.delivery) == (
        kt.InvalidParameter, "order_not_in_open_list", "order", kt.DeliveryState.NOT_SENT)
    assert diagnose(error).code == "order_not_in_open_list"
    assert factory.call_count == 2


def test_a_failed_lookup_says_that_no_order_was_sent(monkeypatch):
    factory, _ = replies(monkeypatch, answer([OPEN], "5762", tr_cont="1", tr_cont_key="x"))
    error = fails(client(**LIVE).cancel_order, NO, "KO", venue="US")
    assert (type(error), error.stage, error.delivery) == (
        kt.IncompleteAccountData, "order", kt.DeliveryState.NOT_SENT)
    assert factory.call_count == 2


def test_us_venue_finds_the_exchange_first(monkeypatch):
    monkeypatch.setattr("ktradelink._public_client.sleep", lambda seconds: None)
    _, conns = replies(monkeypatch, answer({"iscd": "", "prpr": "0.0000"}), answer({"iscd": "KO", "prpr": "93.0"}),
                       accepted())
    receipt = client(**LIVE).create_order("KO", "sell", 1, order_type="limit", price=200, venue="US")
    path, sent = written(conns[-1])
    assert (path, sent["ovrs_exch_vndr_idno"], sent["ovrs_stck_oder_prc"]) == (US + "sell", "0321", "200")
    assert receipt.venue == "NYSE"


@pytest.mark.parametrize("kind", ["buy", "cancel_all", "us_buy"])
@pytest.mark.parametrize("code", ["1", "2", "8", "a", "h"])
@pytest.mark.parametrize("number", [0, None])
def test_a_warning_means_not_accepted_and_is_never_confirmed(kind, code, number, monkeypatch):
    factory, (order,) = replies(monkeypatch, accepted(number, code))
    error = send(kind, call=fails)
    assert (type(error), error.reason, error.detail) == (
        kt.BrokerRejected, "order_held_by_warning", f"warn_cls_code: {code}")
    assert (error.stage, error.delivery) == ("order", kt.DeliveryState.RESPONSE_RECEIVED)
    assert MESSAGE not in str(error) and written(order)[1]["warn_cnfr_yn"] == "N"
    assert factory.call_count == 2


UNCLEAR = [
    accepted(warning="1"), accepted(warning=""), accepted(warning=None), accepted(warning=0),
    accepted(0, "z"), accepted(0), accepted(None), accepted("7654321"), accepted(True), accepted(-1),
    accepted(10**11), accepted(1.5), accepted(False, "1"),
    accepted(code="0000"), accepted(code="0001\0"), accepted(code="9999"), accepted(code=1),
    {"rsp_cd": "0001", "rsp_msg": MESSAGE}, {"data": [], "rsp_cd": "0001"}, {"rsp_cd": "3180", "rsp_msg": MESSAGE}, {}, [],
]


@pytest.mark.parametrize("payload", UNCLEAR)
def test_any_other_answer_leaves_the_outcome_unknown(payload, monkeypatch):
    factory, _ = replies(monkeypatch, payload)
    error = send("buy", call=fails)
    assert type(error) is kt.OrderOutcomeUnknown and error.stage == "order"
    assert MESSAGE not in str(error) and factory.call_count == 2


@pytest.mark.parametrize("status,payload,detail", [
    (500, {"rsp_cd": "3180", "rsp_msg": MESSAGE}, "rsp_cd: 3180"),
    (500, {"rsp_cd": "EGW00201", "rsp_msg": MESSAGE}, "rsp_cd: EGW00201"),
    (500, {"rsp_cd": "EGW00123", "rsp_msg": MESSAGE}, "rsp_cd: EGW00123"),
    (502, {}, None), (403, {"rsp_cd": "IGW50007", "rsp_msg": MESSAGE}, "rsp_cd: IGW50007"), (302, {}, None),
])
def test_an_http_error_never_proves_a_refusal(status, payload, detail, monkeypatch):
    order = connection(status=status, data=body(payload))
    factory = serve(monkeypatch, connection(data=body(TOKEN)), order)
    error = send("buy", call=fails)
    assert (type(error), error.detail) == (kt.OrderOutcomeUnknown, detail)
    assert MESSAGE not in str(error) and factory.call_count == 2


def test_a_lost_answer_is_unknown_and_not_repeated(monkeypatch):
    order = connection()
    order.getresponse.side_effect = TimeoutError()
    factory = serve(monkeypatch, connection(data=body(TOKEN)), order)
    assert type(send("us_buy", call=fails)) is kt.OrderOutcomeUnknown
    order.request.assert_called_once()
    assert factory.call_count == 2


def test_orders_need_all_three_opt_ins(monkeypatch):
    factory = serve(monkeypatch)
    for options, reason in (({"allow_orders": True}, "live_orders_not_acknowledged"),
                            ({"allow_live_orders": True}, "live_orders_opt_in_without_live_orders"),
                            ({**LIVE, "allow_account": False}, "orders_require_account_access")):
        assert fails(client, **options).reason == reason
    for kind in ORDERS:
        assert send(kind, client(), fails).reason == "order_access_not_enabled"
        assert type(send(kind, client(**LIVE, allow_network=False), fails)) is kt.NetworkDisabled
    factory.assert_not_called()


@pytest.mark.parametrize("method,args,options,reason", [
    ("create_order", ("005930", "buy", 1), {"order_type": "market"}, "meritz_orders_are_limit_only"),
    ("create_order", ("KO", "buy", 1), {"order_type": "market", "venue": "US"}, "us_orders_are_limit_only"),
    ("create_order", ("005930", "buy", 0), BUY, "explicit_share_count_required"),
    ("create_order", ("005930", "buy", None), BUY, "explicit_share_count_required"),
    ("create_order", ("KO", "buy", Decimal("0.5")), {**BUY, "venue": "US"}, "explicit_share_count_required"),
    ("create_order", ("005930", "buy", 1), {"order_type": "limit", "price": 0}, "positive_whole_won_price_required"),
    ("create_order", ("005930", "buy", 1), {"order_type": "limit", "price": Decimal("1E+999999999999")},
     "positive_whole_won_price_required"),
    ("create_order", ("KO", "buy", 1), {"order_type": "limit", "price": 1.5, "venue": "US"},
     "positive_dollar_price_required"),
    ("amend_order", (NO, "005930"), {"price": 1}, "explicit_share_count_required"),
    ("amend_order", (NO, "KO", 1), {"price": 1, "venue": "US"}, "us_order_change_takes_no_share_count"),
    *(("cancel_order", (number, "005930"), {}, "invalid_order_id")
      for number in ("0", "01", "1" * 12, 1234567, None, "12a")),
    ("cancel_order", ("0", "KO"), {"venue": "US"}, "invalid_order_id"),
])
def test_a_wrong_argument_sends_nothing(method, args, options, reason, monkeypatch):
    factory = serve(monkeypatch)
    assert fails(getattr(client(**LIVE), method), *args, **options).reason == reason
    factory.assert_not_called()


PLANS = {
    "krx": lambda: plan_order("meritz", "live", "buy", "005930", quantity=1, price=50000, order_type="limit"),
    "us": lambda: plan_order("meritz", "live", "cancel", "KO", quantity=1, order_id=NO, venue="US",
                             day="20261222"),
}


@pytest.mark.parametrize("kind", PLANS)
@pytest.mark.parametrize("change", [
    {"path": KRX + "sell"}, {"path": "/trading/v1/credit-orders/buy"}, {"path": "/trading/v1/reserved-orders/buy"},
    {"method": "GET"}, {"json_body": "{}"}, {"quantity": 2}, {"origin": "https://api.kiwoom.com"},
    {"environment": "paper"}, {"day": "20261221"},
])
def test_transport_rebuilds_and_compares_every_order(kind, change):
    identity, provider, cache = setup_wire()
    cache.put(provider, provider.load(identity), access_token="TEST", expires_at_ms=200, now_ms=1)
    plan = PLANS[kind]()
    assert wire.build_quote_request(plan, identity, provider, cache, now_ms=10).method == "POST"
    with pytest.raises(wire.TransportError):
        wire.build_quote_request(replace(plan, **change), identity, provider, cache, now_ms=10)


@pytest.mark.parametrize("options", [
    {"environment": "paper"}, {"order_type": "market", "price": None}, {"venue": "US"}, {"venue": "NXT"},
    {"day": "20261222"}, {"order_id": NO}, {"quantity": True}, {"quantity": None}, {"price": None},
    {"action": "cancel"}, {"action": "cancel", "order_type": None, "price": None},
    {"action": "amend", "order_type": None, "order_id": NO, "venue": "NYSE"},
    {"action": "short"},
])
def test_the_planner_refuses_anything_else(options):
    base = dict(environment="live", action="buy", quantity=1, price=50000, order_type="limit") | options
    with pytest.raises(ValueError):
        plan_order("meritz", base.pop("environment"), base.pop("action"), "005930", **base)


def test_both_engines_send_one_order(monkeypatch):
    options = dict(credentials=credentials(), allow_network=True, accept_unverified=True, allow_account=True, **LIVE)
    replies(monkeypatch, accepted())
    with BrokerEngine(environment="live") as engine:
        engine.add_broker("meritz", **options)
        assert engine.create_order("meritz", "005930", "buy", 1, **BUY).order_id == "7654321"
    replies(monkeypatch, accepted())

    async def run():
        async with AsyncBrokerEngine(environment="live") as engine:
            engine.add_broker("meritz", **options)
            return await engine.cancel_order("meritz", NO, "005930")
    assert asyncio.run(run()).action == "cancel"
