"""ADR 0055. Real-time quotes of KRX, NXT or both. Synthetic values. No server is contacted."""

import asyncio
import json

import pytest

import ktradelink as kt
from ktradelink._stream_wire import plan_stream, requests, subscriptions
from ktradelink.async_engine import AsyncBrokerEngine
from tests.test_public_fetch_ticker import QUOTE_BODIES
from tests.test_stream import (
    BOTH,
    K_TRADE,
    M_TRADE,
    TOKEN,
    Server,
    answers,
    fails,
    k_book,
    m_data,
    open_client,
    real,
    stream,
)
from tests.test_us_equity import client as kiwoom_client
from tests.test_us_equity import https as https  # noqa: PLC0414

CODE = "005930"
SCOPE = "KRX and NXT combined by the broker"
MARKETS = {"KRX": ("", "ohhts_stck_cntg"), "NXT": ("_NX", "ohhts_nxt_cntg"), "BROKER_COMPOSITE": ("_AL", "ohhts_unt_cntg")}
markets = pytest.mark.parametrize("venue", MARKETS)


def listing(broker, venue):
    return ((CODE, CODE + (MARKETS[venue][0] if broker == "kiwoom" else ""), venue),)


@markets
def test_the_request_names_the_market(venue):
    suffix, feed = MARKETS[venue]
    plan = plan_stream("kiwoom", "paper", listing("kiwoom", venue), BOTH)
    assert plan.path == "/api/dostk/websocket"
    assert requests(plan, TOKEN)[1][2]["data"] == [{"item": [CODE + suffix], "type": ["0B", "0D"]}]
    plan = plan_stream("meritz", "live", listing("meritz", venue), ("trades",))
    assert [(name, key) for name, key, _ in requests(plan, TOKEN)] == [(feed, CODE)]


def test_meritz_has_books_of_krx_only():
    for venue in ("NXT", "BROKER_COMPOSITE"):
        assert subscriptions("meritz", venue, ("trades",)) == 1
        assert subscriptions("meritz", venue, ("order_book",)) == subscriptions("meritz", venue, BOTH) == 0
        assert subscriptions("kiwoom", venue, BOTH) == 2


@pytest.mark.parametrize("venue,mark,market", [
    ("KRX", "KRX", "KRX"), ("KRX", "1", "KRX"), ("KRX", "", "KRX"), ("NXT", "NXT", "NXT"), ("NXT", "", "NXT"),
    ("BROKER_COMPOSITE", "KRX", "KRX"), ("BROKER_COMPOSITE", "NXT", "NXT"), ("BROKER_COMPOSITE", "", None)])
def test_kiwoom_quotes_of_each_market(venue, mark, market, monkeypatch):
    item = CODE + MARKETS[venue][0]
    Server(monkeypatch, [real("0B", {**K_TRADE, "9081": mark}, item), real("0D", k_book(), item)])
    with stream(listings=listing("kiwoom", venue)) as events:
        trade, book = events.read(2), events.read(2)
    assert (trade.symbol, trade.venue, trade.executed_on, trade.side, trade.currency) == (CODE, venue, market, "sell", "KRW")
    assert (book.symbol, book.venue, book.currency) == (CODE, venue, "KRW")
    assert book.scope_description == (SCOPE if venue == "BROKER_COMPOSITE" else None)


@pytest.mark.parametrize("venue,mark", [
    ("KRX", "NXT"), ("NXT", "KRX"), ("NXT", "1"), ("NXT", "2"), ("BROKER_COMPOSITE", "SOR"), ("BROKER_COMPOSITE", "2")])
def test_a_kiwoom_trade_of_another_market_ends_the_stream(venue, mark, monkeypatch):
    Server(monkeypatch, [real("0B", {**K_TRADE, "9081": mark}, CODE + MARKETS[venue][0])])
    with stream(listings=listing("kiwoom", venue)) as events:
        assert fails(events.read, 2).detail == "9081: VenueMismatch"


@pytest.mark.parametrize("asked", MARKETS)
@pytest.mark.parametrize("answered", MARKETS)
def test_quotes_of_another_subscription_end_the_stream(asked, answered, monkeypatch):
    if asked == answered:
        return
    for kind, row in (("0B", {**K_TRADE, "9081": ""}), ("0D", k_book())):
        Server(monkeypatch, [real(kind, row, CODE + MARKETS[answered][0])])
        with stream(listings=listing("kiwoom", asked)) as events:
            assert fails(events.read, 2).detail == "topic: NotSubscribed"
    Server(monkeypatch, [m_data(MARKETS[answered][1], M_TRADE)])
    with stream("meritz", listing("meritz", asked), ("trades",)) as events:
        assert fails(events.read, 2).detail == "topic: NotSubscribed"


@pytest.mark.parametrize("venue,more,market", [
    ("KRX", {}, "KRX"), ("NXT", {}, "NXT"), ("BROKER_COMPOSITE", {"exch_code": "1"}, "KRX"),
    ("BROKER_COMPOSITE", {"exch_code": "2"}, "NXT"), ("BROKER_COMPOSITE", {"exch_code": ""}, None),
    ("BROKER_COMPOSITE", {"exch_code": "9"}, None), ("BROKER_COMPOSITE", {}, None)])
