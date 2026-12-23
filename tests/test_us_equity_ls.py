"""ADR 0043, LS. Answers have the published shapes with synthetic values. Every connection is a mock."""

import json
import time
from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink._pacing import _policy
from ktradelink.models import OrderBookLevel, Ticker
from tests.test_kiwoom_bundle import failure
from tests.test_public_fetch_ohlcv import KEY, SECRET
from tests.test_public_fetch_ticker import TOKEN_BODIES, body, connection
from tests.test_us_equity import daily, ms
from tests.test_us_equity import https as https  # noqa: PLC0414

HEAD = {"delaygb": "R", "keysymbol": "82NVDA", "exchcd": "82", "symbol": "NVDA"}
QUOTE = {**HEAD, "exchange": "0537", "suspend": "N", "sellonly": 0, "floatpoint": "4", "currency": "USD",
         "price": "201.4700", "sign": "5", "diff": "0.5700", "rate": "-0.28", "volume": 461734,
         "uplimit": "0.0000", "open": "200.5000", "high": "203.0000", "low": "200.0000"}
INFO = {**HEAD, "exchange": "0537", "exchange_name": "SYNTHETIC", "currency": "USD", "volume": 5,
        "pcls": "202.0400", "clos": "202.0400", "open": "200.5000"}
BAR = {"open": "200.0000", "high": "203.0000", "low": "199.0000", "close": "201.0000", "volume": 5,
       "amount": 1005, "jongchk": 0, "prtt_rate": "0.00", "pricechk": 0, "ratevalue": 0, "sign": "2"}
ZEROS = {**INFO, "exchange_name": "", "currency": "", "volume": 0, "pcls": "0", "clos": "0", "open": "0"}
BLANK = {**ZEROS, "symbol": "", "exchcd": ""}
SEPARATED = ["BRK.B", "BRK/B", "BRK-B", "BRKb", "ALL_pb"]


def reply(data):
    return connection(data=body(data))


def answer(tr, block, **more):
    return reply({f"{tr}OutBlock": block, **more, "rsp_cd": "00000", "rsp_msg": "x"})


def refused():
    return reply({"rsp_cd": "99999", "rsp_msg": "x"})


def book(depth=10, **changes):
    data = {**HEAD, "price": "100.0000", "jnilclose": "99.0000"}
    for rank in range(1, 11):
        used = rank <= depth
        data |= {f"offerho{rank}": f"{100 + rank}.5000" if used else "0.0000",
                 f"bidho{rank}": f"{100 - rank}.2500" if used else "0.0000", f"offercnt{rank}": "0",
                 f"offerrem{rank}": rank if used else 0, f"bidrem{rank}": 7 if used else 0}
    return data | changes


def bars(*days, head=HEAD, **changes):
    head = {**head, "cts_date": "20261201", "cts_info": "999999", "rec_count": len(days), "close": "0"}
    return answer("g3204", head, g3204OutBlock1=[{**BAR, "date": day, **changes} for day in days])


def client(https, *replies):
    https.side_effect = [reply(TOKEN_BODIES["ls"]), *replies]
    return kt.connect("ls", environment="live", credentials=kt.Credentials(KEY, SECRET), allow_network=True,
                      accept_unverified=True, rate_limit=False)


def sent(conn):
    conn.request.assert_called_once()
    (method, path), options = conn.request.call_args.args[:2], conn.request.call_args.kwargs
    headers = {k.lower(): v for k, v in dict(options["headers"]).items()}
    assert headers["content-type"] == "application/json; charset=utf-8"
    assert (headers["tr_cont"], headers["tr_cont_key"], headers["mac_address"]) == ("N", "", "")
    (block, fields), = json.loads(options["body"]).items()
    assert (method, block) == ("POST", headers["tr_cd"] + "InBlock")
    return path, headers["tr_cd"], fields


def asked(code="82"):
    return {"delaygb": "R", "keysymbol": f"{code}NVDA", "exchcd": code, "symbol": "NVDA"}


