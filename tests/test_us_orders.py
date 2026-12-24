"""ADR 0045: US orders and account reads on Kiwoom paper. Synthetic values, mocked HTTPS."""

import asyncio
from dataclasses import replace
from decimal import Decimal, Inexact, Rounded, localcontext

import pytest

import ktradelink as kt
from ktradelink import _https_transport as transport
from ktradelink import _public_client
from ktradelink._account import plan_account
from ktradelink._order import dollars, plan_order
from ktradelink._pacing import WritePacer
from ktradelink._request_plan import QuotePlanUnavailable
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.diagnostics import diagnose
from ktradelink.engine import BrokerEngine
from ktradelink.models import Balance, Fill, OpenOrder, OrderReceipt, Position
from tests.test_kiwoom_bundle import (
    KEY,
    OK,
    SECRET,
    client,
    failure,
    reply,
    sent,
    wait_in_big_steps,
)
from tests.test_kiwoom_bundle import https as https  # noqa: PLC0414
from tests.test_public_fetch_ohlcv import token

NO = "000000282"
ACCEPTED = {**OK, "acnt_nm": "x", "ord_no": NO}
LIMIT = {"order_type": "limit", "price": Decimal("213.04")}
ORDERS = {
    "buy": ("create_order", ("NVDA", "buy", 10), LIMIT, "ust20000",
            {"stex_tp": "ND", "stk_cd": "NVDA", "ord_qty": "10", "ord_uv": "213.04", "trde_tp": "00"}),
    "sell": ("create_order", ("NVDA", "sell", 1), {"order_type": "limit", "price": 210}, "ust20001",
             {"stex_tp": "ND", "stk_cd": "NVDA", "ord_qty": "1", "ord_uv": "210", "stop_pric": "",
              "trde_tp": "00"}),
    "amend": ("amend_order", (NO, "NVDA"), {"price": Decimal("0.1234")}, "ust20002",
              {"orig_ord_no": NO, "stex_tp": "ND", "stk_cd": "NVDA", "mdfy_uv": "0.1234",
               "stop_pric": ""}),
    "cancel": ("cancel_order", (NO, "NVDA"), {}, "ust20003",
               {"orig_ord_no": NO, "stex_tp": "ND", "stk_cd": "NVDA"}),
}
ROW = {
    "ord_cntr_tp": "10", "ord_no": NO, "orig_ord_no": "000000000", "stex_nm": "미국",
    "crnc_code": "USD", "stk_cd": "BRKb", "frgn_stk_nm": "가상회사", "frgn_trde_nm": "지정가",
    "slby_tp": "2", "slby_tp_nm": "매수", "ord_qty": "000000000005", "ord_uv": "200.0000",
    "cntr_qty": "000000000002", "cntr_uv": "199.5000", "ord_remnq": "000000000003",
    "ord_time": "21:46:06", "ord_stat": "접수",
}
HELD = {
    "crnc_code": "USD", "stk_cd": "AAPL", "frgn_stk_nm": "가상회사", "qty": "000000000003",
    "poss_qty": "000000000005", "sell_alowq": "000000000004", "frgn_stk_book_uv": "282.1603",
    "now_pric": "275.2400", "evlt_amt": "1376.2000", "pl_amt": "-34.6015", "pl_rt": "-2.94",
}
CASH = {"crnc_code": "USD", "fc_entra": "1000.57", "fc_pymn_alowa": "900.00", "fc_ord_alowa": "1200.11"}
READS = {
    "fetch_balance": ("ust21110", {}, CASH),
    "fetch_positions": ("ust21070", {"stex_tp": "", "stk_cd": ""}, HELD),
    "fetch_open_orders": ("ust21050", {"ord_dt": "", "slby_tp": "0", "stex_tp": "", "stk_cd": ""}, ROW),
    "fetch_fills": ("ust21510", {"slby_tp": "0", "stex_tp": "", "stk_cd": ""}, ROW),
}


def send(session, action, venue="NASDAQ", **changes):
    method, args, kwargs, *_ = ORDERS[action]
    return getattr(session, method)(*args, **kwargs | changes, venue=venue)


def listed(code="NVDA", exchange="ND"):
    rows = [{"stk_cd": code, "stex_tp": exchange}] if code else []
    return reply({**OK, "list": rows}, "usa10098")


def timed_out(api_id):
    conn = reply({}, api_id)
    conn.getresponse.side_effect = TimeoutError()
    return conn


