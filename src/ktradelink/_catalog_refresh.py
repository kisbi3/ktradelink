"""Single-owner offline staging for one synthetic KIS or Kiwoom board."""

from dataclasses import replace

from ktradelink.catalog import Board, Environment, Listing, MarketCatalog
from ktradelink.errors import InvalidParameter
from ktradelink.models import Market


class CatalogSlot:
    """Publish a complete, validated snapshot in one step. No I/O or implicit TTL."""

    def __init__(self, broker: str, environment: Environment, market: Board):
        if (type(broker) is not str or broker not in ("kis", "kiwoom")
                or type(environment) is not str or environment not in ("live", "paper")
                or type(market) is not str or market not in ("KOSPI", "KOSDAQ")):
            raise InvalidParameter("invalid_catalog_source")
        self._source: tuple[str, Environment, Board] = broker, environment, market
        self._pending: object | None = None
        self._current: tuple[int, MarketCatalog] | None = None
        self._clock: int = 0

    def begin(self) -> object:
        """A new refresh supersedes all previous attempts on this slot."""
        self._pending = object()
        return self._pending

    def invalidate(self) -> None:
        self._pending = self._current = None

    def _advance(self, now_ms: int) -> None:
        if type(now_ms) is not int or now_ms < self._clock:
            raise InvalidParameter("invalid_catalog_clock")
        self._clock = now_ms
        if self._current is not None and now_ms >= self._current[0]:
            self._current = None

    def read(self, *, now_ms: int) -> MarketCatalog | None:
        self._advance(now_ms)
        return None if self._current is None else self._current[1]

    def publish(self, attempt: object, rows: tuple[Listing, ...], *, complete: bool,
                expected_rows: int, now_ms: int, expires_ms: int) -> MarketCatalog:
        """Both completeness and expected count come from the synthetic fixture."""
        if self._pending is None or self._pending is not attempt:
            raise InvalidParameter("stale_catalog_refresh")
        self._pending = None
        self._advance(now_ms)
        if (type(expires_ms) is not int or expires_ms <= now_ms or complete is not True
                or type(rows) is not tuple or type(expected_rows) is not int
                or expected_rows <= 0 or len(rows) != expected_rows):
            raise InvalidParameter("incomplete_catalog_refresh")
        checked = []
        for row in rows:
            if type(row) is not Listing:
                raise InvalidParameter("invalid_listing")
            # Validate restored objects and detach optional details before publication.
            try:
                if row.details is not None and type(row.details) is not Market:
                    raise InvalidParameter("invalid_listing")
                details = None if row.details is None else replace(row.details)
                copy = replace(row, details=details)
            except (AttributeError, ValueError):
                raise InvalidParameter("invalid_listing") from None
            if (copy.broker, copy.environment, copy.market) != self._source or copy.venue is not None:
                raise InvalidParameter("catalog_source_mismatch")
            checked.append(copy)
        candidate = MarketCatalog(checked)
        self._current = expires_ms, candidate
        return candidate
