"""ADR 0042. Synthetic values only. Every HTTPS connection is a mock."""

import asyncio
import http.client
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

import ktradelink as kt
from ktradelink import _https_transport as transport
from ktradelink._pacing import SharedRequestBudget, _policy
from ktradelink._us_equity import is_us_symbol, plan_us
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.diagnostics import diagnose
from ktradelink.engine import BrokerEngine
from ktradelink.models import Candle, OrderBookLevel, Ticker
from tests.test_kiwoom_bundle import OK, client, failure, reply, sent
from tests.test_public_fetch_ohlcv import KEY, SECRET, token

BASE = {**OK, "stex_tp": "ND", "stk_cd": "NVDA"}
QUOTE = {**BASE, "curr_unit": "USD", "cur_prc": "-201.4700", "acc_trde_qty": "461734",
         "base_close_pric": "202.0400", "open_pric": "", "high_pric": "+203.0000", "low_pric": "-200.0000"}
BAR = {"cur_prc": "201.3612", "acc_trde_qty": "431663", "open_pric": "200.0400",
       "high_pric": "200.0400", "low_pric": "200.0400", "dt": "20261222"}
NEW_YORK = ZoneInfo("America/New_York")


@pytest.fixture(autouse=True)
def https(monkeypatch):
    factory = MagicMock(side_effect=AssertionError("unexpected HTTPS connection"))
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: 1798815600000)
    return factory


def book(depth=10, **changes):
    data = dict(BASE)
    for rank in range(1, 11):
        used = rank <= depth
        data |= {f"sel_{rank}bid": f"+{100 + rank}.5000" if used else "",
                 f"buy_{rank}bid": f"-{100 - rank}.2500" if used else "0.0000",
                 f"sel_{rank}bid_req": str(rank) if used else "", f"buy_{rank}bid_req": "0"}
    return data | changes


def bars(*days, **changes):
    return {**OK, "result_list": [{**BAR, "dt": day, **changes} for day in days]}


def ms(day):
    return int(datetime.strptime(day, "%Y%m%d").replace(tzinfo=NEW_YORK).timestamp() * 1000)


def daily(connected, since="20261216", until="20261223", **options):
    return connected.fetch_ohlcv("NVDA", "1d", ms(since), until=ms(until),
                               **({"venue": "NASDAQ", "adjustment": "adjusted", "session": "extended"} | options))


@pytest.mark.parametrize("venue,code", [("NASDAQ", "ND"), ("NYSE", "NY"), ("AMEX", "NA")])
def test_ticker_sends_the_named_exchange_and_reads_dollars(venue, code, https):
    quote = reply({**QUOTE, "stex_tp": code}, "usa20100")
    https.side_effect = [token(), quote]
    ticker = client().fetch_ticker("NVDA", venue=venue)
    assert sent(quote) == (("POST", "/api/us/mrkcond"), "usa20100", {"stex_tp": code, "stk_cd": "NVDA"})
    assert ticker == Ticker("NVDA", venue, "kiwoom", Decimal("201.4700"), high=Decimal("203"),
                            low=Decimal("200"), previous_close=Decimal("202.04"), volume=461734)
    assert (ticker.open, ticker.currency) == (None, "USD")


def test_korean_values_stay_in_won():
    assert Ticker("005930", "KRX", "kiwoom", Decimal(1)).currency == "KRW"


@pytest.mark.parametrize("change,detail", [
    ({"stex_tp": "NY"}, "stex_tp: ExchangeMismatch"), ({"stex_tp": ""}, "stex_tp: MissingField"),
    ({"curr_unit": "KRW"}, "curr_unit: UnexpectedCurrency"), ({"curr_unit": None}, "curr_unit: MissingField"),
    ({"cur_prc": ""}, "cur_prc: MissingField"), ({"cur_prc": "1,000"}, "cur_prc: InvalidNumber"),
    ({"acc_trde_qty": 5}, "acc_trde_qty: InvalidType"),
])
def test_an_unclear_ticker_is_refused(change, detail, https):
    https.side_effect = [token(), reply({**QUOTE, **change}, "usa20100")]
    error = failure(client().fetch_ticker, "NVDA", venue="NASDAQ")
    assert (error.reason, error.detail) == ("quote_rejected_by_decoder", detail)