def rows(method, *items, name="result_list"):
    return reply({**OK, name: list(items)}, READS[method][0])


@pytest.mark.parametrize("action", ORDERS)
def test_each_order_is_written_once_with_the_published_body(action, https):
    _, _, _, api_id, body = ORDERS[action]
    https.side_effect = [token(), conn := reply(ACCEPTED, api_id)]
    receipt = send(client(), action)
    assert sent(conn) == (("POST", "/api/us/ordr"), api_id, body)
    assert {call.args[0] for call in https.call_args_list} == {"mockapi.kiwoom.com"}
    assert receipt == OrderReceipt("kiwoom", "paper", action, "NVDA", NO, None, "NASDAQ")


@pytest.mark.parametrize("action", ORDERS)
def test_us_finds_the_exchange_once_before_the_order(action, https, monkeypatch):
    monkeypatch.setattr(_public_client, "sleep", lambda _: None)
    api_id = ORDERS[action][3]
    https.side_effect = [token(), listed(None), listed("BRKb", "NY"),
                         first := reply(ACCEPTED, api_id), second := reply(ACCEPTED, api_id)]
    session = client()
    method, args, kwargs, *_ = ORDERS[action]
    args = tuple("BRK.B" if value == "NVDA" else value for value in args)
    for conn in (first, second):
        receipt = getattr(session, method)(*args, **kwargs, venue="US")
        assert (receipt.symbol, receipt.venue) == ("BRK.B", "NYSE")
        body = sent(conn)[2]
        assert (body["stk_cd"], body["stex_tp"]) == ("BRKb", "NY")


@pytest.mark.parametrize("answers,cls,reason", [
    ([listed(None)], kt.InvalidSymbol, "us_symbol_not_found"),
    ([reply({"return_code": 1}, "usa10098")], kt.BrokerRejected, "quote_status_not_success"),
    ([reply({}, "usa10098", status=500)], kt.BrokerUnavailable, "http_server_error"),
    (["timeout"], kt.TransportError, None),
])
def test_a_failed_lookup_means_that_no_order_was_sent(answers, cls, reason, https):
    https.side_effect = [token(), *(timed_out("usa10098") if a == "timeout" else a for a in answers)]
    error = failure(send, client(), "buy", "US")
    assert type(error) is cls and (reason is None or error.reason == reason)
    assert (error.stage, error.delivery) == ("order", kt.DeliveryState.NOT_SENT)
    assert https.call_count == 2


@pytest.mark.parametrize("header,cls,reason", [
    ({"flag": "Y", "key": "A 1"}, kt.IncompleteMarketData, "us_lookup_more_pages_indicated"),
    ({"flag": "N", "key": "A1"}, kt.ResponseSchemaError, "us_lookup_continuation_invalid"),
])
@pytest.mark.parametrize("action", ORDERS)
def test_an_incomplete_lookup_never_leads_to_an_order(action, header, cls, reason, https):
    page = reply({**OK, "list": [{"stk_cd": "NVDA", "stex_tp": "ND"}]}, "usa10098", **header)
    https.side_effect = [token(), page, listed(), order := reply(ACCEPTED, ORDERS[action][3])]
    session = client()
    error = failure(send, session, action, "US")
    assert (type(error), error.reason) == (cls, reason)
    assert (error.stage, error.delivery) == ("order", kt.DeliveryState.NOT_SENT)
    order.request.assert_not_called()
    assert send(session, action, "US").venue == "NASDAQ"  # Asked again, so nothing was kept.


BROKEN = [b'{"return_code":0,"list":', b"", b"[]", b"\xff", b'{"return_code":0,"return_code":0,"list":[]}',
          b'{"return_code":0,"list":[{"stk_cd":"NVDA","stex_tp":"ND","x":NaN}]}',
          b'{"return_code":1,"list":SECRET-BODY']


