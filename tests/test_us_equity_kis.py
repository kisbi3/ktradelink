"""ADR 0043, KIS. Synthetic values, every connection is a mock."""

from decimal import Decimal
from urllib.parse import parse_qsl, urlsplit

import pytest

import ktradelink as kt
from ktradelink import _public_client
from ktradelink.models import OrderBookLevel, Ticker
from tests.test_kiwoom_bundle import failure
from tests.test_public_fetch_ticker import HOSTS, body, client, connection, serve, token_body
from tests.test_us_equity import daily, ms
from tests.test_us_equity import https as https  # noqa: PLC0414

PRICE = {"rsym": "DNASNVDA", "base": "202.0400", "last": "201.4700", "tvol": "461734"}
DETAIL = {**PRICE, "open": "200.5000", "high": "203.0000", "low": "200.0000", "curr": "USD"}
RANK = {"pask1": "201.5000", "vask1": "3", "pbid1": "201.4000", "vbid1": "4"}
BAR = {"xymd": "20261222", "clos": "201.0000", "open": "200.0000", "high": "203.0000",
       "low": "199.0000", "tvol": "5"}
BLANK = {"rt_cd": "0", "output": {"rsym": "", "last": ""}}
REFUSED = {"rt_cd": "1", "msg_cd": "XXX00001", "msg1": "x"}


def one(row=DETAIL, **changes):
    return {"rt_cd": "0", "output": {**row, **changes}}


def listed(code, symbol="NVDA"):
    return one(rsym=f"D{code}{symbol}")


def book(head=DETAIL, **ranks):
    return {"rt_cd": "0", "output1": head, "output2": {**RANK, **ranks}}


def bars(*days, rsym="DNASNVDA", **changes):
    return {"rt_cd": "0", "output1": {"rsym": rsym, "nrec": str(len(days))},
            "output2": [{**BAR, "xymd": day, **changes} for day in days]}


def replies(monkeypatch, *payloads):
    connections = [connection(data=body(p)) for p in payloads]
    return serve(monkeypatch, connection(data=token_body("kis")), *connections), connections


def request(conn):
    conn.request.assert_called_once()
    (method, target), options = conn.request.call_args.args[:2], conn.request.call_args.kwargs
    headers, parts = {k.lower(): v for k, v in dict(options["headers"]).items()}, urlsplit(target)
    assert (method, headers["custtype"], options.get("body")) == ("GET", "P", None)
    folder, leaf = parts.path.rsplit("/", 1)
    assert folder == "/uapi/overseas-price/v1/quotations"
    return leaf, headers["tr_id"], dict(parse_qsl(parts.query, keep_blank_values=True))


def asked(conn):
    leaf, _, query = request(conn)
    return leaf, query["EXCD"], query["SYMB"]


@pytest.mark.parametrize("venue,code", [("NASDAQ", "NAS"), ("NYSE", "NYS"), ("AMEX", "AMS")])
@pytest.mark.parametrize("environment,row,leaf,tr_id,prices", [
    ("live", DETAIL, "price-detail", "HHDFS76200200", {"open": Decimal("200.5"), "high": Decimal(203), "low": Decimal(200)}),
    ("paper", PRICE, "price", "HHDFS00000300", {}),
])
def test_ticker(environment, row, leaf, tr_id, prices, venue, code, monkeypatch):
    factory, (quote,) = replies(monkeypatch, one(row, rsym=f"D{code}NVDA"))
    ticker = client("kis", environment).fetch_ticker("NVDA", venue=venue)
    assert request(quote) == (leaf, tr_id, {"AUTH": "", "EXCD": code, "SYMB": "NVDA"})
    assert {(c.args[0], c.kwargs["port"]) for c in factory.call_args_list} == {HOSTS["kis", environment]}
    assert ticker == Ticker("NVDA", venue, "kis", Decimal("201.47"), volume=461734,
                            previous_close=Decimal("202.04"), **prices)
    assert ticker.currency == "USD"


@pytest.mark.parametrize("change,detail", [
    ({"rsym": "DNASAMD"}, "rsym: SymbolMismatch"), ({"rsym": "DNYSNVDA"}, "rsym: SymbolMismatch"),
    ({"rsym": ""}, "rsym: MissingField"), ({"curr": "HKD"}, "curr: UnexpectedCurrency"),
    ({"curr": ""}, "curr: MissingField"), ({"last": "0.0000"}, "last: ZeroPrice"),
    ({"last": ""}, "last: MissingField"), ({"last": "1,000"}, "last: InvalidNumber"),
])
def test_an_unclear_ticker_is_refused(change, detail, monkeypatch):
    replies(monkeypatch, one(**change))
    assert failure(client("kis").fetch_ticker, "NVDA", venue="NASDAQ").detail == detail


TEN = {f"{name}{rank}": str(value) for rank in range(1, 11) for name, value in (
    ("pask", 200 + rank), ("vask", rank), ("pbid", 200 - rank), ("vbid", 7))}


@pytest.mark.parametrize("ranks,limit,size", [
    ({}, None, 1), (TEN, None, 10), (TEN, 3, 3), (dict.fromkeys(RANK, "0"), None, 0)])