@pytest.mark.parametrize("echo", ["AMD", "", None])
@pytest.mark.parametrize("method,data,api", [
    ("fetch_ticker", QUOTE, "usa20100"), ("fetch_order_book", book(), "usa20101")])
def test_another_symbol_is_refused(method, data, api, echo, https):
    https.side_effect = [token(), reply({**data, "stk_cd": echo}, api)]
    assert failure(getattr(client(), method), "NVDA", venue="NASDAQ").reason == "quote_symbol_unverified"


@pytest.mark.parametrize("depth,limit,size", [(10, None, 10), (10, 3, 3), (4, None, 4), (0, None, 0)])
def test_book_ranks(depth, limit, size, https):
    quote = reply(book(depth), "usa20101")
    https.side_effect = [token(), quote]
    result = client().fetch_order_book("NVDA", venue="NASDAQ", limit=limit)
    assert sent(quote)[1:] == ("usa20101", {"stex_tp": "ND", "stk_cd": "NVDA"})
    assert (len(result.asks), len(result.bids), result.currency) == (size, size, "USD")
    if size:
        assert result.asks[0] == OrderBookLevel(Decimal("101.5"), 1)
        assert result.bids[0] == OrderBookLevel(Decimal("99.25"), 0)


@pytest.mark.parametrize("change", [
    {"sel_5bid": "", "sel_5bid_req": "100"}, {"sel_5bid": "", "sel_5bid_req": ""},
    {"buy_2bid_req": ""}, {"sel_2bid": "+101.5000"},
])
def test_a_broken_book_is_refused(change, https):
    https.side_effect = [token(), reply(book(**change), "usa20101")]
    assert failure(client().fetch_order_book, "NVDA", venue="NASDAQ").reason == "quote_rejected_by_decoder"


def test_daily_bars_use_new_york_days_and_keep_values_as_sent(https):
    quote = reply(bars("20261222", "20261221", "20261215"), "usa06012", flag="Y",
                  key="AB  NVDA            20261215.000001")
    https.side_effect = [token(), quote]
    result = daily(client())
    assert sent(quote) == (("POST", "/api/us/chart"), "usa06012", {
        "stex_tp": "ND", "stk_cd": "NVDA", "strt_dt": "20261222", "upd_stkpc_tp": "1", "exrt_appl_tp": "0"})
    assert [bar.session_date for bar in result] == ["2026-12-21", "2026-12-22"]
    last = result[-1]
    assert (last.close, last.high, last.volume) == (Decimal("201.3612"), Decimal("200.04"), 431663)
    assert (last.timestamp, last.session, last.currency) == (1797915600000, "extended", "USD")


@pytest.mark.parametrize("day,hour", [("20260306", 5), ("20260309", 4), ("20261102", 5)])
def test_new_york_midnight_follows_daylight_saving(day, hour):
    bar = Candle("NVDA", "NYSE", "kiwoom", "1d", ms(day), f"{day[:4]}-{day[4:6]}-{day[6:]}",
                 *[Decimal(1)] * 4, 0, "adjusted", "extended")
    assert bar.timestamp % 86_400_000 == hour * 3_600_000


def test_the_price_order_rule_stays_for_korean_bars():
    fields = dict(open=Decimal(2), high=Decimal(2), low=Decimal(2), close=Decimal(3), volume=0,
                  adjustment="adjusted", session="regular")
    with pytest.raises(ValueError, match="OHLC"):
        Candle("005930", "KRX", "kiwoom", "1d", 1797865200000, "2026-12-22", **fields)


