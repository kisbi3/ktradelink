"""ADR 0047. Meritz order lookups and US minute bars. Synthetic values, every connection is a mock."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import parse_qsl, urlsplit

import pytest

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink._account import plan_account
from ktradelink._us_equity import plan_us
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.engine import BrokerEngine
from ktradelink.models import Fill, MinuteCandle, OpenOrder
from tests.test_meritz_client import MESSAGE, credentials
from tests.test_meritz_reads import answer, client, fails, replies
from tests.test_meritz_wire import setup_wire
from tests.test_public_fetch_ticker import serve

KST = timezone(timedelta(hours=9))
LOOKUPS = ("fetch_open_orders", "fetch_fills")
KRX = {"oder_no": 1234567, "orgl_oder_no": 0, "iscd": "A005930", "kor_issu_abwr_name": "가상전자",
       "deal_cls_code": "2", "odqt": 10, "oder_unpr": 71000, "total_cntg_qty": 4, "cntg_unpr": "70950.5",
       "ncnt_qty": 6, "oder_pros_sta_time": "09465523153500", "oder_pros_stat_cls_code": "1",
       "rctf_cncl_cls_code": "1", "oder_cls_code": "01"}
USA = {"oder_date": "20261222", "oder_no": 7654321, "orgl_oder_no": 7654320, "iscd": "ZZZQ.OQ",
       "ovrs_stck_mrkt_tr_cls_code": "01", "iscd_name": "가상전자", "ovrs_stck_symb_iscd": "ZZZQ",
       "ovrs_exch_vndr_idno": "0537", "oder_able_qty": 2, "rctf_cncl_cls_code": "1", "loan_dtl_type_code": "0000",
       "deal_cls_code": "1", "cncl_cnfr_qty": 0, "ovrs_stck_rfus_idnt_code": "", "ovrs_stck_rfus_reas": "",
       "loan_date": "", "loan_srno": 0,
       "seln_byov_clcd": "1", "aspr_type_code": "2", "odqt": 3, "ovrs_stck_oder_prc": "93.2500",
       "cntg_qty": 1, "cntg_crnc_prc": "93.3000", "cntg_camt": "93.3000", "ncnt_qty": 2,
       "oder_rctf_cncl_cls_code": "1",
       "oder_exec_ymdh": "2026-12-22 23:41:05", "ovrs_stck_oder_stat_cls_code": "0", "oder_cfee": "0.0700"}
BAR = {"korea_date": "20261223", "korea_hour": "000500", "oprc": "93.2126", "hprc": "93.2300",
       "lprc": "93.1900", "prpr": "93.2256", "cntg_vol": 21029, "acml_vol": 2569946}


def sent(conn):
    method, target = conn.request.call_args.args
    assert conn.request.call_args.kwargs["body"] is None
    return method, urlsplit(target).path, dict(parse_qsl(urlsplit(target).query))


def at(day, hour, minute):
    return int(datetime(2026, 12, day, hour, minute, tzinfo=KST).timestamp()) * 1000


def test_krx_orders_and_fills_of_today(monkeypatch):
    _, reads = replies(monkeypatch, answer([KRX], "5766"), answer([KRX], "5766"))
    # 23:59 on 22 December in Korea, and one minute later.
    moments = iter([at(22, 23, 59), at(23, 0, 0)])
    now = [0]
    monkeypatch.setattr("ktradelink._public_client._now_ms", lambda *a: now[0])
    monkeypatch.setattr(wire, "_wall_clock_ms", lambda: now[0])
    with client() as session:
        now[0] = next(moments)
        (order,) = session.fetch_open_orders("005930")
        now[0] = next(moments)
        (fill,) = session.fetch_fills()
    assert order == OpenOrder("meritz", "live", "1234567", None, "A005930", "005930", "가상전자", "buy", "매수",
                              "지정가", "접수", 10, 6, Decimal(71000), "094655")
    assert fill == Fill("meritz", "live", "1234567", None, "A005930", "005930", "가상전자", "buy", "매수",
                        "지정가", "접수", Decimal("70950.5"), 4, 10, 6, None, None, "094655")
    common = {"deal_cls_code": "0", "sort_stnd_code": "2"}
    assert [sent(c) for c in reads] == [
        ("GET", "/trading/v1/orders/history",
         {"oder_date": "20261222", "cntg_cls_code": "2", "iscd": "005930", **common}),
        ("GET", "/trading/v1/orders/history", {"oder_date": "20261223", "cntg_cls_code": "1", **common})]
    assert "1234567" not in repr((order, fill)) and "가상전자" not in repr((order, fill))


def test_us_orders_and_fills(monkeypatch):
    other = {**USA, "ovrs_stck_mrkt_tr_cls_code": "02"}
    _, reads = replies(monkeypatch, answer([other, USA], "5766"), answer([USA, other], "5766"))
    with client() as session:
        (order,), (fill,) = session.fetch_open_orders(venue="US"), session.fetch_fills(venue="US")
    assert order == OpenOrder("meritz", "live", "7654321", "7654320", "ZZZQ.OQ", "ZZZQ", "가상전자", "sell",
                              "매도정정", "지정가", "정상", 3, 2, Decimal("93.25"), "23:41:05", currency="USD",
                              date="20261222", venue="NASDAQ")
    assert fill == Fill("meritz", "live", "7654321", "7654320", "ZZZQ.OQ", "ZZZQ", "가상전자", "sell", "매도정정",
                        "지정가", "정상", Decimal("93.3"), 1, 3, 2, Decimal("0.07"), None, "23:41:05",
                        currency="USD")
    assert [sent(c) for c in reads] == [
        ("GET", "/trading/v1/overseas/orders/today", {"cntg_cls_code": code, "seln_byov_clcd": "0"})
        for code in "21"]


def test_a_code_without_a_published_name_is_kept(monkeypatch):
    strange = {**KRX, "deal_cls_code": "7", "rctf_cncl_cls_code": "3", "oder_cls_code": "99",
               "oder_pros_stat_cls_code": "8", "iscd": "Q500001X"}
    replies(monkeypatch, answer([strange], "5766"))
    (order,) = client().fetch_open_orders()
    assert (order.side, order.side_label, order.type_label, order.status, order.symbol) == (
        None, "7취소", "99", "8", None)


@pytest.mark.parametrize("method", LOOKUPS)
@pytest.mark.parametrize("venue", ["KRX", "US"])
def test_no_order_is_an_empty_list(method, venue, monkeypatch):
    for payload in (answer([], "5766"), {"rsp_cd": "5820", "rsp_msg": MESSAGE}):
        replies(monkeypatch, payload)
        assert getattr(client(), method)(venue=venue) == ()


@pytest.mark.parametrize("method,venue,change,detail", [
    ("fetch_open_orders", "KRX", {"oder_no": 0}, "oder_no: MissingField"),
    ("fetch_open_orders", "KRX", {"oder_no": 10**11}, "oder_no: InvalidNumber"),
    ("fetch_open_orders", "KRX", {"ncnt_qty": None}, "ncnt_qty: MissingField"),
    ("fetch_open_orders", "KRX", {"iscd": ""}, "iscd: MissingField"),
    ("fetch_fills", "KRX", {"total_cntg_qty": None}, "total_cntg_qty: MissingField"),
    ("fetch_fills", "KRX", {"cntg_unpr": ""}, "cntg_unpr: MissingField"),
    ("fetch_open_orders", "US", {"ovrs_stck_mrkt_tr_cls_code": ""}, "ovrs_stck_mrkt_tr_cls_code: MissingField"),
    ("fetch_fills", "US", {"cntg_qty": None}, "cntg_qty: MissingField"),
    ("fetch_fills", "US", {"cntg_crnc_prc": None}, "cntg_crnc_prc: MissingField"),
])
def test_an_unclear_row_fails_the_list(method, venue, change, detail, monkeypatch):
    row = KRX if venue == "KRX" else USA
    replies(monkeypatch, answer([row, {**row, **change}], "5766"))
    error = fails(getattr(client(), method), venue=venue)
    assert (error.reason, error.detail) == ("quote_rejected_by_decoder", detail)


def test_another_symbol_or_a_missing_list_is_refused(monkeypatch):
    replies(monkeypatch, answer([{**KRX, "iscd": "A000660"}], "5766"))
    assert fails(client().fetch_fills, "005930").detail == "iscd: SymbolMismatch"
    replies(monkeypatch, {"rsp_cd": "5766", "rsp_msg": MESSAGE, "tr_cont": "0"})
    assert fails(client().fetch_fills).detail == "data: MissingField"


@pytest.mark.parametrize("method", LOOKUPS)
@pytest.mark.parametrize("venue,row", [("KRX", KRX), ("US", USA)])
def test_part_of_a_list_is_never_returned(method, venue, row, monkeypatch):
    replies(monkeypatch, answer([row], "5762", tr_cont="1", tr_cont_key="x"))
    assert type(fails(getattr(client(), method), venue=venue)) is kt.IncompleteAccountData


def test_order_lookups_need_the_account_opt_in(monkeypatch):
    factory = serve(monkeypatch)
    for method in LOOKUPS:
        for venue in ("KRX", "US"):
            assert fails(getattr(client(allow_account=False), method), venue=venue).reason == (
                "account_access_not_enabled")
        assert fails(getattr(client(), method), "ZZZQ", venue="US").reason == "us_account_read_takes_no_symbol"
        assert type(fails(getattr(client(), method), "ZZZQ")) is kt.InvalidSymbol
    for options in ({}, {"day": "20261332"}, {"day": "2026-12-22"}, {"day": 20261222},
                    {"day": "20261222", "venue": "US"}):
        with pytest.raises(ValueError):
            plan_account("meritz", "live", "fetch_fills", **options)
    with pytest.raises(ValueError):
        plan_account("kiwoom", "paper", "fetch_fills", day="20261222")
    target = ("1234567", "KO", "US")
    for route in (("meritz", "live", "fetch_fills", "US"), ("meritz", "live", "fetch_open_orders", "KRX"),
                  ("kiwoom", "paper", "fetch_open_orders", "US")):
        with pytest.raises(ValueError):
            plan_account(*route[:3], venue=route[3], day="20261222" if route[3] == "KRX" else None, target=target)
    assert "1234567" not in repr(plan_account("meritz", "live", "fetch_open_orders", venue="US",
                                              target=target))
    factory.assert_not_called()


def test_minute_bars_start_where_the_label_minus_the_length_says(monkeypatch):
    page = [{**BAR, "korea_hour": hour} for hour in ("001000", "000500", "000000")]
    _, reads = replies(monkeypatch, answer(page, tr_cont="1", tr_cont_key="x "),
                       answer(page, tr_cont="1", tr_cont_key="x "))
    with client(allow_account=False) as session:
        bars = session.fetch_minute_ohlcv("KO", 5, venue="NYSE")
        assert session.fetch_minute_ohlcv("KO", 5, venue="NYSE", limit=2) == bars[1:]
    assert [bar.timestamp for bar in bars] == [at(22, 23, 55), at(23, 0, 0), at(23, 0, 5)]
    assert bars[0] == MinuteCandle(
        "KO", "NYSE", "meritz", 5, at(22, 23, 55), Decimal("93.2126"), Decimal("93.23"), Decimal("93.19"),
        Decimal("93.2256"), 21029, "unspecified")
    assert sent(reads[0]) == ("GET", "/market/v1/overseas/candles/minutes", {
        "mrkt_div_code": "OV", "mrkt_cls_code": "NY", "iscd": "KO", "dely_rltm_cls_code": "0",
        "hour_cls_code": "300"})


def test_minute_bars_find_the_exchange(monkeypatch):
    monkeypatch.setattr("ktradelink._public_client.sleep", lambda seconds: None)
    found = {"iscd": "KO", "prpr": "93.0000"}
    replies(monkeypatch, answer({"iscd": "", "prpr": "0.0000"}), answer(found), answer([BAR]))
    (bar,) = client().fetch_minute_ohlcv("KO", venue="US")
    assert (bar.symbol, bar.venue, bar.minutes) == ("KO", "NYSE", 1)


@pytest.mark.parametrize("rows,detail", [
    ([], "data: NoBars"), (None, "data: MissingField"), ([BAR, BAR], "korea_hour: DuplicateDate"),
    ([{**BAR, "korea_hour": "250000"}], "korea_hour: InvalidTimestamp"),
    ([{**BAR, "korea_date": "2026122", "korea_hour": "3000500"}], "korea_hour: InvalidTimestamp"),
    ([{**BAR, "korea_date": "202612230", "korea_hour": "00500"}], "korea_hour: InvalidTimestamp"),
    ([{**BAR, "korea_date": "2026-1223"}], "korea_hour: InvalidTimestamp"),
    ([{**BAR, "korea_date": None}], "korea_date: MissingField"),
    ([{**BAR, "prpr": "0.0000"}], "prpr: ZeroPrice"),
])
def test_unclear_minute_bars_are_refused(rows, detail, monkeypatch):
    replies(monkeypatch, answer(rows))
    assert fails(client().fetch_minute_ohlcv, "KO", venue="NYSE").detail == detail


@pytest.mark.parametrize("options", [
    {"minutes": 45}, {"minutes": 2}, {"minutes": True}, {"minutes": "1"}, {"limit": 0}, {"limit": 41},
    {"until_date": "2026-12-22"},
])
def test_other_minute_options_send_nothing(options, monkeypatch):
    factory = serve(monkeypatch)
    assert fails(client().fetch_minute_ohlcv, "KO", venue="NYSE", **options).reason == "invalid_minute_options"
    factory.assert_not_called()


def test_krx_minute_bars_stay_closed(monkeypatch):
    factory = serve(monkeypatch)
    assert fails(client().fetch_minute_ohlcv, "005930").reason == "minute_route_not_enabled"
    for broker, method, options in (("kiwoom", "fetch_minute_ohlcv", {"minutes": 1}),
                                    ("meritz", "fetch_ticker", {"minutes": 1}),
                                    ("meritz", "fetch_minute_ohlcv", {})):
        with pytest.raises(ValueError):
            plan_us(broker, "live", method, "KO", "NYSE", **options)
    factory.assert_not_called()


PLANS = {
    "orders": lambda: plan_account("meritz", "live", "fetch_open_orders", day="20261222"),
    "us_orders": lambda: plan_account("meritz", "live", "fetch_fills", venue="US"),
    "us_change": lambda: plan_account("meritz", "live", "fetch_open_orders", venue="US",
                                      target=("1234567", "KO", "NYSE")),
    "minutes": lambda: plan_us("meritz", "live", "fetch_minute_ohlcv", "KO", "NYSE", minutes=5),
}


@pytest.mark.parametrize("kind", PLANS)
@pytest.mark.parametrize("change", [
    {"path": "/trading/v1/orders/buy"}, {"path": "/trading/v1/overseas/orders/cancel"}, {"method": "POST"},
    {"query": (("acno", "1"),)}, {"environment": "paper"}, {"origin": "https://api.kiwoom.com"},
    {"json_body": "{}"},
])
def test_transport_accepts_only_these_requests(kind, change):
    identity, provider, cache = setup_wire()
    cache.put(provider, provider.load(identity), access_token="TEST", expires_at_ms=200, now_ms=1)
    plan = PLANS[kind]()
    assert wire.build_quote_request(plan, identity, provider, cache, now_ms=10).method == "GET"
    with pytest.raises(wire.TransportError):
        wire.build_quote_request(replace(plan, **change), identity, provider, cache, now_ms=10)


def test_both_engines_pass_the_calls_on(monkeypatch):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("meritz-test", 0))
    options = dict(credentials=credentials(), allow_network=True,
                   accept_unverified=True, allow_account=True)
    replies(monkeypatch, answer([USA], "5766"), answer([BAR]))
    with BrokerEngine(environment="live") as engine:
        engine.add_broker("meritz", **options)
        assert engine.fetch_fills("meritz", venue="US")[0].quantity == 1
        assert engine.fetch_minute_ohlcv("meritz", "KO", 1, venue="NYSE")[0].volume == 21029
    replies(monkeypatch, answer([USA], "5766"), answer([BAR]))

    async def run():
        async with AsyncBrokerEngine(environment="live") as engine:
            engine.add_broker("meritz", **options)
            return (await engine.fetch_open_orders("meritz", venue="US"),
                    await engine.fetch_minute_ohlcv("meritz", "KO", venue="NYSE"))
    orders, bars = asyncio.run(run())
    assert (orders[0].remaining, len(bars)) == (2, 1)


def test_never_more_than_the_newest_forty_minute_bars(monkeypatch):
    page = [{**BAR, "korea_hour": f"00{minute:02}00"} for minute in range(41)]
    replies(monkeypatch, answer(page), answer(page))
    with client(allow_account=False) as session:
        bars = session.fetch_minute_ohlcv("KO", 1, venue="NYSE")
        assert session.fetch_minute_ohlcv("KO", 1, venue="NYSE", limit=40) == bars
    assert len(bars) == 40 and bars[0].timestamp == at(23, 0, 0) and bars[-1].timestamp == at(23, 0, 39)
