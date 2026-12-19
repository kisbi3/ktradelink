"""Local, source-preserving lookups. No gateway, automatic joins or routing."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, Self

from ktradelink._public_client import KNOWN_BROKERS
from ktradelink._request_plan import _is_public_symbol
from ktradelink.errors import InvalidParameter, InvalidSymbol, InvalidVenue
from ktradelink.models import Market

Environment = Literal["live", "paper"]
Board = Literal["KOSPI", "KOSDAQ"]
Venue = Literal["KRX", "NXT", "BROKER_COMPOSITE"]
_Key = tuple[str, str, str, str, str | None]


def _key(broker: str, environment: str, market: str, symbol: str, venue: str | None) -> _Key:
    if type(broker) is not str or broker not in KNOWN_BROKERS:
        raise InvalidParameter("unknown_broker")
    if type(environment) is not str or environment not in ("live", "paper"):
        raise InvalidParameter("unknown_environment")
    if type(market) is not str or market not in ("KOSPI", "KOSDAQ"):
        raise InvalidParameter("invalid_market")
    if not _is_public_symbol(symbol):
        raise InvalidSymbol("invalid_catalog_symbol")
    if venue is not None and (type(venue) is not str or venue not in (
        "KRX", "NXT", "BROKER_COMPOSITE"
    )):
        raise InvalidVenue("unknown_venue")
    return broker, environment, market, symbol, venue


@dataclass(frozen=True, slots=True)
class Listing:
    """Caller-supplied source context. Only attach a venue with separate evidence."""

    broker: str
    environment: Environment
    market: Board
    symbol: str
    venue: Venue | None = None
    details: Market | None = None

    def __post_init__(self) -> None:
        _key(self.broker, self.environment, self.market, self.symbol, self.venue)
        row = self.details
        if row is not None and (type(row) is not Market or (
            row.broker, row.market, row.symbol
        ) != (self.broker, self.market, self.symbol)):
            raise InvalidParameter("listing_identity_mismatch")


class MarketCatalog:
    """Index one offline snapshot. Duplicate source keys are errors."""

    __slots__ = ("_index", "_symbols")

    def __init__(self, listings: Iterable[Listing]):
        self._index: dict[_Key, Listing] = {}
        grouped: dict[str, list[Listing]] = {}
        for row in listings:
            if type(row) is not Listing:
                raise InvalidParameter("invalid_listing")
            key = _key(row.broker, row.environment, row.market, row.symbol, row.venue)
            if key in self._index:
                raise InvalidParameter("duplicate_listing")
            self._index[key] = row
            grouped.setdefault(row.symbol, []).append(row)
        self._symbols = {s: tuple(rows) for s, rows in grouped.items()}

    @classmethod
    def from_markets(cls, rows: Iterable[Market], *, environment: Environment) -> Self:
        """Index load_markets results. A listing board never implies a venue."""
        if type(environment) is not str or environment not in ("paper", "live"):
            raise InvalidParameter("unknown_environment")
        listings = []
        for row in rows:
            if type(row) is not Market:
                raise InvalidParameter("invalid_market_row")
            market: Board
            if row.market == "KOSPI":
                market = "KOSPI"
            elif row.market == "KOSDAQ":
                market = "KOSDAQ"
            else:
                raise InvalidParameter("invalid_market")
            listings.append(Listing(row.broker, environment, market, row.symbol, details=row))
        return cls(listings)

    def __len__(self) -> int:
        return len(self._index)

    def lookup(
        self, symbol: str, *, broker: str, environment: Environment, market: Board,
        venue: Venue | None = None,
    ) -> Listing | None:
        """Exact match. None for venue matches only a row without venue evidence."""
        return self._index.get(_key(broker, environment, market, symbol, venue))

    def find(self, symbol: str) -> tuple[Listing, ...]:
        """All source rows in input order. No cross-source winner is selected."""
        if not _is_public_symbol(symbol):
            raise InvalidSymbol("invalid_catalog_symbol")
        return self._symbols.get(symbol, ())