def test_daily_pages(https):
    session = client()
    https.side_effect = [token(), reply(bars("20261222", "20261217"), "usa06012", flag="Y", key="next")]
    error = failure(daily, session)
    assert type(error) is kt.IncompleteMarketData and error.reason == "daily_more_pages_indicated"
    for data, options, days in (
        (bars("20261222", "20261217"), {}, 2), (bars("20261222", "20261217"), {"limit": 1}, 1), (bars(), {}, 0),
    ):
        https.side_effect = [reply(data, "usa06012")]
        assert len(daily(session, **options)) == days
    for key in ("", "a,b", "a\n", "x" * 51):
        https.side_effect = [reply(bars("20261222"), "usa06012", flag="Y", key=key)]
        assert failure(daily, session).reason == "daily_continuation_invalid"
    https.side_effect = [reply(bars("20261223", "20261222"), "usa06012")]
    assert failure(daily, session).reason == "daily_page_dates_invalid"
    for data in (bars("20261222", "20261222"), bars("20261322"), bars("20261222", cur_prc=""), dict(OK)):
        https.side_effect = [reply(data, "usa06012")]
        assert failure(daily, session).reason == "quote_rejected_by_decoder"


def test_a_window_without_midnight_sends_nothing(https):
    start = ms("20261222")
    assert client().fetch_ohlcv("NVDA", "1d", start + 1, until=start + 2, venue="NASDAQ",
                                adjustment="adjusted", session="extended") == ()


@pytest.mark.parametrize("call,cls,reason", [
    (lambda c: c.fetch_ticker("nvda", venue="NASDAQ"), kt.InvalidSymbol, "invalid_us_symbol"),
    (lambda c: c.fetch_ticker("005930", venue="NASDAQ"), kt.InvalidSymbol, "invalid_us_symbol"),
    (lambda c: c.fetch_ticker(None, venue="NYSE"), kt.InvalidSymbol, "invalid_us_symbol"),
    (lambda c: c.fetch_ticker("NVDA"), kt.InvalidSymbol, "symbol_must_be_six_uppercase_alphanumerics"),
    (lambda c: c.fetch_ticker("005930", venue="ND"), kt.InvalidVenue, "unknown_venue"),
    (lambda c: c.fetch_ticker("005930", venue=["NASDAQ"]), kt.InvalidVenue, "unknown_venue"),
    (lambda c: c.fetch_ticker("NVDA", venue="NASDAQ", params={"a": 1}), kt.InvalidParameter, "params_not_supported"),
    (lambda c: c.fetch_order_book("NVDA", venue="NASDAQ", limit=11), kt.InvalidParameter,
     "order_book_limit_out_of_range"),
    (lambda c: daily(c, session="regular"), kt.UnsupportedCapability, "daily_route_not_enabled"),
    (lambda c: daily(c, adjustment="raw"), kt.UnsupportedCapability, "daily_route_not_enabled"),
    (lambda c: daily(c, until="20261215"), kt.InvalidParameter, "invalid_daily_interval_or_limit"),
    (lambda c: daily(c, limit=0), kt.InvalidParameter, "invalid_daily_interval_or_limit"),
    (lambda c: c.fetch_minute_ohlcv("NVDA", venue="NASDAQ"), kt.InvalidSymbol,
     "symbol_must_be_six_uppercase_alphanumerics"),
])
def test_invalid_requests_send_nothing(call, cls, reason, https):
    error = failure(call, client())
    assert (type(error), error.reason) == (cls, reason)
    assert diagnose(error).code in (reason, None)


@pytest.mark.parametrize("broker", ["kis", "ls", "db", "toss", "kiwoom", "meritz"])
def test_no_broker_sends_a_us_request_without_network_consent(broker, https):
    options = {"kis_expiry_timezone": timezone(timedelta(hours=9))} if broker == "kis" else {}
    session = kt.connect(broker, environment="live", credentials=kt.Credentials(KEY, SECRET), **options)
    for call in (session.fetch_ticker, session.fetch_order_book):
        assert type(failure(call, "NVDA", venue="NASDAQ")) is kt.NetworkDisabled
    assert type(failure(daily, session)) is kt.NetworkDisabled
    https.assert_not_called()


def test_a_refusal_names_its_code_and_a_wrong_response_id_fails(https):
    session = client()
    https.side_effect = [token(), reply({"return_code": 20, "return_msg": "[9999](x)"}, "usa20100")]
    assert failure(session.fetch_ticker, "NVDA", venue="NASDAQ").reason == "quote_status_not_success"
    https.side_effect = [reply(QUOTE, "ka10001")]
    assert failure(session.fetch_ticker, "NVDA", venue="NASDAQ").reason == "quote_api_id_mismatch"


