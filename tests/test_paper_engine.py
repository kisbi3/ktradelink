"""A local model with exact ledgers, explicit events and no order transport."""

import http.client
import random
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal as D
from decimal import localcontext

import pytest

import ktradelink as kt
from ktradelink import _native, simulation
from ktradelink.models import OrderBook, OrderBookLevel

A, B = "005930", "000660"
BROKERS = ("kis", "kiwoom", "ls", "db", "toss", "meritz")


def book(asks=(), bids=(), *, broker="kis", symbol=A, stamp=None):
    def levels(rows):
        return tuple(OrderBookLevel(D(p), n) for p, n in rows)
    composite = broker == "toss"
    return OrderBook(
        symbol, "BROKER_COMPOSITE" if composite else "KRX", broker, levels(bids), levels(asks),
        timestamp=stamp, scope_description="synthetic composite" if composite else None,
    )


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("local engine attempted broker access")
    monkeypatch.setattr(http.client, "HTTPSConnection", fail)
    monkeypatch.setattr(kt, "connect", fail)


@pytest.fixture
def engine():
    pytest.importorskip("_ktradelink_native")
    return simulation.PaperEngine("kis", initial_cash=D(1000))


def test_missing_extension_never_substitutes_a_different_model(monkeypatch):
    def unavailable(*args):
        raise _native.NativeCoreUnavailable
    monkeypatch.setattr(_native, "match_depth", unavailable)
    with pytest.raises(kt.UnsupportedCapability, match="native_matcher_unavailable"):
        simulation.PaperEngine("ls", initial_cash=D(1))


@pytest.mark.parametrize("cash", [D("-0"), D("NaN"), D("Infinity"), D("-1"), D("1e-9"),
                                  D("1e2000"), D("1.000000001"), 1, True, None, 1.1])
def test_invalid_amounts(cash):
    with pytest.raises(kt.InvalidParameter):
        simulation.PaperEngine("ls", initial_cash=cash)


@pytest.mark.parametrize("fee", [-1, 10000, True, 0.01])
def test_invalid_fee(fee):
    with pytest.raises(kt.InvalidParameter):
        simulation.PaperEngine("ls", initial_cash=D(1), fee_bps=fee)


@pytest.mark.parametrize("broker", BROKERS)
def test_six_profiles_replay_partial_cancel_and_fifo_exit(broker):
    pytest.importorskip("_ktradelink_native")
    b1 = book([(100, 2), (101, 1), (110, 9)], broker=broker, stamp=100)
    b2 = book(bids=[(105, 3)], broker=broker, stamp=200)
    frames = tuple(simulation.Frame(books=(b,)) for b in (b1, b2))
    with simulation.connect(broker, frames=frames) as data:
        e = simulation.PaperEngine(broker, venue=b1.venue, initial_cash=D(1000), fee_bps=10)
        assert not e.network_enabled and e.environment == "simulation"
        buy = e.submit(A, "buy", 5, client_order_id="b", limit_price=D("101.00"))
        assert e.balance().reserved_cash == D("505.505")
        fills = e.on_book(data.fetch_order_book(A, venue=e.venue), sequence=1)
        assert [(f.quantity, f.price, f.level) for f in fills] == [(2, 100, 1), (1, 101, 2)]
        assert all(f.venue == e.venue and f.broker == broker and f.source_timestamp == 100
                   for f in fills)
        assert (buy.status, buy.filled) == ("open", 0)
        assert e.order("b").status == "partially_filled"
        assert e.position(A).cost_basis == D("301.301")
        assert e.balance().reserved_cash == D("202.202")
        assert e.cancel("b").remaining == 2
        assert e.cancel("b").status == "cancelled"
        assert e.balance().available_cash == D("698.699")
        e.submit(A, "sell", 3, client_order_id="s")
        assert e.position(A).available == 0
        assert data.advance()
        sell, = e.on_book(data.fetch_order_book(A, venue=e.venue), sequence=2)
        assert sell.fee == D("0.315") and sell.realized_pnl == D("13.384")
        assert e.balance() == simulation.PaperBalance(
            D("1013.384"), D(0), D("1013.384"), D("0.616"), D("13.384"),
        )
        assert e.position(A).quantity == 0 and e.position(A).cost_basis == 0
        assert e.open_orders == () and len(e.fills) == 3
        with pytest.raises(FrozenInstanceError):
            sell.quantity = 100


