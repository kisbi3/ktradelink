"""ADR 0053. Trade lists, and the market of trades and bars. Synthetic values, every connection is a mock."""

from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink.models import Trade
from tests import test_kiwoom_bundle as kiwoom
from tests import test_meritz_reads as meritz
from tests.test_bars import BAR, CODE, KRX_MINUTE, KRX_TRADE, OK, kiwoom_page, reader
from tests.test_meritz_history import sent
from tests.test_public_fetch_ohlcv import token

TRADE = {"tm": "151959", "cur_prc": "-105", "pri_sel_bid_unit": "-106", "pri_buy_bid_unit": "-105",
         "cntr_trde_qty": "-7", "sign": "5", "acc_trde_qty": "100", "stex_tp": "KRX"}
US_TRADE = {"cur_prc": "+93.5000", "trde_qty": "+50", "cntr_tm": "082800", "pred_pre_sig": "2"}
NXT_MARKS = {"exch_code": "", "altn_exch_ssn_id": "42", "altn_exch_board_id": "G1"}
MARKETS = {"KRX": ("", "J"), "NXT": ("_NX", "NJ"), "BROKER_COMPOSITE": ("_AL", "TJ")}
BLANK_BAR = dict.fromkeys(BAR, "")
https = kiwoom.https


def kiwoom_trades(https, rows, venue="KRX", **options):
    us = venue == "NYSE"
    field, api_id = ("result_list", "usa20150") if us else ("tdy_pred_cntr", "ka10084")
    https.side_effect = [token(), conn := kiwoom.reply({**OK, field: rows}, api_id, flag="Y", key="NEXT")]
    return conn, lambda: kiwoom.client().fetch_trades("KO" if us else CODE, venue=venue, **options)


def meritz_trades(monkeypatch, rows, venue, **options):
    _, reads = meritz.replies(monkeypatch, meritz.answer(rows))
    return reads, lambda: reader("meritz").fetch_trades(CODE, venue=venue, **options)


@pytest.mark.parametrize("venue", MARKETS)
def test_kiwoom_trades_of_each_market(venue, https):
    market = "KRX" if venue == "KRX" else "NXT"
    rows = [{**TRADE, "stex_tp": market}, {**TRADE, "cntr_trde_qty": "+3", "stex_tp": market},
            {**TRADE, "cntr_trde_qty": "2", "acc_trde_qty": "", "stex_tp": market}]
    conn, read = kiwoom_trades(https, rows, venue)
    trades = read()
    assert kiwoom.sent(conn) == (("POST", "/api/dostk/stkinfo"), "ka10084", {
        "stk_cd": CODE + MARKETS[venue][0], "tdy_pred": "1", "tic_min": "0", "tm": ""})
    assert trades[2] == Trade(CODE, venue, "kiwoom", Decimal(105), 7, "15:19:59", 100, market, "-")
    assert [(trade.volume, trade.side_code, trade.cumulative_volume) for trade in trades] == [
        (2, None, None), (3, "+", 100), (7, "-", 100)]
    assert kiwoom_trades(https, rows, venue, limit=2)[1]() == trades[1:]


def test_kiwoom_us_trades(https):
    conn, read = kiwoom_trades(https, [US_TRADE, {**US_TRADE, "trde_qty": "-1"}], "NYSE")
    trades = read()
    assert kiwoom.sent(conn) == (("POST", "/api/us/mrkcond"), "usa20150", {"stex_tp": "NY", "stk_cd": "KO"})
    assert trades[1] == Trade("KO", "NYSE", "kiwoom", Decimal("93.5"), 50, "08:28:00", None, None, "+")
    assert (trades[0].volume, trades[0].side_code) == (1, "-")