@pytest.mark.parametrize("engine_type", [BrokerEngine, AsyncBrokerEngine])
@pytest.mark.parametrize("raw", BROKEN)
@pytest.mark.parametrize("action", ORDERS)
def test_a_malformed_lookup_is_a_typed_error_before_any_order(action, raw, engine_type, https):
    page = reply({}, "usa10098")
    page.getresponse.return_value.read.return_value = raw
    https.side_effect = [token(), page, order := reply(ACCEPTED, ORDERS[action][3])]
    method, args, kwargs, *_ = ORDERS[action]
    options = {"credentials": kt.Credentials(KEY, SECRET), "allow_network": True,
               "accept_unverified": True, "allow_account": True, "allow_orders": True}

    async def run():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", **options)
            await getattr(engine, method)("kiwoom", *args, **kwargs, venue="US")

    if engine_type is AsyncBrokerEngine:
        error = failure(lambda: asyncio.run(run()))
    else:
        with BrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", **options)
            error = failure(getattr(engine, method), "kiwoom", *args, **kwargs, venue="US")
    assert (type(error), error.stage, error.delivery) == (
        kt.ResponseSchemaError, "order", kt.DeliveryState.NOT_SENT)
    assert error.__cause__ is None and "SECRET-BODY" not in repr(error) + str(error)
    assert https.call_count == 2
    order.request.assert_not_called()


def test_a_long_series_symbol_that_is_not_listed_sends_no_order(https):
    options = {"credentials": kt.Credentials(KEY, SECRET), "allow_network": True,
               "accept_unverified": True, "allow_account": True, "allow_orders": True}
    order = ("kiwoom", "ABCDEFGHIJ-B", "buy", 1)

    async def run():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", **options)
            await engine.create_order(*order, **LIMIT, venue="US")

    https.side_effect = [token(), listed(None)]
    with BrokerEngine(environment="paper") as engine:
        engine.add_broker("kiwoom", **options)
        first = failure(engine.create_order, *order, **LIMIT, venue="US")
    https.side_effect = [token(), listed(None)]
    for error in (first, failure(lambda: asyncio.run(run()))):
        assert (type(error), error.reason, error.stage, error.delivery) == (
            kt.InvalidSymbol, "us_symbol_not_found", "order", kt.DeliveryState.NOT_SENT)
    assert https.call_count == 4


def test_waiting_for_the_order_slot_after_a_lookup_is_the_order_stage(monkeypatch, https):
    wait_in_big_steps(monkeypatch)
    https.side_effect = [token(), reply(ACCEPTED, "ust20000"), listed("AMD"), late := reply(ACCEPTED, "ust20001")]
    session = client(rate_limit=True, deadline_ms=1_900)
    send(session, "buy")
    error = failure(session.create_order, "AMD", "sell", 1, **LIMIT, venue="US")
    assert (error.reason, error.stage, error.delivery) == (
        "deadline_exceeded", "order", kt.DeliveryState.NOT_SENT)
    assert https.call_count == 3
    late.request.assert_not_called()


@pytest.mark.parametrize("data,options", [
    ({}, {"status": 500}), ({}, {"status": 401}), ({}, {"status": 429}), (OK, {}),
    ({"return_code": 20, "ord_no": NO}, {}), ({}, {"timeout": True}),
])
@pytest.mark.parametrize("action", ORDERS)
def test_an_unclear_answer_is_never_repeated(action, data, options, https):
    api_id = ORDERS[action][3]
    https.side_effect = [token(), timed_out(api_id) if options.get("timeout")
                         else reply(data, api_id, **options)]
    error = failure(send, client(), action)
    assert (type(error), error.stage) == (kt.OrderOutcomeUnknown, "order")
    assert https.call_count == 2


def test_a_clear_refusal_names_its_codes(https):
    https.side_effect = [token(), reply(
        {"return_code": 20, "return_msg": "[2000](RC4058:x)"}, "ust20000")]
    error = failure(send, client(), "buy")
    assert (type(error), error.reason) == (kt.BrokerRejected, "broker_paper_market_closed")
    assert error.detail == "return_code: 20 [2000] RC4058"


BAD = kt.InvalidParameter
NOT = kt.UnsupportedCapability


@pytest.mark.parametrize("action,changes,cls,reason", [
    ("buy", {"order_type": "market", "price": None}, NOT, "us_orders_are_limit_only"),
    *[("buy", {"price": price}, BAD, "positive_dollar_price_required") for price in (
        None, 213.04, "213.04", True, 0, Decimal(0), Decimal(-1), Decimal("0.00001"), Decimal("NaN"),
        Decimal("Infinity"), Decimal("1e30"), 10**12)],
    ("amend", {"price": 1.5}, BAD, "positive_dollar_price_required"),
    ("amend", {"quantity": 1}, BAD, "us_order_change_takes_no_share_count"),
    ("cancel", {"quantity": 1}, BAD, "us_order_change_takes_no_share_count"),
    ("buy", {"venue": "NXT"}, kt.InvalidVenue, None),
    ("buy", {"venue": "OTC"}, kt.InvalidVenue, "unknown_venue"),
])
def test_invalid_orders_send_nothing(action, changes, cls, reason, https):
    error = failure(send, client(), action, **{"venue": "NASDAQ"} | changes)
    if changes.get("venue") != "NXT":
        assert (type(error), error.reason) == (cls, reason)
    assert error.delivery is kt.DeliveryState.NOT_SENT
    https.assert_not_called()