def test_book(ranks, limit, size, monkeypatch):
    _, (quote,) = replies(monkeypatch, book(**ranks))
    result = client("kis").fetch_order_book("NVDA", venue="NASDAQ", limit=limit)
    assert request(quote) == ("inquire-asking-price", "HHDFS76200100", {"AUTH": "", "EXCD": "NAS", "SYMB": "NVDA"})
    assert (result.venue, len(result.asks), len(result.bids)) == ("NASDAQ", size, size)
    if not ranks:
        assert result.asks == (OrderBookLevel(Decimal("201.5"), 3),)
        assert result.bids == (OrderBookLevel(Decimal("201.4"), 4),)


@pytest.mark.parametrize("data", [
    book(pask1=""), book(vask1=None), book(pbid1="0.0000"), book(pask3="203", vask3="1"),
    book({**DETAIL, "rsym": "DNASAMD"}), book({**DETAIL, "curr": "KRW"}),
    {"rt_cd": "0", "output1": DETAIL}, {"rt_cd": "0", "output1": DETAIL, "output2": {}},
])
def test_a_broken_book_is_refused(data, monkeypatch):
    replies(monkeypatch, data)
    assert failure(client("kis").fetch_order_book, "NVDA", venue="NASDAQ").reason == "quote_rejected_by_decoder"


@pytest.mark.parametrize("environment", ["live", "paper"])
def test_daily(environment, monkeypatch):
    _, (quote,) = replies(monkeypatch, bars("20261222", "20261221", "20261215"))
    result = daily(client("kis", environment))
    assert request(quote) == ("dailyprice", "HHDFS76240000", {
        "AUTH": "", "EXCD": "NAS", "SYMB": "NVDA", "GUBN": "0", "BYMD": "20261222", "MODP": "1"})
    assert [bar.session_date for bar in result] == ["2026-12-21", "2026-12-22"]
    last = result[-1]
    assert (last.timestamp, last.open, last.high, last.low, last.close, last.volume) == (
        ms("20261222"), *map(Decimal, (200, 203, 199, 201)), 5)


@pytest.mark.parametrize("data,reason", [
    (bars("20261222", "20261217"), "daily_coverage_unproven"), (bars(), "daily_coverage_unproven"),
    (bars("20261223", "20261215"), "daily_page_dates_invalid"),
    *((data, "quote_rejected_by_decoder") for data in (
        bars("20261222", "20261222", "20261215"), bars("20261322", "20261215"),
        bars("20261215", low="0.0000"), bars("20261215", clos=""), bars("20261215", rsym="DNASAMD"))),
])
def test_daily_problems(data, reason, monkeypatch):
    replies(monkeypatch, data)
    assert failure(daily, client("kis")).reason == reason


@pytest.mark.parametrize("miss", [BLANK, one(last="0.0000"), one(last="0")])
@pytest.mark.parametrize("misses,code,venue", [(0, "NAS", "NASDAQ"), (1, "NYS", "NYSE"), (2, "AMS", "AMEX")])
def test_us_asks_each_exchange_and_remembers_for_a_day(misses, code, venue, miss, monkeypatch):
    hit, clock = listed(code), _public_client.monotonic_ns
    _, sent = replies(monkeypatch, *[miss] * misses, hit, hit, hit, *[miss] * misses, hit, hit)
    session = client("kis")
    assert [session.fetch_ticker("NVDA", venue="US").venue for _ in range(2)] == [venue] * 2
    search = [("price", c, "NVDA") for c in ("NAS", "NYS", "AMS")[:misses + 1]]
    quote = ("price-detail", code, "NVDA")
    assert [asked(c) for c in sent[:misses + 3]] == [*search, quote, quote]
    monkeypatch.setattr(_public_client, "monotonic_ns", lambda: clock() + 86_400_000_000_000)
    assert session.fetch_ticker("NVDA", venue="US").venue == venue
    assert [asked(c) for c in sent[misses + 3:]] == [*search, quote]


@pytest.mark.parametrize("payloads,cls,reason", [
    ([BLANK] * 3, kt.InvalidSymbol, "us_symbol_not_found"),
    # A publisher sample tests for this message next to a success code.
    ([{"rt_cd": "0", "msg1": "조회할 자료가 없습니다"}, one() | {"output": []}, one() | {"output": None}], kt.InvalidSymbol, "us_symbol_not_found"),
    # Any refusal ends the search. No KIS code for a wrong exchange is published.
    ([REFUSED], kt.BrokerRejected, "quote_status_not_success"),
    ([BLANK, REFUSED], kt.BrokerRejected, "quote_status_not_success"),
    ([one(rsym="DNASAMD")], kt.ResponseSchemaError, "quote_rejected_by_decoder"),
    *(([one(last=bad)], kt.ResponseSchemaError, "quote_rejected_by_decoder")
      for bad in ("garbage", "-2", True, " ", [], "1e3")),
    ([{"rt_cd": "0", "output": {"rsym": "DNASNVDA"}}], kt.ResponseSchemaError, "quote_rejected_by_decoder"),
    ([{**REFUSED, "msg_cd": "EGW00201"}], kt.RateLimitExceeded, "broker_rate_limit_exceeded"),
])
def test_lookup_problems(payloads, cls, reason, monkeypatch):
    factory, _ = replies(monkeypatch, *payloads)
    error = failure(client("kis").fetch_ticker, "NVDA", venue="US")
    assert (type(error), error.reason, factory.call_count) == (cls, reason, 1 + len(payloads))


