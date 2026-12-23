"""ADR 0043, Toss OpenAPI 1.2.32. Synthetic values, every connection is a mock."""

from decimal import Decimal
from urllib.parse import parse_qsl, urlsplit

import pytest

import ktradelink as kt
from ktradelink import _public_client
from ktradelink.models import OrderBookLevel, Ticker
from tests.test_kiwoom_bundle import failure
from tests.test_public_db_toss import TOSS_TOKEN, _toss_client
from tests.test_public_fetch_ticker import body, connection, serve
from tests.test_us_equity import daily, ms
from tests.test_us_equity import https as https  # noqa: PLC0414

STOCK = {"symbol": "NVDA", "market": "NASDAQ", "status": "ACTIVE", "currency": "USD"}
PRICE = {"symbol": "NVDA", "timestamp": None, "lastPrice": "201.47", "currency": "USD"}
BAR = {"openPrice": "200", "highPrice": "203", "lowPrice": "199", "closePrice": "201",
       "volume": "5", "currency": "USD"}
ASKS = [{"price": "201.50", "volume": "3"}, {"price": "201.55", "volume": "9"}]
BIDS = [{"price": "201.40", "volume": "4"}, {"price": "201.35", "volume": "0"}]


def found(**changes):
    return {"result": [{**STOCK, **changes}]}


def price(**changes):
    return {"result": [{**PRICE, **changes}]}


def book(**changes):
    return {"result": {"timestamp": None, "currency": "USD", "asks": ASKS, "bids": BIDS, **changes}}


def bars(*stamps, more="2026-12-15T00:00:00-05:00", **changes):
    rows = [{"timestamp": s if "T" in s else f"{s}T00:00:00-05:00", **BAR, **changes} for s in stamps]
    return {"result": {"candles": rows, "nextBefore": more}}


def replies(monkeypatch, *payloads):
    connections = [connection(data=body(p)) for p in payloads]
    return serve(monkeypatch, connection(data=body(TOSS_TOKEN)), *connections), connections


def request(conn):
    conn.request.assert_called_once()
    (method, target), options = conn.request.call_args.args[:2], conn.request.call_args.kwargs
    parts = urlsplit(target)
    assert (method, options.get("body")) == ("GET", None)
    return parts.path, dict(parse_qsl(parts.query, keep_blank_values=True))


@pytest.mark.parametrize("asked", ["US", None])
@pytest.mark.parametrize("market,venue", [
    ("NASDAQ", "NASDAQ"), ("NYSE", "NYSE"), ("AMEX", "AMEX"), ("US_ETC", "US")])
def test_ticker(market, venue, asked, monkeypatch):
    factory, (lookup, quote) = replies(monkeypatch, found(market=market), price())
    ticker = _toss_client().fetch_ticker("NVDA", venue=asked or venue)
    assert request(lookup) == ("/api/v1/stocks", {"symbols": "NVDA"})
    assert request(quote) == ("/api/v1/prices", {"symbols": "NVDA"})
    assert {c.args[0] for c in factory.call_args_list} == {"openapi.tossinvest.com"}
    assert ticker == Ticker("NVDA", venue, "toss", Decimal("201.47"))
    assert (ticker.currency, ticker.open, ticker.volume) == ("USD", None, None)


@pytest.mark.parametrize("data,detail", [
    (price(symbol="AMD"), "symbol: SymbolMismatch"), (price(symbol=""), "symbol: MissingField"),
    (price(currency="KRW"), "currency: UnexpectedCurrency"), (price(currency=None), "currency: MissingField"),
    (price(lastPrice="0"), "lastPrice: ZeroPrice"), (price(lastPrice=""), "lastPrice: MissingField"),
    ({"result": []}, "result: UnexpectedCount"), ({"result": [PRICE, PRICE]}, "result: UnexpectedCount"),
])
def test_an_unclear_ticker_is_refused(data, detail, monkeypatch):
    replies(monkeypatch, found(), data)
    assert failure(_toss_client().fetch_ticker, "NVDA", venue="US").detail == detail


@pytest.mark.parametrize("data,reason,detail", [
    ({"result": []}, "us_symbol_not_found", None),
    ({"result": [STOCK, STOCK]}, "quote_rejected_by_decoder", "result: UnexpectedCount"),
    (found(symbol="AMD"), "quote_rejected_by_decoder", "symbol: SymbolMismatch"),
    (found(market="KOSPI"), "quote_rejected_by_decoder", "market: UnclearExchange"),
    (found(market=None), "quote_rejected_by_decoder", "market: MissingField"),
    ({"result": STOCK}, "quote_status_invalid", None),
    ({"error": {"requestId": "x", "code": "stock-not-found", "message": "x"}}, "quote_status_not_success",
     "error: stock-not-found"),
])
def test_lookup_problems_stop_before_the_quote(data, reason, detail, monkeypatch):
    factory, _ = replies(monkeypatch, data)
    error = failure(_toss_client().fetch_ticker, "NVDA", venue="US")
    assert (error.reason, error.detail, factory.call_count) == (reason, detail, 2)


def test_the_listing_is_compared_and_kept_for_a_day(monkeypatch):
    factory, sent = replies(monkeypatch, found(), price(), found(market="NYSE"), price())
    session, clock = _toss_client(), _public_client.monotonic_ns
    for delivery in ("RESPONSE_RECEIVED", "NOT_SENT"):
        error = failure(session.fetch_ticker, "NVDA", venue="NYSE")
        assert (type(error), error.reason) == (kt.InvalidSymbol, "us_symbol_not_found")
        assert error.delivery is kt.DeliveryState[delivery]
    assert session.fetch_ticker("NVDA", venue="NASDAQ").venue == "NASDAQ"
    assert factory.call_count == 3
    monkeypatch.setattr(_public_client, "monotonic_ns", lambda: clock() + 86_400_000_000_000)
    assert session.fetch_ticker("NVDA", venue="US").venue == "NYSE"
    assert [request(c)[0].rsplit("/", 1)[1] for c in sent] == ["stocks", "prices"] * 2