@pytest.mark.parametrize("quantity", [None, 0, -1, True, 1.0, "1", 10**12])
def test_a_new_order_needs_an_exact_share_count(quantity, https):
    error = failure(client().create_order, "NVDA", "buy", quantity, **LIMIT, venue="US")
    assert error.reason == "explicit_share_count_required"
    https.assert_not_called()


@pytest.mark.parametrize("number", ["0000282", "000000000", "0000002820", 282, None, "00000028x"])
def test_order_numbers_of_the_other_market_are_refused(number, https):
    assert failure(client().cancel_order, number, "NVDA", venue="US").reason == "invalid_order_id"
    assert failure(client().cancel_order, NO, "005930", 1).reason == "invalid_order_id"
    https.assert_not_called()


@pytest.mark.parametrize("price,text", [
    (Decimal("210.00"), "210"), (Decimal("1E+2"), "100"), (Decimal("0.0001"), "0.0001"),
    (Decimal("1.230000"), "1.23"), (999_999_999_999, "999999999999")])
def test_the_price_is_never_rounded(price, text, https):
    https.side_effect = [token(), conn := reply(ACCEPTED, "ust20000")]
    send(client(), "buy", price=price)
    assert sent(conn)[2]["ord_uv"] == text


@pytest.mark.parametrize("price,text", [
    (Decimal("1.00000"), "1"), (Decimal("12345.6789"), "12345.6789"), (Decimal("0.00010"), "0.0001"),
    (Decimal("1E+2"), "100"), (Decimal("1." + "0" * 5000), "1"), (Decimal("1.23456"), None),
    (Decimal("0.00001"), None), (Decimal("1E-400"), None), (Decimal("1E+999999"), None),
    (Decimal("9" * 5000), None), (Decimal("1234567890123"), None), (Decimal("-1"), None),
    (Decimal("0.0000"), None), (Decimal("NaN"), None), (Decimal("sNaN"), None),
    (Decimal("Infinity"), None), (1.5, None), (True, None)])
def test_the_price_check_ignores_the_callers_decimal_settings(price, text):
    with localcontext() as context:
        context.prec = 3
        for signal in context.traps:
            context.traps[signal] = True
        assert dollars(price) == text
        assert not any(context.flags.values())


def test_a_trapping_caller_gets_the_usual_refusal(https):
    with localcontext() as context:
        context.traps[Inexact] = context.traps[Rounded] = True
        error = failure(send, client(), "buy", price=Decimal("1.23456"))
    assert (type(error), error.reason) == (kt.InvalidParameter, "positive_dollar_price_required")
    https.assert_not_called()


@pytest.mark.parametrize("call,reason", [
    (lambda s: send(s, "buy", price=0), "positive_dollar_price_required"),
    (lambda s: send(s, "buy", order_type="market", price=None), "us_orders_are_limit_only"),
    (lambda s: s.cancel_order(NO, "NVDA", 1, venue="US"), "us_order_change_takes_no_share_count"),
    (lambda s: s.fetch_fills("NVDA", venue="US"), "us_account_read_takes_no_symbol"),
])
def test_diagnose_keeps_the_us_reasons(call, reason):
    assert diagnose(failure(call, client())).code == reason


@pytest.mark.parametrize("action", ORDERS)
@pytest.mark.parametrize("venue", ["US", "NASDAQ"])
def test_a_live_account_never_sends_a_us_order(action, venue, https):
    session = client(environment="live", allow_live_orders=True)
    error = failure(send, session, action, venue)
    assert (type(error), error.reason) == (NOT, "us_account_and_orders_paper_only")
    with pytest.raises(QuotePlanUnavailable):
        plan_order("kiwoom", "live", "cancel", "NVDA", quantity=None, order_id=NO, venue="NASDAQ")
    https.assert_not_called()


