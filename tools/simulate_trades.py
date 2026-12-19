"""Run the same synthetic round trip on six local profiles, without keys or IO."""

import sys
from decimal import Decimal

import ktradelink as kt
from ktradelink import simulation
from ktradelink.models import OrderBook, OrderBookLevel


def _round_trip(broker: str) -> str:
    venue = "BROKER_COMPOSITE" if broker == "toss" else "KRX"
    scope = "synthetic composite" if broker == "toss" else None
    symbol = "005930"
    asks = (OrderBookLevel(Decimal("100"), 2), OrderBookLevel(Decimal("101"), 1))
    bids = (OrderBookLevel(Decimal("105"), 3),)
    first = OrderBook(symbol, venue, broker, (), asks, timestamp=100, scope_description=scope)
    second = OrderBook(symbol, venue, broker, bids, (), timestamp=200, scope_description=scope)
    frames = tuple(simulation.Frame(books=(book,)) for book in (first, second))
    engine = simulation.PaperEngine(broker, initial_cash=Decimal("1000"), venue=venue, fee_bps=10)
    with simulation.connect(broker, frames=frames) as replay:
        engine.submit(symbol, "buy", 5, client_order_id="entry", limit_price=Decimal("101"))
        engine.on_book(replay.fetch_order_book(symbol, venue=venue), sequence=1)
        entry = engine.cancel("entry")
        engine.submit(symbol, "sell", entry.filled, client_order_id="exit")
        if not replay.advance():
            raise RuntimeError("missing second frame")
        engine.on_book(replay.fetch_order_book(symbol, venue=venue), sequence=2)
    balance = engine.balance()
    return (
        f"simulation broker={broker} venue={venue} bought={entry.filled} "
        f"cancelled={entry.remaining} sold={engine.order('exit').filled} "
        f"cash={balance.cash} fees={balance.fees} realized_pnl={balance.realized_pnl} sent=no"
    )


def main() -> int:
    if len(sys.argv) != 1:
        print("This offline demo takes no arguments.")
        return 2
    try:
        for broker in ("kis", "kiwoom", "ls", "db", "toss", "meritz"):
            print(_round_trip(broker))
    except kt.UnsupportedCapability:
        print("blocked native_matcher_unavailable")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
