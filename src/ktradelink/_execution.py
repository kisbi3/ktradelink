"""In-memory execution model. No broker client, transport, credential or timer."""

import re
from collections import deque
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Literal

from ktradelink import _native
from ktradelink._public_client import KNOWN_BROKERS, _check_symbol
from ktradelink.errors import InvalidParameter, ResponseSchemaError, UnsupportedCapability
from ktradelink.models import OrderBook, OrderBookLevel

# Price units are 10^-8 KRW, ledger units 10^-12 KRW so fees remain exact.
_BPS = 10_000
_MAX_SHARES = 2**64 - 1
_MAX_PRICE = 2**128 - 1
_Side = Literal["buy", "sell"]
_Status = Literal["open", "partially_filled", "filled", "cancelled", "expired"]
_ACTIVE = ("open", "partially_filled")


def _price(value: Decimal, *, zero: bool = False) -> int:
    if (type(value) is not Decimal or not value.is_finite() or value.is_signed()
            or (not zero and value.is_zero())):
        raise InvalidParameter("invalid_simulation_amount")
    if value.is_zero():
        return 0
    if not -8 <= value.adjusted() <= 30 or len(value.as_tuple().digits) > 128:
        raise InvalidParameter("simulation_amount_out_of_range")
    numerator, denominator = value.as_integer_ratio()
    atoms, remainder = divmod(numerator * 100_000_000, denominator)
    if remainder or atoms > _MAX_PRICE:
        raise InvalidParameter("simulation_amount_not_representable")
    return atoms


def _money(atoms: int) -> Decimal:
    # Construct from exact text. Decimal.scaleb and arithmetic use ambient precision.
    whole, fraction = divmod(abs(atoms), 10**12)
    suffix = f"{fraction:012d}".rstrip("0")
    return Decimal(("-" if atoms < 0 else "") + str(whole) + ("." + suffix if suffix else ""))


def _identifier(value: str) -> None:
    if type(value) is not str or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value):
        raise InvalidParameter("invalid_local_order_id")


@dataclass(frozen=True, slots=True)
class PaperOrder:
    """Local instruction. The ID identifies a command for this engine's lifetime."""

    client_order_id: str
    broker: str
    venue: str
    symbol: str
    side: _Side
    quantity: int
    limit_price: Decimal | None
    max_spend: Decimal | None
    filled: int = 0
    status: _Status = "open"

    @property
    def remaining(self) -> int:
        return self.quantity - self.filled


@dataclass(frozen=True, slots=True)
class PaperFill:
    client_order_id: str
    broker: str
    venue: str
    symbol: str
    side: _Side
    sequence: int
    level: int
    price: Decimal
    quantity: int
    fee: Decimal
    realized_pnl: Decimal
    source_timestamp: int | None


@dataclass(frozen=True, slots=True)
class PaperBalance:
    cash: Decimal
    reserved_cash: Decimal
    available_cash: Decimal
    fees: Decimal
    realized_pnl: Decimal


@dataclass(frozen=True, slots=True)
class PaperPosition:
    symbol: str
    quantity: int
    reserved: int
    available: int
    cost_basis: Decimal
    realized_pnl: Decimal


@dataclass(frozen=True, slots=True)
class _State:
    cash: int
    orders: dict[str, PaperOrder] = field(default_factory=dict)
    lots: dict[str, tuple[tuple[int, int], ...]] = field(default_factory=dict)
    realized: dict[str, int] = field(default_factory=dict)
    stamps: dict[str, int] = field(default_factory=dict)
    fees: int = 0
    sequence: int = -1
    fills: tuple[PaperFill, ...] = ()