def test_orders_and_reads_need_their_own_opt_in(https):
    assert failure(send, client(orders=False), "buy").reason == "order_access_not_enabled"
    session = client(account=False, orders=False)
    assert failure(session.fetch_balance, venue="US").reason == "account_access_not_enabled"
    https.assert_not_called()


@pytest.mark.parametrize("method", READS)
def test_live_accounts_have_no_us_reads(method, https):
    assert failure(getattr(client(environment="live", orders=False), method),
                   venue="US").reason == "us_account_and_orders_paper_only"
    with pytest.raises(QuotePlanUnavailable):
        plan_account("kiwoom", "live", method, venue="US")
    https.assert_not_called()


@pytest.mark.parametrize("change", [
    {"environment": "live"}, {"venue": "NYSE"}, {"venue": "KRX"}, {"path": "/api/dostk/ordr"},
    {"origin": "https://api.kiwoom.com"}, {"quantity": 2}, {"price": 1}, {"action": "sell"}])
def test_transport_rebuilds_every_order(change, https):
    plan = plan_order("kiwoom", "paper", "buy", "NVDA", quantity=1, price=Decimal("1.5"),
                      order_type="limit", venue="NASDAQ")
    pairs = [(k, v) for k, v in plan.public_headers]
    with pytest.raises(transport.TransportError):
        transport.WireRequest(replace(plan, **change), plan.method, plan.origin, plan.path, plan.query,
                              tuple(pairs), plan.json_body.encode(), "quote")


# --- account reads


@pytest.mark.parametrize(("text", "value"), [("-.0346", "-0.0346"), (".9900", "0.99"), ("+.5", "0.5"), ("-.0000", "0")])
def test_an_amount_below_one_dollar_may_have_no_leading_zero(text, value, https):
    https.side_effect = [token(), rows("fetch_positions", {**HELD, "pl_amt": text})]
    with client() as session:
        assert session.fetch_positions(venue="US")[0].profit == Decimal(value)


@pytest.mark.parametrize("text", [".", "-", "-.", "5.", "1..5", " .5", ".5 ", ".123456789", "1,000.5", "1e3"])
def test_other_number_texts_are_still_refused(text, https):
    https.side_effect = [token(), rows("fetch_positions", {**HELD, "pl_amt": text})]
    with client() as session:
        error = failure(session.fetch_positions, venue="US")
    assert type(error) is kt.ResponseSchemaError and error.detail == "pl_amt: InvalidNumber"


@pytest.mark.parametrize("method", READS)
def test_reads_use_the_published_request(method, https):
    api_id, body, row = READS[method]
    https.side_effect = [token(), conn := rows(method, row)]
    result = getattr(client(), method)(venue="US")
    assert sent(conn) == (("POST", "/api/us/acnt"), api_id, body)
    values = result if isinstance(result, tuple) else (result,)
    assert [value.currency for value in values] == ["USD"]
    assert all(repr(value) == object.__repr__(value) for value in values)  # Type and address only.


def test_reads_keep_the_reported_values(https):
    https.side_effect = [token(), rows("fetch_balance", {**CASH, "crnc_code": "JPY"}, CASH),
                         rows("fetch_positions", HELD), rows("fetch_open_orders", ROW),
                         rows("fetch_fills", ROW, {**ROW, "cntr_qty": "000000000000"}, name="result_lsit")]
    session = client()
    assert session.fetch_balance(venue="US") == Balance(
        "kiwoom", "paper", Decimal("1000.57"), None, None, Decimal("1200.11"), Decimal("900.00"), "USD")
    assert session.fetch_positions(venue="US") == (Position(
        "kiwoom", "paper", "AAPL", "AAPL", "가상회사", 5, 4, Decimal("282.1603"), Decimal("275.2400"),
        Decimal("1376.2000"), Decimal("-34.6015"), Decimal("-2.94"), "USD"),)
    head = ("kiwoom", "paper", NO, None, "BRKb", "BRKb", "가상회사", "buy", "매수", "지정가", "접수")
    assert session.fetch_open_orders(venue="US") == (
        OpenOrder(*head, 5, 3, Decimal("200.0000"), "21:46:06", "USD"),)
    assert session.fetch_fills(venue="US") == (
        Fill(*head, Decimal("199.5000"), 2, 5, 3, None, None, "21:46:06", "USD"),)