@pytest.mark.parametrize("venue,marks,market", [
    ("NXT", NXT_MARKS, "NXT"), ("NXT", dict.fromkeys(NXT_MARKS, ""), "NXT"),
    ("BROKER_COMPOSITE", {**NXT_MARKS, "exch_code": "2"}, "NXT"),
    ("BROKER_COMPOSITE", {"exch_code": "1", "altn_exch_ssn_id": "40", "altn_exch_board_id": "G4"}, "KRX"),
    ("BROKER_COMPOSITE", dict.fromkeys(NXT_MARKS, ""), None)])
def test_meritz_trades_of_each_market(venue, marks, market, monkeypatch):
    reads, read = meritz_trades(monkeypatch, [{**KRX_TRADE, **marks}], venue)
    assert read() == (Trade(CODE, venue, "meritz", Decimal(105), 7, "15:19:59", 100, market, None),)
    assert sent(reads[0]) == ("GET", "/market/v1/trades/ticks", {"mrkt_div_code": MARKETS[venue][1], "iscd": CODE})


@pytest.mark.parametrize("venue,mark,market", [
    ("KRX", "NXT", None), ("KRX", "통합", None), ("NXT", "KRX", None), ("BROKER_COMPOSITE", "SOR", None),
    ("KRX", "", "KRX"), ("BROKER_COMPOSITE", "통합", "all"), ("BROKER_COMPOSITE", "", "all")])
def test_a_kiwoom_trade_of_another_market_is_refused(venue, mark, market, https):
    _, read = kiwoom_trades(https, [{**TRADE, "stex_tp": mark}], venue)
    if market is None:
        assert kiwoom.failure(read).detail == "stex_tp: VenueMismatch"
    else:
        assert read()[0].executed_on == (None if market == "all" else market)


@pytest.mark.parametrize("venue,code", [
    ("BROKER_COMPOSITE", "3"), ("BROKER_COMPOSITE", "통합"), ("NXT", "1"), ("KRX", "2")])
def test_a_meritz_trade_of_another_market_is_refused(venue, code, monkeypatch):
    _, read = meritz_trades(monkeypatch, [{**KRX_TRADE, "exch_code": code}], venue)
    assert meritz.fails(read).detail == "exch_code: VenueMismatch"


@pytest.mark.parametrize("session,board", [("40", "G3"), ("40", "G1"), ("99", "X")])
def test_only_the_exchange_code_names_the_market_of_a_combined_trade(session, board, monkeypatch):
    # The live server sent KRX trades with a board that the documents do not list.
    row = {**KRX_TRADE, "exch_code": "1", "altn_exch_ssn_id": session, "altn_exch_board_id": board}
    assert meritz_trades(monkeypatch, [row], "BROKER_COMPOSITE")[1]()[0].executed_on == "KRX"


@pytest.mark.parametrize("change,detail", [
    ({"tm": "240000"}, "tm: InvalidTimestamp"), ({"tm": ""}, "tm: MissingField"),
    ({"cur_prc": "0"}, "cur_prc: ZeroPrice"), ({"cur_prc": ""}, "cur_prc: MissingField"),
    ({"cntr_trde_qty": ""}, "cntr_trde_qty: MissingField"), ({"cntr_trde_qty": "1.5"}, "cntr_trde_qty: InvalidNumber"),
    ({"acc_trde_qty": "-1"}, "acc_trde_qty: NegativeVolume"), ({"stex_tp": 1}, "stex_tp: InvalidType")])
def test_one_bad_kiwoom_trade_refuses_the_page(change, detail, https):
    _, read = kiwoom_trades(https, [TRADE, {**TRADE, **change}], limit=1)
    assert kiwoom.failure(read).detail == detail


def test_one_bad_us_trade_refuses_the_page(https):
    # The specification's example has an hour of 27. No meaning of it is published.
    _, read = kiwoom_trades(https, [US_TRADE, {**US_TRADE, "cntr_tm": "273500"}], "NYSE", limit=1)
    assert kiwoom.failure(read).detail == "cntr_tm: InvalidTimestamp"