def test_depth_once_preserve_priority_across_events(engine):
    e = engine
    for key, price in (("a", 10), ("b", 12), ("c", 12)):
        e.submit(A, "buy", 2, client_order_id=key, limit_price=D(price))
    e.submit(A, "buy", 1, client_order_id="m", max_spend=D(11))
    e.submit(B, "buy", 2, client_order_id="other", max_spend=D(1))
    fills = e.on_book(book([(8, 0), (9, 4)]), sequence=5)
    assert [(f.client_order_id, f.quantity) for f in fills] == [("m", 1), ("b", 2), ("c", 1)]
    assert e.order("other").status == "open"
    with pytest.raises(kt.InvalidParameter):
        e.on_book(book([(9, 4)]), sequence=5)
    assert len(e.fills) == 3
    assert e.on_book(book([(10, 1)]), sequence=6)[0].client_order_id == "c"
    assert e.order("a").filled == 0
    assert e.on_book(book(symbol=B), sequence=7) == ()
    assert e.order("other").status == "expired"


def test_reservations_conflicts_and_no_short_sales(engine):
    e = engine
    o = e.submit(A, "buy", 4, client_order_id="x", limit_price=D(250))
    assert e.submit(A, "buy", 4, client_order_id="x", limit_price=D("250.0")) == o
    with pytest.raises(kt.InvalidParameter, match="conflicting_local_order_id"):
        e.submit(B, "buy", 4, client_order_id="x", limit_price=D(250))
    with pytest.raises(kt.InvalidParameter, match="insufficient_simulated_cash"):
        e.submit(B, "buy", 1, client_order_id="y", max_spend=D(1))
    with pytest.raises(kt.InvalidParameter, match="insufficient_simulated_shares"):
        e.submit(A, "sell", 1, client_order_id="s")
    e.on_book(book([(200, 4)]), sequence=0)
    assert e.submit(A, "buy", 4, client_order_id="x", limit_price=D(250)).status == "filled"
    with pytest.raises(kt.InvalidParameter, match="already_final"):
        e.cancel("x")
    e.submit(A, "sell", 3, client_order_id="s", limit_price=D(199))
    with pytest.raises(kt.InvalidParameter, match="insufficient_simulated_shares"):
        e.submit(A, "sell", 2, client_order_id="s2")
    assert e.on_book(book(bids=[(198, 10)]), sequence=1) == ()
    e.on_book(book(bids=[(210, 1)]), sequence=2)
    assert (e.position(A).available, e.position(A).reserved) == (1, 2)
    e.cancel("s")
    assert e.position(A).available == 3


def test_fee_inclusive_market_cap_and_no_rounding(engine):
    with localcontext() as ctx:
        ctx.prec = 2
        e = simulation.PaperEngine("kis", initial_cash=D("100.01"), fee_bps=1)
        e.submit(A, "buy", 2, client_order_id="x", max_spend=D("100.01"))
        fill, = e.on_book(book([("100.000000000", 2)]), sequence=0)
        assert fill.quantity == 1 and e.order("x").status == "expired"
        assert fill.price.as_tuple() == D("100.000000000").as_tuple()
        assert e.balance().cash == e.balance().reserved_cash == 0
        e.submit(A, "sell", 1, client_order_id="y")
        e.on_book(book(bids=[("0.00000001", 1)]), sequence=1)
        assert e.balance().cash == D("0.000000009999")
        assert e.balance().realized_pnl == D("-100.009999990001")


def test_fifo_and_no_fill_from_past_snapshot(engine):
    e = engine
    e.on_book(book([(1, 10)]), sequence=1)
    e.submit(A, "buy", 4, client_order_id="b", limit_price=D(103))
    assert e.fills == ()
    e.on_book(book([(100, 2), (103, 2)]), sequence=2)
    e.submit(A, "sell", 4, client_order_id="s")
    sell, = e.on_book(book(bids=[(101, 3)]), sequence=3)
    assert sell.realized_pnl == 0 and e.position(A).cost_basis == 103
    assert e.order("s").status == "expired" and e.position(A).available == 1