@pytest.mark.parametrize("method", list(READS)[1:])
def test_an_empty_list_is_empty(method, https):
    https.side_effect = [token(), rows(method)]
    assert getattr(client(), method)(venue="US") == ()


@pytest.mark.parametrize("method,data,detail", [
    ("fetch_balance", {"result_list": []}, "result_list: NoDollarRow"),
    ("fetch_balance", {"result_list": [{**CASH, "crnc_code": "JPY"}]}, "result_list: NoDollarRow"),
    ("fetch_balance", {"result_list": [CASH, CASH]}, "crnc_code: DuplicateField"),
    ("fetch_balance", {"result_list": [{**CASH, "fc_entra": ""}]}, "fc_entra: MissingField"),
    ("fetch_positions", {}, "result_list: MissingField"),
    ("fetch_positions", {"result_list": [], "result_lsit": []}, "result_list: DuplicateField"),
    ("fetch_positions", {"result_list": [HELD, {**HELD, "crnc_code": "JPY"}]}, "crnc_code: InvalidValue"),
    ("fetch_positions", {"result_list": [{**HELD, "poss_qty": ""}]}, "poss_qty: MissingField"),
    ("fetch_open_orders", {"result_list": [{**ROW, "ord_remnq": "1.5"}]}, "ord_remnq: InvalidNumber"),
    ("fetch_open_orders", {"result_list": [{**ROW, "ord_no": "000000000"}]}, "ord_no: MissingField"),
    ("fetch_fills", {"result_list": [{**ROW, "cntr_uv": ""}]}, "cntr_uv: MissingField"),
])
def test_an_unclear_list_fails_as_a_whole(method, data, detail, https):
    https.side_effect = [token(), reply({**OK, **data}, READS[method][0])]
    assert failure(getattr(client(), method), venue="US").detail == detail


@pytest.mark.parametrize("header,cls", [({"flag": "Y", "key": "A 1"}, kt.IncompleteAccountData),
                                        ({"flag": "N", "key": "A1"}, kt.ResponseSchemaError)])
@pytest.mark.parametrize("method", READS)
def test_more_pages_never_return_part_of_the_list(method, header, cls, https):
    https.side_effect = [token(), reply({**OK, "result_list": [READS[method][2]]}, READS[method][0], **header)]
    assert type(failure(getattr(client(), method), venue="US")) is cls


@pytest.mark.parametrize("method", ["fetch_open_orders", "fetch_fills"])
def test_a_us_read_takes_no_symbol(method, https):
    call = getattr(client(), method)
    assert failure(call, "NVDA", venue="US").reason == "us_account_read_takes_no_symbol"
    assert failure(call, venue="NASDAQ").reason == "venue_not_supported"
    https.assert_not_called()


def test_a_us_order_waits_for_its_own_slot_only(https):
    https.side_effect = [token(), rows("fetch_open_orders"), reply(ACCEPTED, "ust20000")]
    session = client(rate_limit=True)
    session.fetch_open_orders(venue="US")
    send(session, "buy")
    error = failure(send, session, "cancel")
    assert (error.reason, error.stage, error.delivery) == (
        "local_rate_limit", "order", kt.DeliveryState.NOT_SENT)


def test_both_engines_pass_the_venue_on(https, monkeypatch):
    monkeypatch.setattr(WritePacer, "allows", lambda *args, **kwargs: True)
    options = {"credentials": kt.Credentials(KEY, SECRET), "allow_network": True,
               "accept_unverified": True, "allow_account": True, "allow_orders": True}

    def answers():
        return [token(), *(rows(method, row) for method, (_, _, row) in READS.items()),
                *(reply(ACCEPTED, order[3]) for order in ORDERS.values())]

    calls = [(method, ("kiwoom",), {}) for method in READS] + [
        (method, ("kiwoom", *args), kwargs) for method, args, kwargs, *_ in ORDERS.values()]
    venues = ["US"] * len(READS) + ["NASDAQ"] * len(ORDERS)
    https.side_effect = answers()
    with BrokerEngine(environment="paper") as engine:
        engine.add_broker("kiwoom", **options)
        first = [getattr(engine, m)(*a, **k, venue=v) for (m, a, k), v in zip(calls, venues, strict=True)]

    async def run():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", **options)
            return [await getattr(engine, m)(*a, **k, venue=v)
                    for (m, a, k), v in zip(calls, venues, strict=True)]

    https.side_effect = answers()
    assert asyncio.run(run()) == first
