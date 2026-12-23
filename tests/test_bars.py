"""ADR 0050 and 0053. Minute bars, tick bars and trades at Kiwoom and Meritz. Synthetic values, every connection is a mock."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink._bars import UNITS, plan_bars
from ktradelink._us_equity import plan_us
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.diagnostics import diagnose
from ktradelink.engine import BrokerEngine
from ktradelink.models import MinuteCandle, TickCandle, Trade
from tests import test_kiwoom_bundle as kiwoom
from tests import test_meritz_reads as meritz
from tests.test_meritz_client import credentials
from tests.test_meritz_history import sent
from tests.test_meritz_wire import setup_wire
from tests.test_public_fetch_ohlcv import KEY, SECRET, token
from tests.test_public_fetch_ticker import serve

CODE = "005930"
OK = kiwoom.OK
KST = timezone(timedelta(hours=9))
NEW_YORK = ZoneInfo("America/New_York")
BAR = kiwoom.BAR
US_BAR = {"cur_prc": "93.5200", "trde_qty": "24", "open_pric": "93.3000", "high_pric": "93.6000",
          "low_pric": "93.2000", "cntr_tm": "20261223012000", "bus_dt": "20261223"}
KRX_MINUTE = {"date": "20261223", "cntg_hour": "090500", "stck_prpr": 105, "acml_vol": 100,
              "cntg_vol": 7, "oprc": 100, "hprc": 110, "lprc": 90}
KRX_TRADE = {"prpr_hour": "151959", "stck_prpr": 105, "cntg_vol": 7, "acml_vol": 100, "askp": 106, "bidp": 105,
             "altn_exch_ssn_id": "", "altn_exch_board_id": "", "exch_code": ""}
US_MINUTE = {"korea_date": "20261223", "korea_hour": "000500", "oprc": "93.2000", "hprc": "93.3000",
             "lprc": "93.1000", "prpr": "93.2000", "cntg_vol": 7}
US_TRADE = {"hour": "000131", "korea_hour": "140131", "prpr": "93.5000", "cntg_vol": 50, "dcpn_cnt": 4}
US_BODY = {"stex_tp": "NY", "stk_cd": "KO", "upd_stkpc_tp": "1", "exrt_appl_tp": "0"}
https = kiwoom.https


def ms(zone, *moment):
    return int(datetime(2026, 12, *moment, tzinfo=zone).timestamp()) * 1000


def reader(broker):
    return kiwoom.client() if broker == "kiwoom" else meritz.client(allow_account=False)


# --- Kiwoom


def test_kiwoom_krx_ticks_keep_the_order_of_the_page(https):
    newest = [{**BAR, "cur_prc": price} for price in ("+103", "-102", "101")]
    older = {**BAR, "cntr_tm": "20261221195959", "trde_qty": ""}
    data = {**OK, "stk_cd": CODE, "last_tic_cnt": "4", "stk_tic_chart_qry": [*newest, older]}
    https.side_effect = [token(), conn := kiwoom.reply(data, "ka10079", flag="Y", key="NEXT")]
    bars = kiwoom.client().fetch_tick_ohlcv(CODE, 10)
    assert kiwoom.sent(conn) == (("POST", "/api/dostk/chart"), "ka10079", {
        "stk_cd": CODE, "tic_scope": "10", "upd_stkpc_tp": "1"})
    assert bars[1] == TickCandle(CODE, "KRX", "kiwoom", 10, ms(KST, 22, 9, 5), "09:05:00", Decimal(100),
                                 Decimal(110), Decimal(90), Decimal(101), 7, "adjusted")
    assert [(bar.close, bar.time) for bar in bars] == [
        (105, "19:59:59"), (101, "09:05:00"), (102, "09:05:00"), (103, "09:05:00")]
    assert bars[0].volume is None
    https.side_effect = [token(), kiwoom.reply(data, "ka10079")]
    assert kiwoom.client().fetch_tick_ohlcv(CODE, 10, limit=2) == bars[2:]


def test_kiwoom_us_minutes_are_new_york_time(https):
    data = {**OK, "result_list": [US_BAR, {**US_BAR, "cntr_tm": "20261222235900"}]}
    https.side_effect = [token(), conn := kiwoom.reply(data, "usa06011", flag="Y", key="NEXT")]
    bars = kiwoom.client().fetch_minute_ohlcv("KO", 45, venue="NYSE")
    assert kiwoom.sent(conn) == (("POST", "/api/us/chart"), "usa06011", {**US_BODY, "tic_scope": "45"})
    assert bars[1] == MinuteCandle("KO", "NYSE", "kiwoom", 45, ms(NEW_YORK, 23, 1, 20), Decimal("93.3"),
                                   Decimal("93.6"), Decimal("93.2"), Decimal("93.52"), 24, "adjusted")
    assert bars[0].timestamp == ms(NEW_YORK, 22, 23, 59)


def test_kiwoom_us_summer_time_is_one_hour_earlier(https):
    data = {**OK, "result_list": [{**US_BAR, "cntr_tm": "20260701093000"}]}
    https.side_effect = [token(), kiwoom.reply(data, "usa06011")]
    (bar,) = kiwoom.client().fetch_minute_ohlcv("KO", venue="NYSE")
    assert bar.timestamp == int(datetime(2026, 7, 1, 13, 30, tzinfo=UTC).timestamp()) * 1000


def test_kiwoom_us_end_date_is_a_new_york_day(https):
    times = ("20261223000000", "20261222235900", "20261222040000")
    data = {**OK, "result_list": [{**US_BAR, "cntr_tm": time} for time in times]}
    https.side_effect = [token(), conn := kiwoom.reply(data, "usa06011")]
    bars = kiwoom.client().fetch_minute_ohlcv("KO", venue="NYSE", until_date="2026-12-22")
    assert kiwoom.sent(conn)[2] == {**US_BODY, "strt_dt": "20261222", "tic_scope": "1"}
    assert [bar.timestamp for bar in bars] == [ms(NEW_YORK, 22, 4), ms(NEW_YORK, 22, 23, 59)]


@pytest.mark.parametrize("extra,ok", [
    ({"stk_cd": "KO", "stex_tp": "NY"}, True), ({"stk_cd": ""}, True), ({"stk_cd": "PEP"}, False),
    ({"stex_tp": "ND"}, False), ({"stk_cd": 5}, False)])
@pytest.mark.parametrize("method,api_id", [("fetch_minute_ohlcv", "usa06011"), ("fetch_tick_ohlcv", "usa06010")])
def test_kiwoom_us_bars_of_another_share_are_refused(https, method, api_id, extra, ok):
    https.side_effect = [token(), kiwoom.reply({**OK, **extra, "result_list": [US_BAR]}, api_id)]
    read = getattr(kiwoom.client(), method)
    if ok:
        assert len(read("KO", venue="NYSE")) == 1
    else:
        with pytest.raises(kt.ResponseSchemaError) as caught:
            read("KO", venue="NYSE")
        assert caught.value.detail == f"{next(iter(extra))}: SymbolMismatch"


def test_kiwoom_us_ticks_share_whole_minutes(https):
    data = {**OK, "result_list": [{**US_BAR, "cur_prc": "93.5300"}, US_BAR]}
    https.side_effect = [token(), conn := kiwoom.reply(data, "usa06010", flag="Y", key="NEXT")]
    bars = kiwoom.client().fetch_tick_ohlcv("KO", 30, venue="NYSE")
    assert kiwoom.sent(conn) == (("POST", "/api/us/chart"), "usa06010", {**US_BODY, "tic_scope": "30"})
    assert [(bar.close, bar.time, bar.timestamp) for bar in bars] == [
        (Decimal("93.52"), "01:20:00", ms(NEW_YORK, 23, 1, 20)),
        (Decimal("93.53"), "01:20:00", ms(NEW_YORK, 23, 1, 20))]


@pytest.mark.parametrize("change", [
    {"cntr_tm": "20261322090500"}, {"cntr_tm": "202612220905"}, {"cntr_tm": None}, {"cur_prc": ""},
    {"open_pric": "x"}, {"trde_qty": "1.5"}])
@pytest.mark.parametrize("method,args,field,api_id,row,options", [
    ("fetch_tick_ohlcv", (CODE,), "stk_tic_chart_qry", "ka10079", BAR, {}),
    ("fetch_tick_ohlcv", ("KO",), "result_list", "usa06010", US_BAR, {"venue": "NYSE"}),
    ("fetch_minute_ohlcv", ("KO",), "result_list", "usa06011", US_BAR, {"venue": "NYSE"})])
def test_one_bad_kiwoom_bar_rejects_the_page(change, method, args, field, api_id, row, options, https):
    https.side_effect = [token(), kiwoom.reply(
        {**OK, "stk_cd": args[0], field: [row, {**row, **change}]}, api_id)]
    assert type(kiwoom.failure(getattr(kiwoom.client(), method), *args, **options)) is kt.ResponseSchemaError


def test_kiwoom_answers_must_match_the_request(https):
    data = {**OK, "stk_cd": "000660", "stk_tic_chart_qry": [BAR]}
    https.side_effect = [token(), kiwoom.reply(data, "ka10079")]
    assert type(kiwoom.failure(kiwoom.client().fetch_tick_ohlcv, CODE)) is kt.ResponseSchemaError
    https.side_effect = [token(), kiwoom.reply({**data, "stk_cd": CODE}, "ka10080")]
    assert kiwoom.failure(kiwoom.client().fetch_tick_ohlcv, CODE).reason == "quote_api_id_mismatch"


# --- Meritz


@pytest.mark.parametrize("code", ["0000", meritz.DAMAGED])
def test_meritz_krx_minutes_use_the_reported_date(code, monkeypatch):
    page = [KRX_MINUTE, {**KRX_MINUTE, "cntg_hour": "090000"},
            {**KRX_MINUTE, "date": "20261222", "cntg_hour": "200000"}]
    _, reads = meritz.replies(monkeypatch, meritz.answer(page, code, tr_cont="1", tr_cont_key="x"))
    bars = reader("meritz").fetch_minute_ohlcv(CODE, 5)
    assert sent(reads[0]) == ("GET", "/market/v1/candles/minutes", {
        "mrkt_div_code": "J", "iscd": CODE, "hour_cls_code": "300"})
    assert [bar.timestamp for bar in bars] == [ms(KST, 22, 19, 55), ms(KST, 23, 8, 55), ms(KST, 23, 9)]
    assert bars[2] == MinuteCandle(CODE, "KRX", "meritz", 5, ms(KST, 23, 9), Decimal(100), Decimal(110),
                                   Decimal(90), Decimal(105), 7, "unspecified")


def test_meritz_trades_have_a_time_and_no_date(monkeypatch):
    krx = [KRX_TRADE, {**KRX_TRADE, "stck_prpr": 104}]
    usa = [US_TRADE, {**US_TRADE, "hour": "235824", "korea_hour": "135824", "prpr": "93.4000"}]
    _, reads = meritz.replies(monkeypatch, *(meritz.answer(page, tr_cont="1", tr_cont_key="x")
                                             for page in (krx, usa, krx)))
    with reader("meritz") as session:
        first = session.fetch_trades(CODE)
        second = session.fetch_trades("KO", venue="NYSE")
        assert session.fetch_trades(CODE, limit=1) == first[1:]
    assert first == tuple(Trade(CODE, "KRX", "meritz", Decimal(price), 7, "15:19:59", 100, "KRX", None)
                          for price in (104, 105))
    # Midnight in New York lies between the two. The order of the page stays.
    assert second == (
        Trade("KO", "NYSE", "meritz", Decimal("93.4"), 50, "23:58:24", None, None, None),
        Trade("KO", "NYSE", "meritz", Decimal("93.5"), 50, "00:01:31", None, None, None))
    assert (first[0].currency, second[0].currency) == ("KRW", "USD")
    assert [sent(conn) for conn in reads[:2]] == [
        ("GET", "/market/v1/trades/ticks", {"mrkt_div_code": "J", "iscd": CODE}),
        ("GET", "/market/v1/overseas/trades/ticks", {
            "mrkt_div_code": "OV", "mrkt_cls_code": "NY", "iscd": "KO", "dely_rltm_cls_code": "0"})]


@pytest.mark.parametrize("method,rows,detail", [
    ("fetch_minute_ohlcv", [], "data: NoBars"),
    ("fetch_trades", [], "data: NoTrades"),
    ("fetch_trades", None, "data: MissingField"),
    ("fetch_minute_ohlcv", [{k: v for k, v in KRX_MINUTE.items() if k != "date"}], "date: MissingField"),
    ("fetch_minute_ohlcv", [{**KRX_MINUTE, "date": "20261322"}], "cntg_hour: InvalidTimestamp"),
    ("fetch_minute_ohlcv", [KRX_MINUTE, KRX_MINUTE], "cntg_hour: DuplicateDate"),
    ("fetch_minute_ohlcv", [{**KRX_MINUTE, "lprc": 0}], "lprc: ZeroPrice"),
    ("fetch_trades", [{**KRX_TRADE, "prpr_hour": "240000"}], "prpr_hour: InvalidTimestamp"),
    ("fetch_trades", [{**KRX_TRADE, "prpr_hour": "15:19"}], "prpr_hour: InvalidTimestamp"),
    ("fetch_trades", [KRX_TRADE, {**KRX_TRADE, "stck_prpr": 0}], "stck_prpr: ZeroPrice"),
    ("fetch_trades", [{**KRX_TRADE, "cntg_vol": "x"}], "cntg_vol: InvalidNumber"),
])
def test_unclear_meritz_bars_are_refused(method, rows, detail, monkeypatch):
    meritz.replies(monkeypatch, meritz.answer(rows))
    error = meritz.fails(getattr(reader("meritz"), method), CODE)
    assert (type(error), error.detail) == (kt.ResponseSchemaError, detail)


KIWOOM = {  # Every new Kiwoom route: method, symbol, venue, rows, request ID, one row.
    "krx_minute": ("fetch_minute_ohlcv", CODE, "KRX", "stk_min_pole_chart_qry", "ka10080", BAR),
    "krx_tick": ("fetch_tick_ohlcv", CODE, "KRX", "stk_tic_chart_qry", "ka10079", BAR),
    "us_minute": ("fetch_minute_ohlcv", "KO", "NYSE", "result_list", "usa06011", US_BAR),
    "us_tick": ("fetch_tick_ohlcv", "KO", "NYSE", "result_list", "usa06010", US_BAR),
}
MERITZ = {
    "krx_minute": ("fetch_minute_ohlcv", CODE, "KRX", KRX_MINUTE),
    "krx_trade": ("fetch_trades", CODE, "KRX", KRX_TRADE),
    "us_minute": ("fetch_minute_ohlcv", "KO", "NYSE", US_MINUTE),
    "us_trade": ("fetch_trades", "KO", "NYSE", US_TRADE),
}


def kiwoom_page(https, route, rows, **options):
    method, symbol, venue, field, api_id, _ = KIWOOM[route]
    https.side_effect = [token(), kiwoom.reply({**OK, "stk_cd": symbol, field: rows}, api_id)]
    return lambda: getattr(kiwoom.client(), method)(symbol, venue=venue, **options)


def meritz_page(monkeypatch, route, rows, code="0000", **options):
    method, symbol, venue, _ = MERITZ[route]
    meritz.replies(monkeypatch, meritz.answer(rows, code))
    return lambda: getattr(reader("meritz"), method)(symbol, venue=venue, **options)


@pytest.mark.parametrize("route", ["us_minute", "us_tick"])
@pytest.mark.parametrize("skipped_or_repeated", ["20260308023000", "20260308020000", "20261101013000",
                                                 "20261101010000", "20261101015959"])
def test_a_new_york_time_without_one_instant_is_refused(route, skipped_or_repeated, https):
    call = kiwoom_page(https, route, [US_BAR, {**US_BAR, "cntr_tm": skipped_or_repeated}])
    assert kiwoom.failure(call).detail == "cntr_tm: InvalidTimestamp"


@pytest.mark.parametrize("route", ["us_minute", "us_tick"])
@pytest.mark.parametrize("label,utc", [
    ("20260308015959", (3, 8, 6, 59, 59)), ("20260308030000", (3, 8, 7, 0, 0)),
    ("20261101005959", (11, 1, 4, 59, 59)), ("20261101020000", (11, 1, 7, 0, 0))])
def test_the_hours_next_to_a_clock_change_are_clear(route, label, utc, https):
    (bar,) = kiwoom_page(https, route, [{**US_BAR, "cntr_tm": label}])()
    assert bar.timestamp == int(datetime(2026, *utc, tzinfo=UTC).timestamp()) * 1000


@pytest.mark.parametrize("route", ["krx_minute", "us_minute"])
@pytest.mark.parametrize("change", [{"cur_prc": ""}, {"open_pric": "x"}, {"high_pric": None}, {"trde_qty": "1.5"}])
def test_a_bad_bar_after_the_end_date_still_rejects_the_page(route, change, https):
    row = KIWOOM[route][-1]
    rows = [{**row, "cntr_tm": "20261223093000", **change}, {**row, "cntr_tm": "20261222093000"}]
    call = kiwoom_page(https, route, rows, until_date="2026-12-22", limit=1)
    assert type(kiwoom.failure(call)) is kt.ResponseSchemaError
    rows[0] |= row | {"cntr_tm": "20261223093000"}
    assert len(kiwoom_page(https, route, rows, until_date="2026-12-22")()) == 1


@pytest.mark.parametrize("route", KIWOOM)
def test_kiwoom_contradictions_are_refused_outside_the_limit_too(route, https):
    row = KIWOOM[route][-1]
    for change, detail in (({"high_pric": "1", "low_pric": "90"}, "high_pric: BelowLow"),
                           ({"trde_qty": "-1"}, "trde_qty: NegativeVolume")):
        call = kiwoom_page(https, route, [row, {**row, **change}], limit=1)
        assert kiwoom.failure(call).detail == detail
    # A sign shows the direction, a volume is optional and a close may lie outside high and low.
    signed = {**row, "cur_prc": "-500", "high_pric": "-110", "low_pric": "+90", "trde_qty": ""}
    (bar,) = kiwoom_page(https, route, [signed])()
    assert (bar.high, bar.low, bar.close, bar.volume) == (110, 90, 500, None)


@pytest.mark.parametrize("route", MERITZ)
def test_meritz_contradictions_are_refused_outside_the_limit_too(route, monkeypatch):
    row = MERITZ[route][-1]
    price = "stck_prpr" if route.startswith("krx") else "prpr"
    changes = [({price: -1}, f"{price}: NegativePrice"), ({"cntg_vol": -1}, "cntg_vol: NegativeVolume"),
               ({"cntg_vol": None}, "cntg_vol: MissingField"), ({"cntg_vol": ""}, "cntg_vol: MissingField")]
    if route.endswith("minute"):
        changes.append(({"hprc": 1, "lprc": 90}, "hprc: BelowLow"))
    for change, detail in changes:
        call = meritz_page(monkeypatch, route, [row, {**row, **change}], limit=1)
        assert meritz.fails(call).detail == detail
    missing = {key: value for key, value in row.items() if key != "cntg_vol"}
    assert meritz.fails(meritz_page(monkeypatch, route, [row, missing])).detail == "cntg_vol: MissingField"


@pytest.mark.parametrize("change,detail", [
    ({"exch_code": "2", "altn_exch_ssn_id": "42", "altn_exch_board_id": "G1"}, "exch_code: VenueMismatch"),
    ({"exch_code": "2"}, "exch_code: VenueMismatch"), ({"exch_code": 1}, "exch_code: InvalidType"),
    ({"altn_exch_ssn_id": "42"}, "altn_exch_ssn_id: VenueMismatch"),
    ({"altn_exch_board_id": "G1"}, "altn_exch_board_id: VenueMismatch")])
def test_a_trade_of_another_venue_is_never_a_krx_trade(change, detail, monkeypatch):
    call = meritz_page(monkeypatch, "krx_trade", [KRX_TRADE, {**KRX_TRADE, **change}], limit=1)
    assert meritz.fails(call).detail == detail


def test_a_trade_named_as_krx_is_accepted(monkeypatch):
    named = {**KRX_TRADE, "exch_code": "1", "altn_exch_ssn_id": "40", "altn_exch_board_id": "G4"}
    assert len(meritz_page(monkeypatch, "krx_trade", [named])()) == 1


@pytest.mark.parametrize("code", ["9999\0", "0000\0\0", "\0"])
@pytest.mark.parametrize("read", ["minute", "trade", "ticker"])
def test_a_damaged_code_is_accepted_for_domestic_quotes_only(code, read, monkeypatch):
    if read == "ticker":
        meritz.replies(monkeypatch, meritz.answer({"iscd": "KO", "prpr": "93.0000"}, code))
        error = meritz.fails(reader("meritz").fetch_ticker, "KO", venue="NYSE")
    else:
        error = meritz.fails(meritz_page(monkeypatch, f"us_{read}", [MERITZ[f"us_{read}"][-1]], code))
        assert len(meritz_page(monkeypatch, f"krx_{read}", [MERITZ[f"krx_{read}"][-1]], code)()) == 1
    assert error.stage == "quote" and error.reason != "quote_rejected_by_decoder"


@pytest.mark.parametrize("hour,korea,ok", [
    ("000131", "140131", True), ("000131", "130131", True), ("235959", "135959", True), ("110000", "000000", True),
    ("100000", "000000", True), ("000131", "120131", False), ("000131", "150131", False),
    ("000131", "140132", False), ("000131", "140231", False), ("000131", "000131", False),
    ("000131", "240000", False), ("000131", None, False)])
def test_both_clocks_of_a_us_trade_must_agree(hour, korea, ok, monkeypatch):
    row = {**US_TRADE, "hour": hour, "korea_hour": korea}
    call = meritz_page(monkeypatch, "us_trade", [row])
    if ok:
        assert [trade.time.replace(":", "") for trade in call()] == [hour]
    else:
        assert meritz.fails(call).detail.startswith("korea_hour: ")


# --- both


@pytest.mark.parametrize("broker,method,symbol,options", [
    (broker, method, symbol, options | venue)
    for symbol, venue, page in ((CODE, {}, 900), ("KO", {"venue": "NYSE"}, 100), ("KO", {"venue": "US"}, 100))
    for broker, method, options in (
        ("kiwoom", "fetch_tick_ohlcv", {"ticks": 7}), ("kiwoom", "fetch_tick_ohlcv", {"ticks": 60}),
        ("kiwoom", "fetch_tick_ohlcv", {"ticks": True}), ("kiwoom", "fetch_tick_ohlcv", {"ticks": "1"}),
        ("kiwoom", "fetch_tick_ohlcv", {"limit": 0}), ("kiwoom", "fetch_tick_ohlcv", {"limit": page + 1}),
        ("kiwoom", "fetch_minute_ohlcv", {"minutes": 7}), ("kiwoom", "fetch_minute_ohlcv", {"limit": page + 1}),
        ("kiwoom", "fetch_minute_ohlcv", {"until_date": "20261222"}),
        ("kiwoom", "fetch_trades", {"limit": 101 if page == 900 else 51}), ("kiwoom", "fetch_trades", {"limit": "1"}),
        ("meritz", "fetch_trades", {"limit": 0}), ("meritz", "fetch_trades", {"limit": 41}),
        ("meritz", "fetch_minute_ohlcv", {"minutes": 45}), ("meritz", "fetch_minute_ohlcv", {"limit": 41}),
        ("meritz", "fetch_minute_ohlcv", {"until_date": "2026-12-22"}))])
def test_other_options_send_nothing(broker, method, symbol, options, https):
    with pytest.raises(kt.InvalidParameter) as caught:
        getattr(reader(broker), method)(symbol, **options)
    reason = f"invalid_{UNITS[method]}_options"
    assert (caught.value.reason, diagnose(caught.value).code) == (reason, reason)
    https.assert_not_called()


@pytest.mark.parametrize("broker,method", [
    ("meritz", "fetch_tick_ohlcv"),
    *((broker, method) for broker in ("ls", "db", "toss") for method in UNITS)])
def test_a_method_that_a_broker_lacks_sends_nothing(broker, method, https):
    session = kt.connect(broker, environment="live", credentials=credentials() if broker == "meritz"
                         else kt.Credentials(KEY, SECRET))
    reason = f"{UNITS[method]}_route_not_enabled"
    for symbol, venue in ((CODE, "KRX"), ("KO", "NYSE"), ("KO", "US")):
        with pytest.raises(kt.UnsupportedCapability) as caught:
            getattr(session, method)(symbol, venue=venue)
        assert (caught.value.reason, diagnose(caught.value).code) == (reason, reason)
    https.assert_not_called()


PLANS = [
    ("kiwoom", lambda env: plan_bars("kiwoom", env, "tick", CODE, 30, limit=900)),
    ("kiwoom", lambda env: plan_bars("kiwoom", env, "minute", CODE, 45, until_date="2026-12-22")),
    ("kiwoom", lambda env: plan_us("kiwoom", env, "fetch_tick_ohlcv", "KO", "NYSE", size=10)),
    ("kiwoom", lambda env: plan_us("kiwoom", env, "fetch_minute_ohlcv", "KO", "NYSE", size=1,
                                   until_date="2026-12-22")),
    ("meritz", lambda env: plan_bars("meritz", env, "minute", CODE, 60)),
    ("kiwoom", lambda env: plan_bars("kiwoom", env, "tick", CODE, 1, venue="NXT")),
    ("kiwoom", lambda env: plan_bars("kiwoom", env, "trade", CODE, None, limit=100)),
    ("kiwoom", lambda env: plan_us("kiwoom", env, "fetch_trades", "KO", "NYSE", limit=50)),
    ("meritz", lambda env: plan_bars("meritz", env, "minute", CODE, 1, venue="BROKER_COMPOSITE")),
    ("meritz", lambda env: plan_bars("meritz", env, "trade", CODE, None, venue="NXT")),
    ("meritz", lambda env: plan_us("meritz", env, "fetch_trades", "KO", "NYSE")),
]


@pytest.mark.parametrize("change", [
    {"path": "/api/dostk/ordr"}, {"path": "/trading/v1/orders/buy"}, {"json_body": '{"stk_cd":"000660"}'},
    {"query": (("acno", "1"),)}, {"origin": "https://example.com"}, {"size": 2}, {"limit": 0}, {"venue": "KOSPI"}])
@pytest.mark.parametrize("broker,build", [pair for pair in PLANS if pair[0] == "meritz"])
def test_the_transport_accepts_only_planned_requests(broker, build, change):
    identity, provider, cache = setup_wire()
    cache.put(provider, provider.load(identity), access_token="TEST", expires_at_ms=200, now_ms=1)
    plan = build("live")
    assert wire.build_quote_request(plan, identity, provider, cache, now_ms=10).method == "GET"
    with pytest.raises(wire.TransportError):
        wire.build_quote_request(replace(plan, **change), identity, provider, cache, now_ms=10)


@pytest.mark.parametrize("broker,build", PLANS)
def test_a_plan_says_exactly_what_was_asked(broker, build):
    plan = build("live")
    if type(plan).__name__ == "BarPlan":
        again = plan_bars(plan.broker, "live", plan.unit, plan.symbol, plan.size, until_date=plan.until_date,
                          limit=plan.limit, venue=plan.venue)
    else:
        again = plan_us(plan.broker, "live", plan.quote_method, plan.symbol, plan.venue, limit=plan.limit,
                        size=plan.size, until_date=plan.until_date)
    assert again == plan


def test_no_bars_without_network_consent(https):
    for broker in ("kiwoom", "meritz"):
        session = kt.connect(broker, environment="live",
                             credentials=credentials() if broker == "meritz" else kt.Credentials(KEY, SECRET))
        for method in (session.fetch_minute_ohlcv, session.fetch_trades):
            for symbol, venue in ((CODE, "KRX"), ("KO", "NYSE")):
                with pytest.raises(kt.KTradeLinkError) as caught:
                    method(symbol, venue=venue)
                assert caught.value.reason == "network_not_enabled"
    https.assert_not_called()


def test_the_exchange_is_found_for_trades(monkeypatch):
    monkeypatch.setattr("ktradelink._public_client.sleep", lambda seconds: None)
    found = {"iscd": "KO", "prpr": "93.0000"}
    meritz.replies(monkeypatch, meritz.answer({"iscd": "", "prpr": "0.0000"}), meritz.answer(found),
                   meritz.answer([US_TRADE]))
    (trade,) = meritz.client().fetch_trades("KO", venue="US")
    assert (trade.symbol, trade.venue, trade.price) == ("KO", "NYSE", Decimal("93.5"))


def test_both_engines_pass_calls_on(monkeypatch):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("meritz-test", 0))
    options = dict(credentials=credentials(), allow_network=True, accept_unverified=True)
    meritz.replies(monkeypatch, meritz.answer([KRX_TRADE]), meritz.answer([KRX_MINUTE]))
    with BrokerEngine(environment="live") as engine:
        engine.add_broker("meritz", **options)
        assert engine.fetch_trades("meritz", CODE, limit=1)[0].time == "15:19:59"
        assert engine.fetch_minute_ohlcv("meritz", CODE)[0].timestamp == ms(KST, 23, 9, 4)
    meritz.replies(monkeypatch, meritz.answer([US_TRADE]))

    async def run():
        async with AsyncBrokerEngine(environment="live") as engine:
            engine.add_broker("meritz", **options)
            return await engine.fetch_trades("meritz", "KO", limit=5, venue="NYSE")
    assert asyncio.run(run())[0].time == "00:01:31"
    serve(monkeypatch)