def test_network_and_plan_guards(https):
    assert type(failure(client(enabled=False, account=False, orders=False).fetch_ticker, "NVDA",
                        venue="NASDAQ")) is kt.NetworkDisabled
    plan = plan_us("kiwoom", "paper", "fetch_ticker", "NVDA", "NASDAQ")
    with pytest.raises(transport.TransportError):
        transport.WireRequest(replace(plan, symbol="AMD"), plan.method, plan.origin, plan.path,
                              plan.query, (), None, "quote")
    assert json.loads(plan.json_body)["stk_cd"] == "NVDA"


def test_us_reads_have_their_own_pace():
    quote, chart = (_policy("kiwoom", "paper", "quote", f"/api/us/{name}") for name in ("mrkcond", "chart"))
    assert (quote, chart) == (("us_quote", 1200), ("us_chart", 1200))
    budget = SharedRequestBudget()
    for path in ("/api/us/mrkcond", "/api/us/chart", "/api/dostk/stkinfo"):
        assert budget.allows("kiwoom", "paper", "quote", path, reserve=True)
        assert not budget.allows("kiwoom", "paper", "quote", path)


@pytest.mark.parametrize("symbol,ok", [
    ("A", True), ("GOOGL", True), ("BRK.B", True), ("BRK/B", True), ("BRKb", True), ("ALL_pb", True), ("ABR-D", True), ("", False), ("A B", False),
    ("NVDA\n", False), ("nvda", False), ("NVDA,", False), ("A" * 13, False), ('A"', False), (1, False),
])
def test_symbol_grammar(symbol, ok):
    assert is_us_symbol(symbol) is ok


@pytest.mark.parametrize("environment,broker", [
    *(("live", broker) for broker in ("kis", "ls", "db", "toss", "kiwoom", "meritz")),
    ("paper", "kis"), ("paper", "kiwoom")])
def test_an_engine_opens_the_same_us_quotes_as_a_client(environment, broker, https):
    """The engine's own route check describes Korean venues, where fewer brokers have daily bars."""
    options = {"credentials": kt.Credentials(KEY, SECRET), "accept_unverified": True}
    if broker == "kis":
        options["kis_expiry_timezone"] = timezone(timedelta(hours=9))
    single = kt.connect(broker, environment=environment, **options)
    with BrokerEngine(environment=environment) as engine:
        engine.add_broker(broker, **options)
        for venue in ("NASDAQ", "US"):
            window = dict(since=ms("20261221"), until=ms("20261223"), venue=venue,
                          adjustment="adjusted", session="extended")
            for method, arguments in (("fetch_ticker", {"venue": venue}),
                                      ("fetch_order_book", {"venue": venue}), ("fetch_ohlcv", window)):
                expected = failure(getattr(single, method), "NVDA", **arguments)
                found = failure(getattr(engine, method), broker, "NVDA", **arguments)
                assert (type(found), found.reason) == (type(expected), expected.reason)
                paper_book = (environment, broker, method) == ("paper", "kis", "fetch_order_book")
                assert type(found) is (kt.UnsupportedCapability if paper_book else kt.NetworkDisabled)
        if broker in ("kis", "ls", "db", "toss"):
            error = failure(engine.fetch_ohlcv, broker, "005930", since=1, until=2, adjustment="adjusted")
            assert error.reason in ("broker_method_not_enabled", "broker_paper_route_unsupported")


def test_both_engines_read_us_quotes(https):
    options = {"credentials": kt.Credentials(KEY, SECRET), "allow_network": True,
               "accept_unverified": True}
    https.side_effect = [token(), reply(QUOTE, "usa20100")]
    with BrokerEngine(environment="paper") as engine:
        engine.add_broker("kiwoom", **options)
        assert engine.fetch_ticker("kiwoom", "NVDA", venue="NASDAQ").currency == "USD"

    async def read():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", **options)
            return await engine.fetch_ohlcv(
                "kiwoom", "NVDA", "1d", ms("20261222"), until=ms("20261223"), venue="NASDAQ",
                adjustment="adjusted", session="extended")
    https.side_effect = [token(), reply(bars("20261222"), "usa06012")]
    assert len(asyncio.run(read())) == 1