def test_the_whole_key_names_the_symbol(monkeypatch):
    """DNYSNASA is NASA on NYSE. It ends in NASA, but it is not A on NASDAQ."""
    other = {"rsym": "DNYSNASA"}
    for data, call in ((one(**other), "fetch_ticker"), (book({**DETAIL, **other}), "fetch_order_book")):
        replies(monkeypatch, data)
        assert failure(getattr(client("kis"), call), "A", venue="NASDAQ").detail == "rsym: SymbolMismatch"
        factory, _ = replies(monkeypatch, one(**other))
        assert failure(getattr(client("kis"), call), "A", venue="US").detail == "rsym: SymbolMismatch"
        assert factory.call_count == 2
    replies(monkeypatch, bars("20261215", rsym="DNYSNASA"))
    error = failure(client("kis").fetch_ohlcv, "A", "1d", ms("20261216"), until=ms("20261223"),
                    venue="NASDAQ", adjustment="adjusted", session="extended")
    assert error.detail == "rsym: SymbolMismatch"


@pytest.mark.parametrize("key,known", [("DNASNVDA", True), ("RNASNVDA", True), ("NASNVDA", False),
                                       ("XDNASNVDA", False), ("DNASNVDA ", False), ("dNASNVDA", False)])
def test_only_the_published_key_letters_are_known(key, known, monkeypatch):
    replies(monkeypatch, one(rsym=key))
    if known:
        assert client("kis").fetch_ticker("NVDA", venue="NASDAQ").symbol == "NVDA"
    else:
        assert failure(client("kis").fetch_ticker, "NVDA", venue="NASDAQ").detail == "rsym: SymbolMismatch"


@pytest.mark.parametrize("bad,reason", [
    (lambda: connection(429, body({"rt_cd": "1", "msg_cd": "OTHER"})), "http_rate_limited"),
    (lambda: connection(403, b""), "http_forbidden"),
    (lambda: connection(200, b"<html>busy</html>"), "broker_answered_with_web_page"),
    (lambda: connection(200, b'{"rt_cd":"0","output":'), "quote_response_not_a_json_object"),
])
def test_a_terminal_answer_ends_the_search_and_is_not_kept(bad, reason, monkeypatch):
    hit = listed("NAS")
    factory = serve(monkeypatch, connection(data=token_body("kis")), bad(),
                    *(connection(data=body(p)) for p in (hit, hit)))
    session = client("kis")
    assert failure(session.fetch_ticker, "NVDA", venue="US").reason == reason
    assert factory.call_count == 2
    assert session.fetch_ticker("NVDA", venue="US").venue == "NASDAQ"  # Asked again from the start.
    assert factory.call_count == 4


def test_a_class_share_is_sent_with_a_slash_and_keeps_its_name(monkeypatch):
    hit, given = listed("NYS", "BRK/B"), ["BRK/B", "BRK.B", "ABR-D"]
    _, sent = replies(monkeypatch, BLANK, hit, hit, book({**DETAIL, "rsym": "DNYSBRK/B"}),
                      bars("20261222", "20261215", rsym="DNYSBRK/B"), *(listed("NYS", s) for s in given))
    session = client("kis")
    window = {"until": ms("20261223"), "adjustment": "adjusted", "session": "extended"}
    results = [session.fetch_ticker("BRK.B", venue="US"), session.fetch_order_book("BRK.B", venue="US"),
               *session.fetch_ohlcv("BRK.B", "1d", ms("20261216"), venue="US", **window)]
    assert [(r.symbol, r.venue) for r in results] == [("BRK.B", "NYSE")] * 3
    # A named exchange sends the symbol as given.
    assert [session.fetch_ticker(s, venue="NYSE").symbol for s in given] == given
    assert [asked(c)[2] for c in sent] == ["BRK/B"] * 5 + given


def test_refusals_and_guards(https, monkeypatch):
    for symbol in ("ABR-D", "BRK/B", "BRKb"):
        error = failure(client("kis").fetch_ticker, symbol, venue="US")
        assert (type(error), error.reason) == (kt.InvalidSymbol, "us_symbol_spelling_unverified")
    for venue in ("US", "NASDAQ"):
        error = failure(client("kis", "paper").fetch_order_book, "NVDA", venue=venue)
        assert (type(error), error.reason) == (kt.UnsupportedCapability, "venue_not_supported")
    https.assert_not_called()
    replies(monkeypatch, REFUSED)
    assert type(failure(client("kis").fetch_ticker, "NVDA", venue="NASDAQ")) is kt.BrokerRejected