@pytest.mark.parametrize("venue", ["US", "NYSE"])
@pytest.mark.parametrize("symbol", ["BRK.B", "BRK-B", "BRK/B", "BRKb"])
def test_a_separator_sends_nothing(symbol, venue, https):
    error = failure(_toss_client().fetch_ticker, symbol, venue=venue)
    assert (type(error), error.reason) == (kt.InvalidSymbol, "us_symbol_spelling_unverified")
    https.assert_not_called()


@pytest.mark.parametrize("changes,limit,size", [({}, None, 2), ({}, 1, 1), ({"asks": ASKS[::-1]}, None, 2),
                                                ({"asks": ASKS[::-1]}, 1, 1), ({"asks": [], "bids": []}, None, 0)])
def test_book(changes, limit, size, monkeypatch):
    _, (_, quote) = replies(monkeypatch, found(), book(**changes))
    result = _toss_client().fetch_order_book("NVDA", venue="US", limit=limit)
    assert request(quote) == ("/api/v1/orderbook", {"symbol": "NVDA"})
    assert (result.venue, result.currency) == ("NASDAQ", "USD")
    assert result.asks == (OrderBookLevel(Decimal("201.5"), 3), OrderBookLevel(Decimal("201.55"), 9))[:size]
    assert result.bids == (OrderBookLevel(Decimal("201.4"), 4), OrderBookLevel(Decimal("201.35"), 0))[:size]


@pytest.mark.parametrize("changes", [
    {"currency": "KRW"}, {"asks": None}, {"bids": [{"price": "0", "volume": "1"}]},
    {"asks": [{"price": "201.50"}]}, {"asks": [ASKS[0], ASKS[0]]}, {"bids": BIDS[::-1]},
])
def test_a_broken_book_is_refused(changes, monkeypatch):
    replies(monkeypatch, found(), book(**changes))
    assert failure(_toss_client().fetch_order_book, "NVDA", venue="US").reason == "quote_rejected_by_decoder"


@pytest.mark.parametrize("stamps,since,until,before,days", [
    (("2026-12-22", "2026-12-21T05:00:00Z", "2026-12-15T14:00:00+09:00"), "20261216", "20261223",
     "2026-12-22T00:00:00-05:00", ["2026-12-21", "2026-12-22"]),
    (("2026-07-02T00:00:00-04:00", "2026-07-01T13:00:00+09:00"), "20260701", "20260703",
     "2026-07-02T00:00:00-04:00", ["2026-07-01", "2026-07-02"]),
])
def test_daily(stamps, since, until, before, days, monkeypatch):
    _, (_, quote) = replies(monkeypatch, found(), bars(*stamps))
    result = daily(_toss_client(), since, until, venue="US")
    assert request(quote) == ("/api/v1/candles", {
        "symbol": "NVDA", "interval": "1d", "count": "200", "before": before, "adjusted": "true"})
    assert [bar.session_date for bar in result] == days
    last = result[-1]
    assert (last.timestamp, last.open, last.high, last.low, last.close, last.volume) == (
        ms(days[-1].replace("-", "")), *map(Decimal, (200, 203, 199, 201)), 5)


def test_a_null_next_page_proves_the_first_bar(monkeypatch):
    replies(monkeypatch, found(), bars("2026-12-22", more=None))
    assert len(daily(_toss_client())) == 1


ABSENT = bars("2026-12-22")
del ABSENT["result"]["nextBefore"]
FULL = ("2026-12-22", "2026-12-15")


@pytest.mark.parametrize("data,reason", [
    (bars("2026-12-22"), "daily_more_pages_indicated"), (ABSENT, "daily_more_pages_indicated"),
    (bars(more=None), "daily_coverage_unproven"), (bars("2026-12-23", *FULL), "daily_page_dates_invalid"),
    *((data, "quote_rejected_by_decoder") for data in (
        bars("2026-12-22T00:00:00+09:00"), bars("2026-12-22T00:00:00Z"), bars("2026-12-22T00:00:00"),
        bars("2026-07-02T00:00:00-05:00"), bars("2026-12-22T09:30:00-05:00"), bars("2026-12-22T"),
        bars("2026-12-22", *FULL), bars(*FULL, currency="KRW"), bars(*FULL, openPrice="0"),
        bars(*FULL, closePrice=""), {"result": {"nextBefore": None}})),
])
def test_daily_problems(data, reason, monkeypatch):
    replies(monkeypatch, found(), data)
    assert failure(daily, _toss_client()).reason == reason


@pytest.mark.parametrize("volume,quantity", [("5.0", 5), ("5.000", 5), ("5.5", None), (".0", None), ("5.", None)])
def test_a_volume_may_be_a_whole_decimal(volume, quantity, monkeypatch):
    replies(monkeypatch, found(), book(asks=[{"price": "201.50", "volume": volume}]))
    call = _toss_client().fetch_order_book
    if quantity is None:
        assert failure(call, "NVDA", venue="US").reason == "quote_rejected_by_decoder"
    else:
        assert call("NVDA", venue="US").asks[0].quantity == quantity