class PaperEngine:
    """Single-consumer local orders against *subsequent* explicit depth events.

    Each accepted sequence supplies fresh liquidity. Market orders expire
    after the next matching book. Limits remain open until filled or cancelled.
    """

    __slots__ = ("_broker", "_fee_bps", "_state", "_venue")
    environment = "simulation"
    network_enabled = False

    def __init__(self, broker: str, *, initial_cash: Decimal, venue: str = "KRX",
                 fee_bps: int = 0):
        if type(broker) is not str or broker not in KNOWN_BROKERS:
            raise InvalidParameter("unknown_broker")
        expected = "BROKER_COMPOSITE" if broker == "toss" else "KRX"
        if type(venue) is not str or venue != expected:
            raise UnsupportedCapability("simulation_venue_mismatch")
        if type(fee_bps) is not int or not 0 <= fee_bps < _BPS:
            raise InvalidParameter("invalid_simulation_fee")
        self._broker = broker
        self._venue = venue
        self._fee_bps = fee_bps
        self._state = _State(_price(initial_cash, zero=True) * _BPS)
        try:
            if _native.match_depth("buy", (), ()) != []:
                raise ResponseSchemaError("simulation_matcher_invalid")
        except (ImportError, AttributeError):
            raise UnsupportedCapability("native_matcher_unavailable") from None

    @property
    def broker(self) -> str:
        return self._broker

    @property
    def venue(self) -> str:
        return self._venue

    @property
    def fills(self) -> tuple[PaperFill, ...]:
        return self._state.fills

    @property
    def open_orders(self) -> tuple[PaperOrder, ...]:
        return tuple(o for o in self._state.orders.values() if o.status in _ACTIVE)

    def order(self, client_order_id: str) -> PaperOrder:
        _identifier(client_order_id)
        order = self._state.orders.get(client_order_id)
        if order is None:
            raise InvalidParameter("unknown_local_order")
        return order

    def _reserve(self, order: PaperOrder) -> int:
        if order.side != "buy" or order.status not in _ACTIVE:
            return 0
        if order.limit_price is not None:
            return _price(order.limit_price) * order.remaining * (_BPS + self._fee_bps)
        assert order.max_spend is not None
        return _price(order.max_spend) * _BPS

    def balance(self) -> PaperBalance:
        state = self._state
        reserved = sum(self._reserve(o) for o in self.open_orders)
        return PaperBalance(_money(state.cash), _money(reserved), _money(state.cash - reserved),
                            _money(state.fees), _money(sum(state.realized.values())))

    def position(self, symbol: str) -> PaperPosition:
        _check_symbol(symbol, self.broker)
        lots = self._state.lots.get(symbol, ())
        total = sum(n for n, _ in lots)
        reserved = sum(o.remaining for o in self.open_orders
                       if o.symbol == symbol and o.side == "sell")
        return PaperPosition(symbol, total, reserved, total - reserved,
                             _money(sum(n * cost for n, cost in lots)),
                             _money(self._state.realized.get(symbol, 0)))

    def submit(self, symbol: str, side: _Side, quantity: int, *, client_order_id: str,
               limit_price: Decimal | None = None, max_spend: Decimal | None = None) -> PaperOrder:
        """Reserve locally. A market buy requires a fee-inclusive absolute budget."""
        _check_symbol(symbol, self.broker)
        _identifier(client_order_id)
        if type(side) is not str or side not in ("buy", "sell"):
            raise InvalidParameter("invalid_simulation_side")
        if type(quantity) is not int or not 0 < quantity <= _MAX_SHARES:
            raise InvalidParameter("invalid_simulation_quantity")
        if limit_price is not None:
            _price(limit_price)
        if (side == "buy" and limit_price is None) != (max_spend is not None):
            raise InvalidParameter("max_spend_only_required_for_market_buy")
        if max_spend is not None:
            _price(max_spend)
        new = PaperOrder(client_order_id, self.broker, self.venue, symbol, side, quantity,
                         limit_price, max_spend)
        prior = self._state.orders.get(client_order_id)
        if prior is not None:
            if replace(prior, filled=0, status="open") != new:
                raise InvalidParameter("conflicting_local_order_id")
            return prior
        if side == "sell" and quantity > self.position(symbol).available:
            raise InvalidParameter("insufficient_simulated_shares")
        if side == "buy" and self._reserve(new) + sum(
            self._reserve(o) for o in self.open_orders
        ) > self._state.cash:
            raise InvalidParameter("insufficient_simulated_cash")
        self._state = replace(self._state, orders={**self._state.orders, client_order_id: new})
        return new

    def cancel(self, client_order_id: str) -> PaperOrder:
        """Cancel the remaining quantity only. Repeated cancellations are idempotent."""
        order = self.order(client_order_id)
        if order.status == "cancelled":
            return order
        if order.status not in _ACTIVE:
            raise InvalidParameter("local_order_already_final")
        updated = replace(order, status="cancelled")
        self._state = replace(self._state, orders={**self._state.orders, client_order_id: updated})
        return updated

    def _request(self, order: PaperOrder) -> tuple[int, int | None, int | None]:
        limit = _price(order.limit_price) if order.limit_price is not None else None
        budget = self._reserve(order) // (_BPS + self._fee_bps) if order.max_spend else None
        return order.remaining, limit, budget

    def on_book(self, book: OrderBook, *, sequence: int) -> tuple[PaperFill, ...]:
        """Apply one fresh snapshot. Publish the new ledger only after both sides succeed."""
        state = self._state
        if type(sequence) is not int or sequence <= state.sequence:
            raise InvalidParameter("stale_simulation_event")
        if (type(book) is not OrderBook or type(book.broker) is not str
                or type(book.venue) is not str or (book.broker, book.venue) != (self.broker, self.venue)):
            raise InvalidParameter("simulation_book_mismatch")
        symbol = book.symbol
        _check_symbol(symbol, self.broker)
        stamps = state.stamps.copy()
        if book.timestamp is not None:
            if book.timestamp <= stamps.get(symbol, -1):
                raise InvalidParameter("stale_simulation_timestamp")
            stamps[symbol] = book.timestamp
        if book.bids and book.asks and book.bids[0].price >= book.asks[0].price:
            raise InvalidParameter("locked_or_crossed_simulation_book")

        orders = state.orders.copy()
        fifo = deque(state.lots.get(symbol, ()))
        cash, fees = state.cash, state.fees
        profit = state.realized.get(symbol, 0)
        fills: list[PaperFill] = []
        for side, levels in (("sell", book.bids), ("buy", book.asks)):
            active = [o for o in self.open_orders if o.symbol == symbol and o.side == side]
            requests = tuple(self._request(o) for o in active)
            depth = _depth(levels)
            matches = _native.match_depth(side, requests, depth)
            consumed = [0] * len(depth)
            spent = [0] * len(active)
            for i, j, n in matches:
                if (any(type(x) is not int for x in (i, j, n))
                        or not 0 <= i < len(active) or not 0 <= j < len(depth)):
                    raise ResponseSchemaError("simulation_matcher_invalid")
                order = orders[active[i].client_order_id]
                price, displayed = depth[j]
                limit = requests[i][1]
                consumed[j] += n
                if (not 0 < n <= order.remaining or consumed[j] > displayed
                        or (limit is not None and (price > limit if side == "buy" else price < limit))):
                    raise ResponseSchemaError("simulation_matcher_invalid")
                fee = price * n * self._fee_bps
                fees += fee
                pnl = 0
                if side == "buy":
                    unit_cost = price * (_BPS + self._fee_bps)
                    spent[i] += unit_cost * n
                    if spent[i] > self._reserve(active[i]):
                        raise ResponseSchemaError("simulation_budget_exceeded")
                    cash -= unit_cost * n
                    fifo.append((n, unit_cost))
                else:
                    basis = _consume(fifo, n)
                    proceeds = price * n * _BPS - fee
                    pnl = proceeds - basis
                    cash += proceeds
                    profit += pnl
                fills.append(PaperFill(
                    order.client_order_id, self.broker, self.venue, symbol, order.side, sequence,
                    j + 1, levels[j].price, n, _money(fee), _money(pnl), book.timestamp,
                ))
                orders[order.client_order_id] = replace(
                    order, filled=order.filled + n,
                    status="filled" if n == order.remaining else "partially_filled",
                )
            for original in active:
                order = orders[original.client_order_id]
                if order.limit_price is None and order.remaining:
                    orders[order.client_order_id] = replace(order, status="expired")

        result = tuple(fills)
        self._state = _State(
            cash=cash, orders=orders, lots={**state.lots, symbol: tuple(fifo)},
            realized={**state.realized, symbol: profit}, fees=fees, sequence=sequence,
            stamps=stamps, fills=state.fills + result,
        )
        return result


def _depth(levels: tuple[OrderBookLevel, ...]) -> tuple[tuple[int, int], ...]:
    if any(type(level) is not OrderBookLevel or type(level.quantity) is not int
           or not 0 <= level.quantity <= _MAX_SHARES for level in levels):
        raise InvalidParameter("invalid_simulation_depth")
    return tuple((_price(level.price), level.quantity) for level in levels)


def _consume(lots: deque[tuple[int, int]], shares: int) -> int:
    basis = 0
    while shares:
        if not lots:
            raise ResponseSchemaError("simulation_position_exceeded")
        quantity, cost = lots.popleft()
        take = min(shares, quantity)
        basis += take * cost
        shares -= take
        if quantity > take:
            lots.appendleft((quantity - take, cost))
    return basis