def test_a_us_trade_list_of_another_share_is_refused(https):
    https.side_effect = [token(), kiwoom.reply({**OK, "stk_cd": "PEP", "result_list": [US_TRADE]}, "usa20150")]
    assert kiwoom.failure(kiwoom.client().fetch_trades, "KO", venue="NYSE").detail == "stk_cd: SymbolMismatch"


@pytest.mark.parametrize("venue", MARKETS)
def test_a_korean_trade_list_of_another_code_is_refused(venue, https):
    row = {**TRADE, "stex_tp": ""}
    for echo in ("000660", *(CODE + suffix for suffix, _ in MARKETS.values()), "", None):
        https.side_effect = [token(), kiwoom.reply({**OK, "stk_cd": echo, "tdy_pred_cntr": [row]}, "ka10084")]
        if echo in ("", None, CODE + MARKETS[venue][0]):  # The answer normally names no code.
            assert len(kiwoom.client().fetch_trades(CODE, venue=venue)) == 1
        else:
            assert kiwoom.failure(kiwoom.client().fetch_trades, CODE, venue=venue).detail == "stk_cd: SymbolMismatch"


def test_the_answer_must_carry_the_request_id(https):
    https.side_effect = [token(), kiwoom.reply({**OK, "tdy_pred_cntr": [TRADE]}, "ka10003")]
    assert kiwoom.failure(kiwoom.client().fetch_trades, CODE).reason == "quote_api_id_mismatch"


# --- The market of bars


@pytest.mark.parametrize("venue", MARKETS)
@pytest.mark.parametrize("method,field,api_id", [
    ("fetch_minute_ohlcv", "stk_min_pole_chart_qry", "ka10080"),
    ("fetch_tick_ohlcv", "stk_tic_chart_qry", "ka10079")])
def test_kiwoom_bars_of_each_market(venue, method, field, api_id, https):
    code = CODE + MARKETS[venue][0]
    https.side_effect = [token(), conn := kiwoom.reply({**OK, "stk_cd": code, field: [BAR]}, api_id)]
    (bar,) = getattr(kiwoom.client(), method)(CODE, venue=venue)
    assert kiwoom.sent(conn)[2]["stk_cd"] == code
    assert (bar.symbol, bar.venue, bar.close) == (CODE, venue, 105)
    other = CODE + ("_NX" if venue == "KRX" else "")
    for echo in ({"stk_cd": other}, {"stk_cd": ""}, {}, {"stk_cd": 5}):
        https.side_effect = [token(), kiwoom.reply({**OK, **echo, field: [BAR]}, api_id)]
        assert kiwoom.failure(getattr(kiwoom.client(), method), CODE, venue=venue).detail == "stk_cd: SymbolMismatch"


@pytest.mark.parametrize("venue", MARKETS)
def test_meritz_minutes_of_each_market(venue, monkeypatch):
    _, reads = meritz.replies(monkeypatch, meritz.answer([KRX_MINUTE]))
    (bar,) = reader("meritz").fetch_minute_ohlcv(CODE, venue=venue)
    assert sent(reads[0])[2]["mrkt_div_code"] == MARKETS[venue][1]
    assert (bar.venue, bar.close) == (venue, 105)


@pytest.mark.parametrize("echo", ["", CODE + "_NX"])
@pytest.mark.parametrize("method,field,api_id", [
    ("fetch_minute_ohlcv", "stk_min_pole_chart_qry", "ka10080"),
    ("fetch_tick_ohlcv", "stk_tic_chart_qry", "ka10079")])
def test_a_share_that_is_not_on_nxt_has_no_kiwoom_bars(echo, method, field, api_id, https):
    https.side_effect = [token(), kiwoom.reply({**OK, "stk_cd": echo, field: [BLANK_BAR]}, api_id)]
    assert getattr(kiwoom.client(), method)(CODE, venue="NXT") == ()


