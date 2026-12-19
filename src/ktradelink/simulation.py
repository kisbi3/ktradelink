"""Explicit, in-memory market-data replay. No broker, keys, IO or automatic fallback."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Self

from ktradelink._daily_history import daily_bounds
from ktradelink._execution import PaperBalance, PaperEngine, PaperFill, PaperOrder, PaperPosition
from ktradelink._krx_calendar import known_closure, required_dates
from ktradelink._public_client import KNOWN_BROKERS, _check_params, _check_symbol, _check_venue
from ktradelink._request_plan import QuotePlanUnavailable
from ktradelink.errors import (
    ClientClosed,
    IncompleteMarketData,
    InvalidParameter,
    ResponseSchemaError,
    UnsupportedCapability,
)
from ktradelink.models import Candle, Market, OrderBook, Ticker

__all__ = [
    "Frame", "PaperBalance", "PaperEngine", "PaperFill", "PaperOrder", "PaperPosition",
    "SimulationClient", "connect",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class Frame:
    """One complete local snapshot. No look-ahead or carry-forward between frames."""

    tickers: tuple[Ticker, ...] = field(default=(), repr=False)
    books: tuple[OrderBook, ...] = field(default=(), repr=False)
    candles: tuple[Candle, ...] = field(default=(), repr=False)
    markets: tuple[Market, ...] = field(default=(), repr=False)

    def __post_init__(self) -> None:
        for rows, model in ((self.tickers, Ticker), (self.books, OrderBook),
                            (self.candles, Candle), (self.markets, Market)):
            if type(rows) is not tuple or any(type(r) is not model for r in rows):
                raise InvalidParameter("invalid_simulation_frame")
        if not (self.tickers or self.books or self.candles or self.markets):
            raise InvalidParameter("empty_simulation_frame")


def _checked(frame: Frame, broker: str) -> Frame:
    keys: set[tuple[object, ...]] = set()
    rows: tuple[Ticker | OrderBook | Candle | Market, ...] = (
        *frame.tickers, *frame.books, *frame.candles, *frame.markets,
    )
    for row in rows:
        if type(row.broker) is not str or row.broker != broker:
            raise InvalidParameter("simulation_broker_mismatch")
        _check_symbol(row.symbol, broker)
        key: tuple[object, ...] = (type(row), row.symbol)
        if isinstance(row, Market):
            key += (row.market,)
        else:
            if "ktradelink_environment" in row.info:
                raise InvalidParameter("reserved_simulation_marker")
            expected = "BROKER_COMPOSITE" if isinstance(row, OrderBook) and broker == "toss" else "KRX"
            if type(row.venue) is not str or row.venue != expected:
                raise UnsupportedCapability("simulation_venue_mismatch")
            if isinstance(row, Candle):
                if known_closure(date.fromisoformat(row.session_date)):
                    raise InvalidParameter("daily_bar_on_closure")
                key += (row.adjustment, row.timestamp)
        if key in keys:
            raise InvalidParameter("duplicate_simulation_value")
        keys.add(key)
    return frame


def _demo(broker: str) -> Frame:
    from ktradelink._native import NativeCoreUnavailable, decode_ticker_candidate
    from ktradelink._simulator import _quote_body

    try:
        quote = decode_ticker_candidate(broker, "005930", "KRX", _quote_body(broker, "005930"))
    except NativeCoreUnavailable:
        raise UnsupportedCapability("native_decoder_unavailable") from None
    except (ValueError, RuntimeError):
        raise ResponseSchemaError("simulation_decoder_failed") from None
    if type(quote) is not Ticker or (quote.broker, quote.venue, quote.symbol) != (
            broker, "KRX", "005930"):
        raise ResponseSchemaError("quote_provenance_mismatch")
    return Frame(tickers=(quote,))


def _info(row: Ticker | OrderBook | Candle) -> dict:
    return {**row.info, "ktradelink_environment": "simulation"}


class SimulationClient:
    """Single-consumer replay. Repeated reads stay in one frame until advance()."""

    __slots__ = ("_broker", "_frames", "_index")
    environment = "simulation"
    network_enabled = False

    def __init__(self, broker: str, *, frames: tuple[Frame, ...] | None = None):
        if type(broker) is not str or broker not in KNOWN_BROKERS:
            raise InvalidParameter("unknown_broker")
        if frames is None:
            frames = (_demo(broker),)
        if type(frames) is not tuple or not frames or any(type(f) is not Frame for f in frames):
            raise InvalidParameter("invalid_simulation_frames")
        self._frames = tuple(_checked(f, broker) for f in frames)
        self._broker = broker
        self._index = 0

    @property
    def broker(self) -> str:
        return self._broker

    @property
    def closed(self) -> bool:
        return not self._frames

    def close(self) -> None:
        self._frames = ()

    def __enter__(self) -> Self:
        self._current()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _current(self) -> Frame:
        if self.closed:
            raise ClientClosed("client_closed")
        return self._frames[self._index]

    def advance(self) -> bool:
        """Move one frame, returning False at the end without changing the last one."""
        self._current()
        if self._index + 1 == len(self._frames):
            return False
        self._index += 1
        return True

    def fetch_ticker(self, symbol: str, *, venue: str = "KRX",
                     params: Mapping[str, object] | None = None) -> Ticker:
        _check_symbol(symbol, self.broker)
        _check_venue(venue)
        _check_params(params)
        for quote in self._current().tickers:
            if quote.symbol == symbol:
                return replace(quote, info=_info(quote))
        raise IncompleteMarketData("simulation_ticker_missing")

    def fetch_order_book(self, symbol: str, *, venue: str = "KRX", limit: int | None = None,
                         params: Mapping[str, object] | None = None) -> OrderBook:
        _check_symbol(symbol, self.broker)
        _check_params(params)
        if self.broker == "toss":
            if type(venue) is not str or venue != "BROKER_COMPOSITE":
                raise UnsupportedCapability("toss_requires_composite_book")
        else:
            _check_venue(venue)
        if limit is not None and (type(limit) is not int or limit < 1):
            raise InvalidParameter("invalid_book_limit")
        for book in self._current().books:
            if book.symbol == symbol:
                return replace(book, bids=book.bids[:limit], asks=book.asks[:limit], info=_info(book))
        raise IncompleteMarketData("simulation_book_missing")

    def fetch_ohlcv(
        self, symbol: str, timeframe: str = "1d", since: int | None = None,
        limit: int | None = None, *, until: int | None = None, venue: str = "KRX",
        adjustment: str, session: str = "regular", params: Mapping[str, object] | None = None,
    ) -> tuple[Candle, ...]:
        _check_symbol(symbol, self.broker)
        _check_venue(venue)
        _check_params(params)
        frame = self._current()
        if (any(type(x) is not str for x in (timeframe, adjustment, session))
                or (timeframe, session) != ("1d", "regular") or adjustment not in ("raw", "adjusted")):
            raise UnsupportedCapability("simulation_daily_options")
        try:
            bounds = daily_bounds(since, until, limit)
        except QuotePlanUnavailable:
            raise InvalidParameter("invalid_daily_interval") from None
        if bounds is None:
            return ()
        by_date = {c.session_date: c for c in frame.candles
                   if c.symbol == symbol and c.adjustment == adjustment}
        result = []
        for day in required_dates(*bounds, limit):
            row = by_date.get(day.isoformat())
            if row is None:
                raise IncompleteMarketData("simulation_daily_gap")
            result.append(replace(row, info=_info(row)))
        return tuple(result)

    def load_markets(self, *, market: str, reload: bool = False) -> tuple[Market, ...]:
        if type(market) is not str or market not in ("KOSPI", "KOSDAQ") or type(reload) is not bool:
            raise InvalidParameter("invalid_market_options")
        rows = tuple(m for m in self._current().markets if m.market == market)
        if not rows:
            raise IncompleteMarketData("simulation_market_missing")
        return rows


def connect(broker: str, *, frames: tuple[Frame, ...] | None = None) -> SimulationClient:
    """Open typed local frames, or the single synthetic 005930 ticker demo if omitted."""
    return SimulationClient(broker, frames=frames)