def test_meritz_trades_of_each_market(venue, more, market, monkeypatch):
    feed = MARKETS[venue][1]
    expected = {**M_TRADE, **more, "hour_cls_code": "B"}  # Not a trade in any market.
    Server(monkeypatch, [m_data(feed, expected), m_data(feed, {**M_TRADE, **more})])
    with stream("meritz", listing("meritz", venue), ("trades",)) as events:
        trade = events.read(2)
        assert events.ignored == 1
    assert (trade.symbol, trade.venue, trade.executed_on, trade.side, trade.side_code) == (CODE, venue, market, "sell", "1")
    Server(monkeypatch, [m_data(feed, {**M_TRADE, **more, "shrn_iscd": "000660"})])
    with stream("meritz", listing("meritz", venue), ("trades",)) as events:
        assert fails(events.read, 2).detail == "shrn_iscd: UnexpectedSymbol"


@pytest.mark.parametrize("venue,code,ok", [
    ("KRX", "1", True), ("KRX", "2", False), ("NXT", "2", True), ("NXT", "1", False),
    ("KRX", "", True), ("NXT", "9", True)])
def test_a_meritz_feed_of_one_market_refuses_a_trade_of_the_other(venue, code, ok, monkeypatch):
    """Only the feed of both markets has the field. An unknown code there says nothing."""
    Server(monkeypatch, [m_data(MARKETS[venue][1], {**M_TRADE, "exch_code": code})])
    with stream("meritz", listing("meritz", venue), ("trades",)) as events:
        if ok:
            assert events.read(2).executed_on == venue
        else:
            assert fails(events.read, 2).detail == "exch_code: VenueMismatch"


@markets
@pytest.mark.parametrize("broker", ["kiwoom", "meritz"])
def test_the_client_checks_the_share_on_the_same_market(broker, venue, monkeypatch):
    server = Server(monkeypatch, [])
    client, asked = open_client(monkeypatch, broker)
    with client:
        client.stream([CODE], venue=venue, channels=("trades",)).close()
    assert asked == [(CODE, venue)]
    sent = json.loads(server.links[0].sent[-1])
    name = sent["data"][0]["item"][0] if broker == "kiwoom" else sent["body"]["tr_cd"]
    assert name == (CODE + MARKETS[venue][0] if broker == "kiwoom" else MARKETS[venue][1])


@pytest.mark.parametrize("venue", ["NXT", "BROKER_COMPOSITE"])
@pytest.mark.parametrize("options", [{}, {"channels": ("order_book",)}])
def test_a_missing_book_is_not_replaced_by_that_of_krx(venue, options, monkeypatch):
    server = Server(monkeypatch, [])
    client, asked = open_client(monkeypatch, "meritz")
    with client:
        error = fails(client.stream, [CODE], venue=venue, **options)
    assert (type(error), error.reason) == (kt.UnsupportedCapability, "stream_channel_not_enabled")
    assert not asked and not server.links


@pytest.mark.parametrize("symbol", [CODE + "_NX", CODE + "_AL", "KO"])
def test_the_market_is_not_part_of_the_symbol(symbol, monkeypatch):
    server = Server(monkeypatch, [])
    client, asked = open_client(monkeypatch)
    with client:
        for venue in MARKETS:
            assert type(fails(client.stream, [symbol], venue=venue)) is kt.InvalidSymbol
    assert not asked and not server.links


def test_a_share_that_is_not_on_nxt_is_refused_before_connecting(https, monkeypatch):
    pytest.importorskip("_ktradelink_native")
    server = Server(monkeypatch, [])
    asked = answers(https)  # Repeats the code but has no price for this market.
    monkeypatch.setitem(QUOTE_BODIES, "kiwoom", {**QUOTE_BODIES["kiwoom"], "cur_prc": ""})
    with kiwoom_client() as client:
        assert type(fails(client.stream, [CODE], venue="NXT")) is kt.ResponseSchemaError
    assert asked == ["token", "ka10001"] and not server.links


def test_the_async_engine_passes_the_market_on(monkeypatch):
    server = Server(monkeypatch, [real("0B", {**K_TRADE, "9081": "NXT"}, CODE + "_NX")])
    asked = []
    monkeypatch.setattr(kt.BrokerClient, "fetch_ticker", lambda self, symbol, venue="KRX": asked.append((symbol, venue)))
    monkeypatch.setattr(kt.BrokerClient, "_stream_token", lambda self: TOKEN)

    async def read():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", credentials=kt.Credentials("k", "s"), allow_network=True, accept_unverified=True)
            async with await engine.stream("kiwoom", [CODE], venue="NXT") as events:
                return await events.read(2)

    assert asyncio.run(read()).executed_on == "NXT"
    assert asked == [(CODE, "NXT")] and len(server.links) == 1
