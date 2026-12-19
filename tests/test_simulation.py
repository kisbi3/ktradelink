"""The local SDK never creates a credential, connection or order route."""

import http.client
from dataclasses import replace
from decimal import Decimal
from importlib.util import find_spec

import pytest

import ktradelink as kt
from ktradelink import simulation
from ktradelink.models import Candle, Market, OrderBook, OrderBookLevel, Ticker
from ktradelink.models.candle import _session_anchor

BROKERS = ("kis", "kiwoom", "ls", "db", "toss", "meritz")
SYMBOL = "005930"
MON, TUE, WED = (_session_anchor("2026-11-0" + str(n)) for n in (2, 3, 4))
PRICE = Decimal("12345678901234567.2300")
DAY = {"since": MON, "until": WED, "adjustment": "adjusted"}


@pytest.fixture(autouse=True)
def no_io(monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("crossed the simulation boundary")
    monkeypatch.setattr(http.client, "HTTPSConnection", deny)
    monkeypatch.setattr("ktradelink._public_client.HttpsTransport", deny)
    monkeypatch.setattr("ktradelink._public_client.InMemoryCredentialProvider", deny)


def fixture(broker):
    composite = broker == "toss"
    book = OrderBook(
        SYMBOL, "BROKER_COMPOSITE" if composite else "KRX", broker,
        (OrderBookLevel(Decimal(10), 1), OrderBookLevel(Decimal(9), 0)), (),
        scope_description="synthetic composite only" if composite else None,
    )
    days = tuple(Candle(SYMBOL, "KRX", broker, "1d", label, day, Decimal(10), Decimal(11),
                        Decimal(9), Decimal(10), volume, "adjusted", "regular")
                 for label, day, volume in ((TUE, "2026-11-03", None), (MON, "2026-11-02", 0)))
    return simulation.Frame(
        tickers=(Ticker(SYMBOL, "KRX", broker, PRICE, info={"tag": "synthetic"}),),
        books=(book,), candles=days,
        markets=(Market(broker, "KOSPI", SYMBOL, "SYNTHETIC", "STOCK", True, "ZZ0000000000"),),
    )


@pytest.mark.parametrize("broker", BROKERS)
def test_default_demo_is_bound_to_one_symbol(broker):
    if find_spec("_ktradelink_native") is None:
        with pytest.raises(kt.UnsupportedCapability, match="native_decoder_unavailable"):
            simulation.connect(broker)
        return
    with simulation.connect(broker) as c:
        quote = c.fetch_ticker(SYMBOL)
        assert (quote.broker, quote.symbol, quote.last) == (broker, SYMBOL, Decimal(71000))
        assert quote.info["ktradelink_environment"] == c.environment == "simulation"
        assert not c.network_enabled
        with pytest.raises(kt.IncompleteMarketData):
            c.fetch_ticker("000660")
        with pytest.raises(kt.IncompleteMarketData):
            c.load_markets(market="KOSPI")


@pytest.mark.parametrize("broker", BROKERS)
def test_replay_all_methods_and_explicit_advance(broker):
    first = fixture(broker)
    second = simulation.Frame(tickers=(Ticker(SYMBOL, "KRX", broker, Decimal(0)),))
    with simulation.connect(broker, frames=(first, second)) as c:
        q = c.fetch_ticker(SYMBOL)
        assert q == c.fetch_ticker(SYMBOL)
        assert q.last.as_tuple() == PRICE.as_tuple() and q.timestamp is None
        assert q.info == {"tag": "synthetic", "ktradelink_environment": "simulation"}
        assert "ktradelink_environment" not in first.tickers[0].info
        book = c.fetch_order_book(SYMBOL, venue=first.books[0].venue, limit=1)
        assert book.bids == first.books[0].bids[:1] and book.asks == ()
        assert book.scope_description == first.books[0].scope_description
        if broker == "toss":
            with pytest.raises(kt.UnsupportedCapability):
                c.fetch_order_book(SYMBOL)
        days = c.fetch_ohlcv(SYMBOL, **DAY)
        assert [d.timestamp for d in days] == [MON, TUE]
        assert [d.volume for d in days] == [0, None]
        assert all(x.info["ktradelink_environment"] == "simulation" for x in [book, *days])
        assert c.fetch_ohlcv(SYMBOL, limit=1, **DAY) == days[:1]
        assert c.fetch_ohlcv(SYMBOL, since=MON + 1, until=TUE, adjustment="adjusted") == ()
        assert c.load_markets(market="KOSPI", reload=True) == first.markets
        with pytest.raises(kt.IncompleteMarketData):
            c.load_markets(market="KOSDAQ")
        assert c.advance() and c.fetch_ticker(SYMBOL).last == Decimal(0)
        assert not c.advance() and c.fetch_ticker(SYMBOL).last == Decimal(0)
        with pytest.raises(kt.IncompleteMarketData):
            c.fetch_ohlcv(SYMBOL, **DAY)
        with pytest.raises(kt.IncompleteMarketData):
            c.fetch_order_book(SYMBOL, venue=first.books[0].venue)
    assert c.closed
    c.close()
    for call in (c.advance, lambda: c.fetch_ticker(SYMBOL), lambda: c.load_markets(market="KOSPI"),
                 lambda: c.fetch_ohlcv(SYMBOL, **DAY), c.__enter__):
        with pytest.raises(kt.ClientClosed):
            call()


@pytest.mark.parametrize("name", ["books", "candles", "markets", "tickers"])
def test_ambiguous_or_mixed_sources_are_rejected_before_first_read(name):
    f = fixture("ls")
    rows = getattr(f, name)
    for values in (rows + rows, (replace(rows[0], broker="db"),)):
        with pytest.raises(kt.InvalidParameter):
            simulation.connect("ls", frames=(f, replace(f, **{name: values})))
    with pytest.raises(kt.InvalidParameter):
        simulation.Frame(**{name: list(rows)})


def test_no_invented_dates_or_venue_relabeling():
    f = fixture("kis")
    with pytest.raises(kt.UnsupportedCapability):
        simulation.connect("kis", frames=(replace(f, books=(replace(f.books[0], venue="NXT"),)),))
    with pytest.raises(kt.InvalidParameter):
        simulation.connect("kis", frames=(replace(f, tickers=(replace(
            f.tickers[0], info={"ktradelink_environment": "live"}),)),))
    with simulation.connect("kis", frames=(replace(f, candles=f.candles[:1]),)) as c:
        with pytest.raises(kt.IncompleteMarketData, match="simulation_daily_gap"):
            c.fetch_ohlcv(SYMBOL, limit=1, **DAY)
        with pytest.raises(kt.IncompleteMarketData):
            c.fetch_ohlcv(SYMBOL, since=TUE, until=WED, adjustment="raw")
        with pytest.raises(kt.InvalidParameter):
            c.fetch_ohlcv(SYMBOL, since=MON, until=MON, adjustment="raw")
        with pytest.raises(kt.InvalidParameter):
            c.fetch_order_book(SYMBOL, limit=False)
        with pytest.raises(kt.UnsupportedCapability):
            c.fetch_ticker(SYMBOL, venue="NXT")
        with pytest.raises(kt.InvalidParameter):
            c.fetch_ticker(SYMBOL, params={"extra": 1})


def test_never_turn_credentials_into_a_simulation_or_change_real_discovery():
    with pytest.raises(kt.InvalidParameter):
        simulation.connect("unknown")
    with pytest.raises(kt.InvalidParameter):
        simulation.connect("kis", frames=())
    for options in ({"allow_network": True}, {"credentials": None}, {"environment": "live"}):
        with pytest.raises(TypeError):
            simulation.connect("kis", **options)
    for broker in BROKERS:
        with pytest.raises(kt.InvalidParameter, match="unknown_environment"):
            kt.connect(broker, environment="simulation", credentials=kt.Credentials("TEST", "TEST"))
        assert all(c.environment in {"paper", "live"} for c in kt.capabilities(broker))