@pytest.mark.parametrize("kwargs", [
    {"side": "BUY"}, {"quantity": 0}, {"quantity": True}, {"quantity": 2**64},
    {"quantity": 1.0}, {"client_order_id": ""}, {"client_order_id": "bad\n"},
    {"limit_price": D(0)}, {"limit_price": 1.0}, {"max_spend": D(5)},
    {"limit_price": None}, {"limit_price": D("1.000000001")},
    {"side": "sell", "limit_price": None, "max_spend": D(5)},
])
def test_strict_submission_never_changes_state(engine, kwargs):
    args = dict(symbol=A, side="buy", quantity=1, client_order_id="b", limit_price=D(10))
    with pytest.raises(kt.InvalidParameter):
        engine.submit(**(args | kwargs))
    assert not engine.open_orders and engine.balance().available_cash == 1000


def test_invalid_book_or_sequence_is_atomic(engine):
    e = engine
    e.submit(A, "buy", 2, client_order_id="b", limit_price=D(100))
    e.on_book(book(stamp=5), sequence=3)
    for bad in (book([(99, 2)], broker="ls"), book([(99, 2)], stamp=4),
                book([(99, 2)], stamp=5), book([(99, 2)], [(99, 1)]),
                book([(99, 2)], [(101, 1)]), replace(book(), venue="NXT"),
                book([("1e-9", 2)]), book([(100, 2**64)])):
        with pytest.raises(kt.InvalidParameter):
            e.on_book(bad, sequence=4)
    assert not e.fills and e.balance().reserved_cash == 200
    for invalid in (True, -1, 3, 3.5):
        with pytest.raises(kt.InvalidParameter):
            e.on_book(book(), sequence=invalid)
    e.on_book(book([(100, 2)]), sequence=4)
    assert len(e.fills) == 1


def test_second_side_failure_does_not_commit_a_sale(monkeypatch, engine):
    e = engine
    e.submit(A, "buy", 1, client_order_id="b", max_spend=D(150))
    e.on_book(book([(100, 1)]), sequence=1)
    e.submit(A, "sell", 1, client_order_id="s")
    e.submit(A, "buy", 1, client_order_id="buy", max_spend=D(150))
    prior = (e.balance(), e.fills, e.open_orders)
    original = _native.match_depth
    monkeypatch.setattr(_native, "match_depth", lambda side, *args:
                        [(0, 0, 2)] if side == "buy" else original(side, *args))
    with pytest.raises(kt.ResponseSchemaError):
        e.on_book(book([(111, 1)], [(110, 1)]), sequence=2)
    assert (e.balance(), e.fills, e.open_orders) == prior


def test_randomized_cash_identity_and_visible_liquidity(engine):
    rng = random.Random(124)
    e = simulation.PaperEngine("kis", initial_cash=D(100000), fee_bps=17)
    for i in range(250):
        n = rng.randint(1, 5)
        if e.position(A).available >= n and rng.randrange(2):
            e.submit(A, "sell", n, client_order_id=str(i))
        else:
            e.submit(A, "buy", n, client_order_id=str(i), max_spend=D(600))
        ask_n, bid_n = rng.randint(0, 5), rng.randint(0, 5)
        ask = rng.randint(90, 110)
        fills = e.on_book(book([(ask, ask_n)], [(ask - 1, bid_n)]), sequence=i)
        assert sum(f.quantity for f in fills if f.side == "buy") <= ask_n
        assert sum(f.quantity for f in fills if f.side == "sell") <= bid_n
        bal, pos = e.balance(), e.position(A)
        assert bal.cash + pos.cost_basis == 100000 + bal.realized_pnl
        assert bal.cash == bal.available_cash >= 0 and pos.quantity == pos.available >= 0


def test_synthetic_demo():
    import importlib.util
    import subprocess
    import sys
    from pathlib import Path

    demo = Path(__file__).resolve().parents[1] / "tools" / "simulate_trades.py"
    # No socket or key prompts are permitted even when running as a script.
    script = """
import runpy, sys
def offline(event, args):
    if event.startswith('socket.') or event.startswith('builtins.input'):
        raise AssertionError(event)
sys.addaudithook(offline)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
    result = subprocess.run([sys.executable, "-c", script, str(demo)],
                            capture_output=True, text=True)
    assert not result.stderr
    if not importlib.util.find_spec("_ktradelink_native"):
        assert result.returncode == 1
        assert result.stdout.strip() == "blocked native_matcher_unavailable"
        return
    assert result.returncode == 0
    lines = result.stdout.splitlines()
    assert len(lines) == len(BROKERS)
    for line, broker in zip(lines, BROKERS, strict=True):
        assert f"broker={broker} " in line
        assert line.endswith("bought=3 cancelled=2 sold=3 cash=1013.384 fees=0.616 "
                             "realized_pnl=13.384 sent=no")
