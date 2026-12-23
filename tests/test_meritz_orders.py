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
from ktradelink.diagnostics import diagnose, recovery_hint
from ktradelink.engine import BrokerEngine
from ktradelink.models import OrderReceipt
from tests.test_meritz_client import DEVICE, MESSAGE, TOKEN, credentials
from tests.test_meritz_history import KRX as KRX_ROW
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
# A cancel leaves the order type out: it would have to be that of the original.
CANCEL = {key: value for key, value in NEW.items() if key != "oder_cls_code"} | {"orgl_oder_no": 1234567}
OPEN = {**USA, "oder_no": 1234567, "iscd": "KO.N", "ovrs_stck_symb_iscd": "KO", "ovrs_exch_vndr_idno": "0321"}
ORDERS = {
    "buy": (("create_order", "005930", "buy", 1), BUY, KRX + "buy",
            {"iscd": "A005930", "oder_unpr": 50000, "odqt": 1, **NEW}),
    "sell": (("create_order", "005930", "sell", 2), {"order_type": "limit", "price": Decimal(90000)},
             KRX + "sell", {"iscd": "A005930", "oder_unpr": 90000, "odqt": 2, **NEW}),
    "amend": (("amend_order", NO, "005930", 1), {"price": 51_000}, KRX + "modify",
              {"iscd": "A005930", "oder_unpr": 51000, "odqt": 1, **NEW, "orgl_oder_no": 1234567}),
    "cancel": (("cancel_order", NO, "005930", 1), {}, KRX + "cancel",
               {"iscd": "A005930", "odqt": 1, **CANCEL}),
    "cancel_all": (("cancel_order", NO, "005930"), {}, KRX + "cancel",
                   {"iscd": "A005930", **CANCEL, "whol_rctf_cncl_yn": "Y"}),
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


@pytest.mark.parametrize("kind,code", [
    *((kind, code) for kind in ("buy", "cancel_all") for code in "123456789abcdefgh"),
    *(("us_buy", code) for code in "123"),
])
@pytest.mark.parametrize("number", [0, None])
def test_a_warning_means_not_accepted_and_is_never_confirmed(kind, code, number, monkeypatch):
    factory, (order,) = replies(monkeypatch, accepted(number, code))
    error = send(kind, call=fails)
    assert (type(error), error.reason, error.detail) == (
        kt.BrokerRejected, "order_held_by_warning", f"warn_cls_code: {code}")
    assert (error.stage, error.delivery) == ("order", kt.DeliveryState.RESPONSE_RECEIVED)
    assert MESSAGE not in str(error) and written(order)[1]["warn_cnfr_yn"] == "N"
    assert factory.call_count == 2


US_CHANGES = {"amend": ("amend_order", {"price": Decimal("51.5")}), "cancel": ("cancel_order", {})}


def on_engine(engine_type, method, *args, **options):
    """Call one order method on an engine, or on the client for ``None``."""
    return in_session(engine_type, (method, args, options))[0]


def in_session(engine_type, *calls):
    """Make several calls on one engine, or on one client for ``None``."""
    opened = dict(credentials=credentials(), allow_network=True, accept_unverified=True,
                  allow_account=True, **LIVE)

    async def run():
        async with AsyncBrokerEngine(environment="live") as engine:
            engine.add_broker("meritz", **opened)
            return [await getattr(engine, method)("meritz", *args, **options) for method, args, options in calls]

    if engine_type is None:
        session = client(**LIVE)
        return [getattr(session, method)(*args, **options) for method, args, options in calls]
    if engine_type is AsyncBrokerEngine:
        return asyncio.run(run())
    with BrokerEngine(environment="live") as engine:
        engine.add_broker("meritz", **opened)
        return [getattr(engine, method)("meritz", *args, **options) for method, args, options in calls]


@pytest.mark.parametrize("engine_type", [None, BrokerEngine, AsyncBrokerEngine])
@pytest.mark.parametrize("count", [None, 1])
@pytest.mark.parametrize("code,label,price", [
    ("01", "지정가", 71000), ("05", "시장가", 0), ("06", "조건부지정가", 71000), ("12", "최유리지정가", 0),
])
def test_a_krx_cancel_never_states_a_type_for_the_original(code, label, price, count, engine_type, monkeypatch):
    row = {**KRX_ROW, "odqt": 6, "total_cntg_qty": 0, "cntg_unpr": "0", "oder_unpr": price, "oder_cls_code": code}
    _, (_, order) = replies(monkeypatch, answer([row], "5766"), accepted())
    (listed,), receipt = in_session(
        engine_type, ("fetch_open_orders", (), {}),
        ("cancel_order", (NO, "005930") if count is None else (NO, "005930", count), {}))
    assert (listed.order_id, listed.symbol, listed.type_label) == (NO, "005930", label)
    path, sent = written(order)
    assert path == KRX + "cancel" and receipt.action == "cancel"
    assert sent == {"iscd": "A005930", **CANCEL, **({"whol_rctf_cncl_yn": "Y"} if count is None else {"odqt": 1})}


# What a listed row may not say when it is to be changed. None stands for a missing value.
# A new order without a fill. Its original, fill price and fill amount are explicit zeros.
FRESH = {**OPEN, "oder_rctf_cncl_cls_code": "0", "orgl_oder_no": 0, "odqt": 2, "cntg_qty": 0,
         "cntg_crnc_prc": "0", "cntg_camt": "0"}
REFUSED = {
    "oder_date": [None, "2026-12-22", "19991222", "20260230", "20261301"],
    "ovrs_stck_mrkt_tr_cls_code": [None, "02"],
    "ovrs_stck_symb_iscd": [None, "AAPL", "ko"],
    "iscd": ["PLTR.OQ", "KO", "KO.", "KO.!", "KO.n", "KO.NYS", "KO.OQ", "KO.AX", "KO.B.N", "KOb.N", ".N"],
    "ovrs_exch_vndr_idno": [None, "0000", "0104", "0537"],
    "aspr_type_code": [None, *"1456789AB", "0"],
    "oder_rctf_cncl_cls_code": [None, "2", "9"],
    "rctf_cncl_cls_code": [None, "3", "9"],
    "seln_byov_clcd": [None, "0", "2", "3"],
    "deal_cls_code": [None, *"02345678"],
    "orgl_oder_no": [None, 0, 1234567],
    "ovrs_stck_oder_prc": [None, "0", "0.0000", "-93.25"],
    "cncl_cnfr_qty": [None, -1, 1],
    "ovrs_stck_rfus_idnt_code": ["E1"],
    "ovrs_stck_rfus_reas": [MESSAGE],
    "loan_date": ["20261222"],
    "loan_srno": [None, "", 1, -1],
    "cntg_crnc_prc": [None, "", "0", "0.0000", "-93.3"],
    "cntg_camt": [None, "", "0", "0.0000", "-93.3"],
    "ovrs_stck_oder_stat_cls_code": [None, "1", "2", "3", "4", "9"],  # "4" with a fill
    "loan_dtl_type_code": [None, "", "0101"],
    "odqt": [None, 0, 1, 2, -3],
    "cntg_qty": [None, -1, 2, 3],
    "ncnt_qty": [None, 0, -1, 1, 3, 4, 10**12],
    "oder_able_qty": [None, 0, 1, 3],
}
ROWS = [
    [], [{**OPEN, "oder_no": 5}], [OPEN, OPEN], [OPEN, {**OPEN, "ovrs_stck_mrkt_tr_cls_code": "02"}],
    [{**OPEN, "ncnt_qty": 10**12, "oder_able_qty": 10**12, "odqt": 10**12 + 1}],
    *([{**OPEN, field: value}] for field, values in REFUSED.items() for value in values),
    *([{**FRESH, field: value}] for field, values in {
        "cntg_crnc_prc": [None, "", "93.30", "-1"], "cntg_camt": [None, "", "93.30", "-1"],
        "orgl_oder_no": [None, "", 7654320, 1234567], "loan_srno": [None, "", 1],
        "cntg_qty": [None, 1], "oder_rctf_cncl_cls_code": ["1"],
    }.items() for value in values),
    *([{key: value for key, value in FRESH.items() if key != field}]
      for field in ("cntg_crnc_prc", "cntg_camt", "orgl_oder_no", "loan_srno")),
    [{**OPEN, "oder_rctf_cncl_cls_code": "0"}],
    [{**OPEN, "loan_dtl_type_code": None, "loan_date": "20261222", "loan_srno": 1}],
    # A cancellation row stays one without a side.
    *([{**OPEN, "oder_rctf_cncl_cls_code": "2", "seln_byov_clcd": side}] for side in ("1", "", None)),
]


def refused_change(engine_type, change, row, symbol, venue, monkeypatch):
    factory, _ = replies(monkeypatch, answer(row, "5766"))
    method, options = US_CHANGES[change]
    error = fails(on_engine, engine_type, method, NO, symbol, venue=venue, **options)
    assert error.stage == "order" and error.delivery is kt.DeliveryState.NOT_SENT
    assert factory.call_count == 2  # the token and the list
    return error


@pytest.mark.parametrize("engine_type", [None, BrokerEngine, AsyncBrokerEngine])
@pytest.mark.parametrize("change", US_CHANGES)
@pytest.mark.parametrize("rows", ROWS)
def test_only_an_ordinary_open_limit_order_is_changed(rows, change, engine_type, monkeypatch):
    error = refused_change(engine_type, change, rows, "KO", "US", monkeypatch)
    if rows and rows[0].get("iscd") is None:
        assert type(error) is kt.ResponseSchemaError
    else:
        assert (type(error), error.reason) == (kt.InvalidParameter, "order_not_in_open_list")
        assert diagnose(error).code == "order_not_in_open_list"


@pytest.mark.parametrize("change", US_CHANGES)
@pytest.mark.parametrize("field", ["iscd", "oder_no", "odqt", "aspr_type_code", "loan_date", "loan_srno",
                                   "cntg_crnc_prc", "cntg_camt", "orgl_oder_no"])
@pytest.mark.parametrize("value", [True, [], 1.5])
def test_an_unreadable_row_changes_nothing(field, value, change, monkeypatch):
    refused_change(None, change, [{**OPEN, field: value}], "KO", "US", monkeypatch)


@pytest.mark.parametrize("engine_type", [None, BrokerEngine, AsyncBrokerEngine])
@pytest.mark.parametrize("change", US_CHANGES)
@pytest.mark.parametrize("number", [None, 0, "missing"])
@pytest.mark.parametrize("market", ["01", "02"])
@pytest.mark.parametrize("first", [True, False])
def test_a_row_without_a_number_leaves_the_order_unidentified(first, market, number, change, engine_type,
                                                              monkeypatch):
    other = {**OPEN, "oder_no": number, "ovrs_stck_mrkt_tr_cls_code": market}
    if number == "missing":
        del other["oder_no"]
    rows = [other, OPEN] if first else [OPEN, other]
    error = refused_change(engine_type, change, rows, "KO", "US", monkeypatch)
    assert type(error) is kt.ResponseSchemaError and error.detail == "oder_no: MissingField"


@pytest.mark.parametrize("engine_type", [None, BrokerEngine, AsyncBrokerEngine])
@pytest.mark.parametrize("change", US_CHANGES)
@pytest.mark.parametrize("code", ["0000", "5762", "5820", "5822", "0001", "", None])
def test_only_a_completed_lookup_names_an_order(code, change, engine_type, monkeypatch):
    factory, _ = replies(monkeypatch, answer([OPEN], code))
    method, options = US_CHANGES[change]
    error = fails(on_engine, engine_type, method, NO, "KO", venue="US", **options)
    assert (error.stage, error.delivery) == ("order", kt.DeliveryState.NOT_SENT)
    assert factory.call_count == 2


NASDAQ = {"iscd": "PLTR.OQ", "ovrs_stck_symb_iscd": "PLTR", "ovrs_exch_vndr_idno": "0537"}
BRK = {"iscd": "BRK.B.N", "ovrs_stck_symb_iscd": "BRK.B"}


@pytest.mark.parametrize("engine_type", [None, BrokerEngine, AsyncBrokerEngine])
@pytest.mark.parametrize("change", US_CHANGES)
@pytest.mark.parametrize("row,symbol,venue", [
    ({}, "KO", "NASDAQ"), ({}, "KO", "AMEX"), (NASDAQ, "PLTR", "NYSE"), (NASDAQ, "KO", "NASDAQ"),
    ({**NASDAQ, "ovrs_exch_vndr_idno": "0321"}, "PLTR", "NYSE"), ({**NASDAQ, "iscd": "PLTR.N"}, "PLTR", "NASDAQ"),
    ({**BRK, "iscd": "BRKa.N"}, "BRK.B", "US"), ({**BRK, "iscd": "BRK.N"}, "BRK.B", "US"),
    ({**BRK, "iscd": "BRKB.N"}, "BRK.B", "US"),
])
def test_a_us_change_never_names_another_listing(row, symbol, venue, change, engine_type, monkeypatch):
    error = refused_change(engine_type, change, [{**OPEN, **row}], symbol, venue, monkeypatch)
    assert (type(error), error.reason) == (kt.InvalidParameter, "order_not_in_open_list")


@pytest.mark.parametrize("engine_type", [None, BrokerEngine, AsyncBrokerEngine])
@pytest.mark.parametrize("change", US_CHANGES)
@pytest.mark.parametrize("row,symbol,venue", [
    ({}, "KO", "NYSE"), ({}, "KO", "US"), ({"iscd": "KO.NY"}, "KO", "NYSE"),
    (NASDAQ, "PLTR", "NASDAQ"), (NASDAQ, "PLTR", "US"), (BRK, "BRK.B", "NYSE"),
    ({**BRK, "iscd": "BRKb.N"}, "BRK.B", "US"),
    ({"iscd": "KO.AX", "ovrs_exch_vndr_idno": "0066"}, "KO", "AMEX"),
    (FRESH, "KO", "NYSE"), ({**FRESH, "ovrs_stck_oder_stat_cls_code": "4"}, "KO", "NYSE"), ({"odqt": 9}, "KO", "NYSE"),
    ({**FRESH, "cntg_crnc_prc": "0.0000", "cntg_camt": 0, "orgl_oder_no": "0", "loan_srno": "0"}, "KO", "NYSE"),
    ({"seln_byov_clcd": "2", "deal_cls_code": "2", "rctf_cncl_cls_code": "2"}, "KO", "NYSE"),
    ({"odqt": 4, "cncl_cnfr_qty": 1, "loan_date": "        ", "ovrs_stck_rfus_reas": " "}, "KO", "NYSE"),
    ({"loan_date": None, "ovrs_stck_rfus_idnt_code": None}, "KO", "NYSE"),
])
def test_a_consistent_open_order_can_be_changed(row, symbol, venue, change, engine_type, monkeypatch):
    _, (_, order) = replies(monkeypatch, answer([{**OPEN, **row}], "5766"), accepted())
    method, options = US_CHANGES[change]
    receipt = on_engine(engine_type, method, NO, symbol, venue=venue, **options)
    path, sent = written(order)
    assert path == US + {"amend": "modify", "cancel": "cancel"}[change]
    assert (sent["odqt"], sent["oder_cls_code"], sent["oder_date"]) == (2, "01", "20261222")
    assert (receipt.symbol, receipt.venue) == (symbol, venue)


@pytest.mark.parametrize("engine_type", [None, BrokerEngine, AsyncBrokerEngine])
@pytest.mark.parametrize("action", ["buy", "sell", *US_CHANGES])
@pytest.mark.parametrize("number,warning,known", [
    (0, "1", True), (0, "2", True), (None, "3", True),
    (0, "4", False), (0, "9", False), (None, "a", False), (0, "h", False), (7654321, "1", False),
])
def test_only_published_us_warnings_mean_not_accepted(number, warning, known, action, engine_type, monkeypatch):
    lists = [answer([OPEN], "5766")] if action in US_CHANGES else []
    factory, conns = replies(monkeypatch, *lists, accepted(number, warning))
    if action in US_CHANGES:
        method, options = US_CHANGES[action]
        args = (NO, "KO")
    else:
        method, args, options = "create_order", ("KO", action, 1), {"order_type": "limit", "price": Decimal("50.25")}
    error = fails(on_engine, engine_type, method, *args, venue="NYSE", **options)
    if known:
        assert (type(error), error.reason, error.detail) == (
            kt.BrokerRejected, "order_held_by_warning", f"warn_cls_code: {warning}")
    else:
        assert type(error) is kt.OrderOutcomeUnknown
        assert recovery_hint(diagnose(error)) == "check_open_orders_and_fills"
    assert MESSAGE not in str(error) and factory.call_count == 1 + len(conns)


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


@pytest.mark.parametrize("payload", [*UNCLEAR, accepted(0, "1"), accepted(0, "h")])
def test_both_engines_report_the_same_order_failure(payload, monkeypatch):
    seen = []
    for engine_type in (BrokerEngine, AsyncBrokerEngine):
        replies(monkeypatch, payload)
        error = fails(on_engine, engine_type, "create_order", "005930", "buy", 1, **BUY)
        seen.append((type(error), error.reason, error.stage, error.delivery, error.detail))
    assert seen[0] == seen[1]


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