@pytest.mark.parametrize("venue,code", [("NASDAQ", "82"), ("NYSE", "81"), ("AMEX", "81")])
def test_ticker(venue, code, https):
    quote = answer("g3101", {**QUOTE, "exchcd": code})
    ticker = client(https, quote).fetch_ticker("NVDA", venue=venue)
    assert sent(quote) == ("/overseas-stock/market-data", "g3101", asked(code))
    assert ticker == Ticker("NVDA", venue, "ls", Decimal("201.47"), open=Decimal("200.5"), high=Decimal(203),
                            low=Decimal(200), volume=461734)
    assert (ticker.previous_close, ticker.currency) == (None, "USD")


@pytest.mark.parametrize("change,detail", [
    ({"symbol": "AMD"}, "symbol: SymbolMismatch"), ({"symbol": ""}, "symbol: MissingField"),
    ({"exchcd": "81"}, "exchcd: ExchangeMismatch"), ({"exchcd": None}, "exchcd: MissingField"),
    ({"currency": "HKD"}, "currency: UnexpectedCurrency"), ({"currency": ""}, "currency: MissingField"),
    ({"price": "0.0000"}, "price: ZeroPrice"), ({"price": ""}, "price: MissingField"),
    ({"price": "1,000"}, "price: InvalidNumber"),
])
def test_an_unclear_ticker_is_refused(change, detail, https):
    assert failure(client(https, answer("g3101", QUOTE | change)).fetch_ticker, "NVDA", venue="NASDAQ").detail == detail


@pytest.mark.parametrize("depth,limit,size", [(10, None, 10), (10, 3, 3), (4, None, 4), (0, None, 0)])
def test_book(depth, limit, size, https):
    quote = answer("g3106", book(depth, exchcd="81"))
    result = client(https, quote).fetch_order_book("NVDA", venue="AMEX", limit=limit)
    assert sent(quote) == ("/overseas-stock/market-data", "g3106", asked("81"))
    assert (len(result.asks), len(result.bids), result.venue) == (size, size, "AMEX")
    if size:
        assert result.asks[0] == OrderBookLevel(Decimal("101.5"), 1)
        assert result.bids[0] == OrderBookLevel(Decimal("99.25"), 7)


@pytest.mark.parametrize("change", [
    {"symbol": "AMD"}, {"exchcd": "81"}, {"offerho3": "0.0000"}, {"offerrem1": None}, {"bidho2": "99.2500"}])
def test_a_broken_book_is_refused(change, https):
    error = failure(client(https, answer("g3106", book(**change))).fetch_order_book, "NVDA", venue="NASDAQ")
    assert error.reason == "quote_rejected_by_decoder"


def test_daily(https):
    quote = bars("20261215", "20261221", "20261222")
    result = daily(client(https, quote))
    assert sent(quote) == ("/overseas-stock/chart", "g3204", asked() | {
        "sujung": "Y", "gubun": "2", "qrycnt": 500, "comp_yn": "N", "sdate": "20261202", "edate": "20261222",
        "cts_date": "", "cts_info": ""})
    assert [bar.session_date for bar in result] == ["2026-12-21", "2026-12-22"]
    last = result[-1]
    assert (last.timestamp, last.open, last.close, last.volume) == (ms("20261222"), Decimal(200), Decimal(201), 5)


@pytest.mark.parametrize("days,change,reason", [
    (["20261217", "20261222"], {}, "daily_coverage_unproven"), ([], {}, "daily_coverage_unproven"),
    (["20261215", "20261223"], {}, "daily_page_dates_invalid"),
    (["20261215", "20261215"], {}, "quote_rejected_by_decoder"),
    (["20261215"], {"close": "0"}, "quote_rejected_by_decoder"),
    (["20261215"], {"open": ""}, "quote_rejected_by_decoder"),
    (["20261215"], {"head": {**HEAD, "symbol": "AMD"}}, "quote_rejected_by_decoder"),
    (["20261215"], {"head": {**HEAD, "exchcd": "81"}}, "quote_rejected_by_decoder"),
])
def test_daily_problems(days, change, reason, https):
    assert failure(daily, client(https, bars(*days, **change))).reason == reason


