"""Compare sync and async reads using separate copies of the same synthetic replies."""

import asyncio
import http.client
from threading import Event
from unittest.mock import Mock

import pytest

import ktradelink as kt
from ktradelink import _token_codec
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.catalog import Listing
from ktradelink.engine import BrokerEngine
from ktradelink.models import Candle, Market, OrderBook, Ticker
from tests import test_load_markets as listings
from tests import test_public_fetch_ohlcv as daily
from tests import test_public_fetch_order_book as books
from tests.test_broker_engine import BROKERS, QUOTES, SYMBOL, TOKENS, add, response
from tests.test_public_fetch_ticker import NOW_MS, connection, serve


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(http.client, "HTTPSConnection", Mock(side_effect=AssertionError))
    monkeypatch.setattr("socket.create_connection", Mock(side_effect=AssertionError))
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: NOW_MS)


def compare(monkeypatch, broker, replies, method, *args, **kwargs):
    def outcome(error):
        assert error.__context__ is error.__cause__ is None
        return type(error), error.stage, error.delivery, error.reason

    async def run():
        async with AsyncBrokerEngine(environment="live") as engine:
            add(engine, broker)
            try:
                return await getattr(engine, method)(*args, **kwargs)
            except kt.KTradeLinkError as error:
                return outcome(error)

    def replay():
        # Each engine starts in a fresh synthetic process, as in conftest.
        # Replaying the same DB grant in one process must remain prohibited.
        monkeypatch.setattr(_token_codec, "_DB_ISSUED", _token_codec._DbIssueHistory())
        monkeypatch.setattr("ktradelink._https_transport._TOSS_TOKEN_WRITES", {})
        monkeypatch.setattr("ktradelink._https_transport._TOSS_QUOTE_WRITES", {})
        connections = replies()
        return connections, serve(monkeypatch, *connections)

    def check_writes():
        assert factory.call_count == len(wire)
        for conn in wire:
            conn.request.assert_called_once()
            conn.close.assert_called_once()

    wire, factory = replay()
    with BrokerEngine(environment="live") as engine:
        add(engine, broker)
        try:
            expected = getattr(engine, method)(*args, **kwargs)
        except kt.KTradeLinkError as error:
            expected = outcome(error)
    check_writes()
    wire, factory = replay()
    actual = asyncio.run(run())
    check_writes()
    assert actual == expected
    return actual


@pytest.mark.parametrize("broker", BROKERS)
def test_ticker_parity(monkeypatch, broker):
    pytest.importorskip("_ktradelink_native")
    result = compare(monkeypatch, broker, lambda: (response(TOKENS[broker]), response(QUOTES[broker])),
                     "fetch_ticker", broker, SYMBOL)
    assert type(result) is Ticker and result.broker == broker


def test_other_typed_reads(monkeypatch):
    pytest.importorskip("_ktradelink_native")
    broker = "kiwoom"

    def ticker():
        return response(TOKENS[broker]), response(QUOTES[broker])

    listing = Listing(broker, "live", "KOSPI", SYMBOL, "KRX")
    assert type(compare(monkeypatch, broker, ticker, "fetch_listing_ticker", listing)) is Ticker
    batch = compare(monkeypatch, broker, ticker, "fetch_tickers", SYMBOL, brokers=(broker,))
    assert type(batch[0].ticker) is Ticker
    book = compare(monkeypatch, broker, lambda: (books.token(broker), books.connection(
        books.payload(broker))), "fetch_order_book", broker, SYMBOL)
    assert type(book) is OrderBook
    bars = compare(monkeypatch, broker, lambda: (daily.token(), daily.connection(
        daily.page("20261103", "20261102"))), "fetch_ohlcv", broker, **daily.QUERY)
    assert type(bars[0]) is Candle
    markets = compare(monkeypatch, "toss", lambda: (listings.token(), listings.response(listings.ROW)),
                      "load_markets", "toss", market="KOSPI")
    assert type(markets[0]) is Market


@pytest.mark.parametrize("method", ["fetch_balance", "fetch_positions"])
def test_live_account_reads_never_write(monkeypatch, method):
    result = compare(monkeypatch, "kiwoom", tuple, method, "kiwoom")
    assert result[:3] == (kt.UnsupportedCapability, None, kt.DeliveryState.NOT_SENT)


@pytest.mark.parametrize("method", ["fetch_ticker", "fetch_order_book", "fetch_ohlcv"])
def test_invalid_request_never_writes(monkeypatch, method):
    extra = {"adjustment": "adjusted"} if method == "fetch_ohlcv" else {}
    result = compare(monkeypatch, "kiwoom", tuple, method, "kiwoom", "bad", **extra)
    assert result[:3] == (kt.InvalidSymbol, None, kt.DeliveryState.NOT_SENT)


@pytest.mark.parametrize("stage", ["token", "quote"])
@pytest.mark.parametrize("case,cls,delivery", [
    ("delay", kt.TransportError, kt.DeliveryState.UNKNOWN),
    ("disconnect", kt.TransportError, kt.DeliveryState.UNKNOWN),
    ("short", kt.TransportError, kt.DeliveryState.RESPONSE_RECEIVED),
    ("unauthorized", kt.AuthenticationError, kt.DeliveryState.RESPONSE_RECEIVED),
])
def test_same_transport_failure_and_no_retry(monkeypatch, stage, case, cls, delivery):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)

    def replies():
        failed = connection()
        if case == "delay":
            failed.getresponse.side_effect = TimeoutError()
        elif case == "disconnect":
            failed.request.side_effect = ConnectionResetError()
        elif case == "short":
            failed.getresponse.return_value.length = 20
            failed.getresponse.return_value.read.return_value = b"{"
        else:
            failed.getresponse.return_value.status = 401
        return (failed,) if stage == "token" else (response(TOKENS["kiwoom"]), failed)

    result = compare(monkeypatch, "kiwoom", replies, "fetch_ticker", "kiwoom", SYMBOL)
    assert result[:3] == (cls, stage, delivery)


@pytest.mark.parametrize("stage", ["token", "quote"])
@pytest.mark.parametrize("cancel_first", [True, False])
def test_cancel_and_close_during_response(monkeypatch, stage, cancel_first):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)

    async def run():
        started, release = asyncio.Event(), Event()
        loop = asyncio.get_running_loop()
        auth, quote = response(TOKENS["kiwoom"]), connection(status=401)
        stalled = auth if stage == "token" else quote
        reply = stalled.getresponse.return_value

        def wait_for_close():
            loop.call_soon_threadsafe(started.set)
            if not release.wait(8):
                raise AssertionError("missing release")
            return reply

        stalled.getresponse.side_effect = wait_for_close
        factory = serve(monkeypatch, auth, quote)
        async with AsyncBrokerEngine(environment="paper") as engine:
            add(engine, "kiwoom")
            client = engine._engine._clients["kiwoom"]
            task = asyncio.create_task(engine.fetch_ticker("kiwoom", SYMBOL))
            try:
                await asyncio.wait_for(started.wait(), 4)
                if cancel_first:
                    task.cancel()
                closing = asyncio.create_task(engine.aclose())
                await asyncio.sleep(0)
                assert engine.closed and not closing.done()
                if not cancel_first:
                    task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            finally:
                release.set()
            await asyncio.wait_for(closing, 5)
        assert factory.call_count == (1 if stage == "token" else 2)
        stalled.request.assert_called_once()
        assert not engine._pending and engine._pool is None
        assert client.closed and not client._cache._entries and not client._provider._entries
        assert not client._token_lock.locked()

    asyncio.run(run())