PARTIAL = [{}, {"cntr_tm": ""}, {"foo": ""}, {name: "" for name in BLANK_BAR if name != "trde_qty"}]


@pytest.mark.parametrize("route", ["krx_minute", "krx_tick", "us_minute", "us_tick"])
def test_a_blank_row_is_no_answer_outside_nxt(route, https):
    for rows in ([BLANK_BAR], [BLANK_BAR, BAR], [BLANK_BAR, BLANK_BAR], *([row] for row in PARTIAL)):
        assert kiwoom.failure(kiwoom_page(https, route, rows)).detail == "cntr_tm: MissingField"


@pytest.mark.parametrize("method,field,api_id", [
    ("fetch_minute_ohlcv", "stk_min_pole_chart_qry", "ka10080"),
    ("fetch_tick_ohlcv", "stk_tic_chart_qry", "ka10079")])
def test_only_one_whole_blank_row_means_no_nxt_bars(method, field, api_id, https):
    for rows in ([BLANK_BAR, BLANK_BAR], [BLANK_BAR, BAR], *([row] for row in PARTIAL)):
        https.side_effect = [token(), kiwoom.reply({**OK, "stk_cd": CODE + "_NX", field: rows}, api_id)]
        assert kiwoom.failure(getattr(kiwoom.client(), method), CODE, venue="NXT").detail == "cntr_tm: MissingField"


def test_a_blank_trade_is_refused(https):
    for venue in ("KRX", "NXT", "BROKER_COMPOSITE"):
        for row in ({"tm": ""}, dict.fromkeys(TRADE, "")):
            assert kiwoom.failure(kiwoom_trades(https, [row], venue)[1]).reason == "quote_rejected_by_decoder"


def test_a_share_that_is_not_on_nxt_has_no_trades(https, monkeypatch):
    assert kiwoom_trades(https, [], "NXT")[1]() == ()
    assert meritz_trades(monkeypatch, [], "NXT")[1]() == ()
    meritz.replies(monkeypatch, meritz.answer([]))
    assert reader("meritz").fetch_minute_ohlcv(CODE, venue="NXT") == ()
    for venue in ("KRX", "BROKER_COMPOSITE"):  # An unknown code gets the same answer there.
        assert meritz.fails(meritz_trades(monkeypatch, [], venue)[1]).detail == "data: NoTrades"
        meritz.replies(monkeypatch, meritz.answer([]))
        assert meritz.fails(reader("meritz").fetch_minute_ohlcv, CODE, venue=venue).detail == "data: NoBars"


@pytest.mark.parametrize("call,row", [("fetch_trades", KRX_TRADE), ("fetch_minute_ohlcv", KRX_MINUTE)])
def test_an_empty_meritz_list_needs_a_readable_code(call, row, monkeypatch):
    for code in ("9999\0", "0000\0", "IGW50002"):
        meritz.replies(monkeypatch, meritz.answer([], code))
        with pytest.raises(kt.BrokerRejected):
            getattr(reader("meritz"), call)(CODE, venue="NXT")
    meritz.replies(monkeypatch, meritz.answer([row], "0000\0"))
    assert len(getattr(reader("meritz"), call)(CODE, venue="NXT")) == 1


@pytest.mark.parametrize("broker", ["kiwoom", "meritz"])
def test_other_markets_and_codes_send_nothing(broker, https):
    session = reader(broker)
    methods = [session.fetch_minute_ohlcv, session.fetch_trades]
    for method in [*methods, session.fetch_tick_ohlcv] if broker == "kiwoom" else methods:
        for venue in ("SOR", "", None, 1):
            with pytest.raises(kt.InvalidVenue):
                method(CODE, venue=venue)
        for symbol in (CODE + "_NX", CODE + "_AL", "KO"):
            with pytest.raises(kt.InvalidSymbol):
                method(symbol, venue="NXT")
    https.assert_not_called()