@pytest.mark.parametrize("first", [lambda: answer("g3104", BLANK), lambda: answer("g3104", {**INFO, "pcls": 0.0})])
def test_us_moves_on_to_the_shared_code(first, https):
    miss, find = first(), answer("g3104", INFO | {"exchcd": "81"})
    quote = answer("g3101", QUOTE | {"exchcd": "81"})
    assert client(https, miss, find, quote).fetch_ticker("NVDA", venue="US").venue == "US"
    assert [sent(c)[1:] for c in (miss, find, quote)] == [
        ("g3104", asked()), ("g3104", asked("81")), ("g3101", asked("81"))]


def test_us_remembers_the_exchange_for_a_day(monkeypatch, https):
    find, again = answer("g3104", INFO), answer("g3104", INFO)
    session = client(https, find, answer("g3101", QUOTE), answer("g3106", book()), again, bars("20261216"))
    assert session.fetch_ticker("NVDA", venue="US").venue == "NASDAQ"
    assert session.fetch_order_book("NVDA", venue="US").venue == "NASDAQ"
    again.request.assert_not_called()
    later = time.monotonic_ns() + 86_400_000_000_000
    monkeypatch.setattr("ktradelink._public_client.monotonic_ns", lambda: later)
    assert [bar.venue for bar in daily(session, venue="US")] == ["NASDAQ"]
    assert sent(again) == sent(find) == ("/overseas-stock/market-data", "g3104", asked())


@pytest.mark.parametrize("answers,cls,reason", [
    ([lambda: answer("g3104", BLANK)] * 2, kt.InvalidSymbol, "us_symbol_not_found"),
    ([refused], kt.BrokerRejected, "quote_status_not_success"),
    ([lambda: answer("g3104", BLANK), refused], kt.BrokerRejected, "quote_status_not_success"),
    *(([lambda bad=bad: answer("g3104", {**INFO, "pcls": bad})], kt.ResponseSchemaError,
       "quote_rejected_by_decoder") for bad in ("garbage", "-2", True, -2.0)),
    ([lambda: answer("g3104", INFO | {"symbol": "AMD"})], kt.ResponseSchemaError, "quote_rejected_by_decoder"),
])
def test_an_unlisted_or_unclear_symbol(answers, cls, reason, https):
    error = failure(client(https, *(make() for make in answers)).fetch_ticker, "NVDA", venue="US")
    assert (type(error), error.reason, https.call_count) == (cls, reason, 1 + len(answers))


def test_an_echo_with_zero_prices_is_not_a_listing(https):
    found = [answer(tr, block | {"exchcd": "81"}) for tr, block in (("g3104", INFO), ("g3101", QUOTE))]
    assert client(https, answer("g3104", ZEROS), *found).fetch_ticker("NVDA", venue="US").venue == "US"


@pytest.mark.parametrize("symbol", SEPARATED)
@pytest.mark.parametrize("venue", ["US", "NYSE"])
def test_an_unpublished_spelling_is_never_sent(symbol, venue, https):
    session = client(https)
    for call in (session.fetch_ticker, session.fetch_order_book):
        assert failure(call, symbol, venue=venue).reason == "us_symbol_spelling_unverified"
    https.assert_not_called()


def test_published_pace():
    paths = ("/overseas-stock/market-data", "/overseas-stock/chart")
    assert [_policy("ls", "live", "quote", path) for path in paths] == [("quote", 100), ("us_chart", 1000)]


def test_prices_may_be_json_numbers(https):
    ticker = client(https, answer("g3101", {**QUOTE, "price": 283.82, "open": 281})).fetch_ticker("NVDA", venue="NASDAQ")
    assert (ticker.last, ticker.open) == (Decimal("283.82"), Decimal(281))
    long = client(https, answer("g3101", {**QUOTE, "price": 283.82000000000005}))
    assert failure(long.fetch_ticker, "NVDA", venue="NASDAQ").detail == "price: InvalidNumber"
