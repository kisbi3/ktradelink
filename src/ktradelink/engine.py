"""Scoped broker sessions and explicit multi-broker reads."""

from collections.abc import Mapping
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass
from datetime import timezone
from decimal import Decimal
from os import getpid
from threading import RLock
from typing import Literal, Never, Self, SupportsIndex

import ktradelink as kt
from ktradelink._credential_runtime import EngineLifetime
from ktradelink._pacing import SharedRequestBudget
from ktradelink._paper import paper_profile
from ktradelink._public_client import (
    ANY_US,
    DOCUMENTED_CANDIDATE,
    ENVIRONMENTS,
    KNOWN_BROKERS,
    _capability,
    _check_symbol,
    _check_venue,
)
from ktradelink._stream import Opening, QuoteStream
from ktradelink._stream_wire import CHANNELS
from ktradelink.catalog import Listing
from ktradelink.diagnostics import Diagnostic, diagnose
from ktradelink.models import (
    Balance,
    Candle,
    Fill,
    Market,
    MinuteCandle,
    OpenOrder,
    OrderBook,
    OrderReceipt,
    Position,
    TickCandle,
    Ticker,
    Trade,
)
from ktradelink.models._validation import US_VENUES

__all__ = ["BrokerEngine", "SessionStatus", "SharedRequestBudget", "TickerResult"]


@dataclass(frozen=True, slots=True)
class SessionStatus:
    """Local indicators only. No connectivity, expiry time or credential data."""

    broker: str
    environment: str
    network_enabled: bool
    token_reusable: bool


@dataclass(frozen=True, slots=True)
class TickerResult:
    """One explicitly selected broker's quote or value-free failure diagnostic."""

    broker: str
    environment: str
    ticker: Ticker | None
    error: Diagnostic | None

    def __post_init__(self) -> None:
        if (type(self.broker) is not str or self.broker not in KNOWN_BROKERS
                or type(self.environment) is not str or self.environment not in ENVIRONMENTS):
            raise kt.InvalidParameter("invalid_ticker_result_source")
        if (self.ticker is None) == (self.error is None):
            raise kt.InvalidParameter("expected_one_ticker_or_diagnostic")
        if self.ticker is not None and (
            type(self.ticker) is not Ticker or self.ticker.broker != self.broker
        ):
            raise kt.InvalidParameter("ticker_result_broker_mismatch")
        if self.error is not None and type(self.error) is not Diagnostic:
            raise kt.InvalidParameter("expected_diagnostic")


def _check_route(broker: str, environment: str, method: str) -> None:
    if type(broker) is not str or broker not in KNOWN_BROKERS:
        raise kt.InvalidParameter("unknown_broker")
    if environment == "paper":
        profile = paper_profile(broker, method)
        if (profile.broker, profile.environment, profile.method, profile.state) != (
            broker, "paper", method, DOCUMENTED_CANDIDATE
        ):
            raise kt.UnsupportedCapability("broker_paper_route_unsupported")
    else:
        row = _capability(broker, environment, method)
        if (row.broker, row.environment, row.method, row.state) != (
            broker, environment, method, DOCUMENTED_CANDIDATE
        ):
            raise kt.UnsupportedCapability("broker_method_not_enabled")


class BrokerEngine:
    """Own at most one client per broker in one explicit environment.

    Adding a broker is local. Each client retains its own credentials, token
    cache, non-blocking pacing and per-read deadline. Reads never discover or
    select another broker implicitly. Use as a context manager.
    """

    __slots__ = ("_clients", "_lifetime", "_deadline_ms", "_environment", "_lock", "_pid",
                 "_budget")

    def __init__(self, *, environment: str, deadline_ms: int = 10_000,
                 request_budget: SharedRequestBudget | None = None):
        if type(environment) is not str or environment not in ENVIRONMENTS:
            raise kt.InvalidParameter("unknown_environment")
        if type(deadline_ms) is not int or not 1 <= deadline_ms <= 60_000:
            raise kt.InvalidParameter("invalid_deadline_ms")
        if request_budget is not None and type(request_budget) is not SharedRequestBudget:
            raise kt.InvalidParameter("invalid_shared_request_budget")
        self._budget = request_budget
        self._environment = environment
        self._deadline_ms = deadline_ms
        self._clients: dict[str, kt.BrokerClient] = {}
        self._lifetime = EngineLifetime()
        self._pid = getpid()
        self._lock = RLock()

    @property
    def environment(self) -> str:
        return self._environment

    @property
    def closed(self) -> bool:
        return self._lifetime.closed or self._pid != getpid()

    @property
    def brokers(self) -> tuple[str, ...]:
        self._check_process()
        with self._lock:
            return () if self.closed else tuple(self._clients)

    def __reduce_ex__(self, protocol: SupportsIndex) -> Never:
        raise TypeError("BrokerEngine cannot be pickled or copied")

    def _check_process(self) -> None:
        if self._pid != getpid():
            self.close()
            raise kt.ClientClosed("client_inherited_from_another_process")

    def __enter__(self) -> Self:
        self._check_process()
        if self.closed:
            raise kt.ClientClosed("engine_closed")
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._close(wait=True)

    def _close(self, *, wait: bool) -> list[QuoteStream]:
        """Without ``wait``, returns at once. The streams that were asked to end are returned."""
        streams: list[QuoteStream] = []
        # One assignment stops even preselected reads and prepared sends.
        self._lifetime.closed = True
        guard = self._lock if self._pid == getpid() else nullcontext()
        clients: dict[str, kt.BrokerClient] = {}
        try:
            # Detach before cleanup so a nested close never reacquires a
            # client's state lock. Never wait on inherited locks after fork.
            with guard:
                clients = self._clients
                if not clients:
                    return streams
                self._clients = {}
            with ExitStack() as cleanup:
                for client in reversed(clients.values()):
                    cleanup.callback(client.close if wait else client._close_now)
                for client in clients.values():  # All at once, so that the waits overlap.
                    streams += client._stop_streams()
        except BaseException:
            # No new registrations are possible. A later close can retry.
            if clients:
                with guard:
                    self._clients = clients
            raise
        return streams

    def add_broker(
        self, broker: str, *, credentials: kt.Credentials, allow_network: bool = False,
        accept_unverified: bool = False, kis_expiry_timezone: timezone | None = None,
        db_production_key_acknowledged: bool = False,
        db_no_prior_token_acknowledged: bool = False, allow_account: bool = False,
        allow_orders: bool = False, allow_live_orders: bool = False,
        max_order_quantity: int | None = None, max_order_value: int | Decimal | None = None,
        max_order_value_usd: int | Decimal | None = None,
    ) -> None:
        """Register one client without sending. Duplicate registrations are rejected."""
        self._check_process()
        with self._lock:
            if self.closed:
                raise kt.ClientClosed("engine_closed")
            _check_route(broker, self.environment, "fetch_ticker")
            if broker in self._clients:
                raise kt.InvalidParameter("broker_already_registered")
            client = kt.connect(
                broker, environment=self.environment, credentials=credentials,
                allow_network=allow_network, accept_unverified=accept_unverified,
                kis_expiry_timezone=kis_expiry_timezone, rate_limit=True,
                deadline_ms=self._deadline_ms, request_budget=self._budget,
                db_production_key_acknowledged=db_production_key_acknowledged,
                db_no_prior_token_acknowledged=db_no_prior_token_acknowledged,
                allow_account=allow_account, allow_orders=allow_orders,
                allow_live_orders=allow_live_orders,
                max_order_quantity=max_order_quantity, max_order_value=max_order_value,
                max_order_value_usd=max_order_value_usd,
            )
            if (client.broker != broker or client.environment != self.environment
                    or client.network_enabled is not allow_network):
                client.close()
                raise kt.UnsupportedCapability("broker_environment_mismatch")
            client._provider.bind_engine(self._lifetime)
            # A nested registration or close can run during construction.
            if self._clients.setdefault(broker, client) is not client:
                client.close()
                raise kt.InvalidParameter("broker_already_registered")
            if self.closed:
                if self._clients.get(broker) is not client:
                    client.close()
                self.close()
                raise kt.ClientClosed("engine_closed")

    def _quote_client(self, broker: str, method: str, venue: str) -> kt.BrokerClient:
        """Route rows describe Korean venues. The client itself checks a US quote."""
        us = type(venue) is str and (venue == ANY_US or venue in US_VENUES)
        return self._client(broker, "fetch_ticker" if us else method)

    def _client(self, broker: str, method: str) -> kt.BrokerClient:
        self._check_process()
        with self._lock:
            if self.closed:
                raise kt.ClientClosed("engine_closed")
            _check_route(broker, self.environment, method)
            client = self._clients.get(broker)
            if client is None:
                raise kt.InvalidParameter("broker_not_registered")
            if client.broker != broker or client.environment != self.environment:
                raise kt.UnsupportedCapability("broker_environment_mismatch")
            return client

    def status(self, broker: str) -> SessionStatus:
        """Inspect one local session without authenticating or testing the gateway."""
        client = self._client(broker, "fetch_ticker")
        return SessionStatus(broker, self.environment, client.network_enabled, client._token_ready())

    def fetch_listing_ticker(self, listing: Listing) -> Ticker:
        """Require the caller's exact environment and independently specified venue."""
        if type(listing) is not Listing:
            raise kt.InvalidParameter("listing_required")
        if listing.environment != self.environment:
            raise kt.UnsupportedCapability("broker_environment_mismatch")
        if listing.venue is None:
            raise kt.InvalidVenue("listing_venue_required")
        return self.fetch_ticker(listing.broker, listing.symbol, venue=listing.venue)

    def fetch_ticker(self, broker: str, symbol: str, *, venue: str = "KRX",
                     params: Mapping[str, object] | None = None) -> Ticker:
        return self._client(broker, "fetch_ticker").fetch_ticker(symbol, venue=venue, params=params)

    def stream(self, broker: str, symbols: list[str] | tuple[str, ...], *,
               channels: tuple[str, ...] = CHANNELS, venue: str = "KRX",
               buffer: int = 10_000) -> QuoteStream:
        """Trades and order books as they happen. See ``BrokerClient.stream()``."""
        return self._open_stream(Opening(), broker, symbols, channels, venue, buffer)

    def _open_stream(self, opening: Opening, broker: str, symbols: list[str] | tuple[str, ...],
                     channels: tuple[str, ...], venue: str, buffer: int) -> QuoteStream:
        return self._client(broker, "fetch_ticker")._open_stream(
            opening, symbols, channels, venue, buffer)

    def fetch_order_book(self, broker: str, symbol: str, *, venue: str = "KRX",
                         limit: int | None = None,
                         params: Mapping[str, object] | None = None) -> OrderBook:
        return self._quote_client(broker, "fetch_order_book", venue).fetch_order_book(
            symbol, venue=venue, limit=limit, params=params,
        )

    def fetch_ohlcv(
        self, broker: str, symbol: str, timeframe: str = "1d", since: int | None = None,
        limit: int | None = None, *, until: int | None = None, venue: str = "KRX",
        adjustment: str, session: str = "regular", params: Mapping[str, object] | None = None,
    ) -> tuple[Candle, ...]:
        return self._quote_client(broker, "fetch_ohlcv", venue).fetch_ohlcv(
            symbol, timeframe, since, limit, until=until, venue=venue,
            adjustment=adjustment, session=session, params=params,
        )

    def load_markets(self, broker: str, *, market: str, reload: bool = False) -> tuple[Market, ...]:
        return self._client(broker, "load_markets").load_markets(market=market, reload=reload)

    def fetch_balance(self, broker: str, *, venue: str = "KRX") -> Balance:
        return self._client(broker, "fetch_balance").fetch_balance(venue=venue)

    def fetch_positions(self, broker: str, *, venue: str = "KRX") -> tuple[Position, ...]:
        return self._client(broker, "fetch_positions").fetch_positions(venue=venue)

    def fetch_minute_ohlcv(
        self, broker: str, symbol: str, minutes: int = 1, *, until_date: str | None = None,
        limit: int | None = None, venue: str = "KRX",
    ) -> tuple[MinuteCandle, ...]:
        return self._quote_client(broker, "fetch_minute_ohlcv", venue).fetch_minute_ohlcv(
            symbol, minutes, until_date=until_date, limit=limit, venue=venue,
        )

    def fetch_tick_ohlcv(
        self, broker: str, symbol: str, ticks: int = 1, *, limit: int | None = None,
        venue: str = "KRX",
    ) -> tuple[TickCandle, ...]:
        return self._quote_client(broker, "fetch_tick_ohlcv", venue).fetch_tick_ohlcv(
            symbol, ticks, limit=limit, venue=venue,
        )

    def fetch_trades(self, broker: str, symbol: str, *, limit: int | None = None,
                     venue: str = "KRX") -> tuple[Trade, ...]:
        return self._quote_client(broker, "fetch_trades", venue).fetch_trades(
            symbol, limit=limit, venue=venue)

    def fetch_open_orders(self, broker: str, symbol: str | None = None, *,
                          venue: str = "KRX") -> tuple[OpenOrder, ...]:
        return self._client(broker, "fetch_open_orders").fetch_open_orders(symbol, venue=venue)

    def fetch_fills(self, broker: str, symbol: str | None = None, *,
                    venue: str = "KRX") -> tuple[Fill, ...]:
        return self._client(broker, "fetch_fills").fetch_fills(symbol, venue=venue)

    def create_order(
        self, broker: str, symbol: str, side: Literal["buy", "sell"], quantity: int, *,
        order_type: Literal["limit", "market"], price: int | Decimal | None = None,
        venue: str = "KRX",
    ) -> OrderReceipt:
        """Send one order at most once. See ``BrokerClient.create_order``."""
        return self._client(broker, "create_order").create_order(
            symbol, side, quantity, order_type=order_type, price=price, venue=venue,
        )

    def amend_order(self, broker: str, order_id: str, symbol: str,
                    quantity: int | None = None, *, price: int | Decimal,
                    venue: str = "KRX") -> OrderReceipt:
        return self._client(broker, "amend_order").amend_order(
            order_id, symbol, quantity, price=price, venue=venue,
        )

    def cancel_order(self, broker: str, order_id: str, symbol: str,
                     quantity: int | None = None, *, venue: str = "KRX") -> OrderReceipt:
        return self._client(broker, "cancel_order").cancel_order(
            order_id, symbol, quantity, venue=venue)

    def fetch_tickers(self, symbol: str, *, brokers: tuple[str, ...],
                      venue: str = "KRX") -> tuple[TickerResult, ...]:
        """One symbol on an explicit ordered selection. No retries or fallback.

        Validate all selections before sending. Each requested broker gets
        its own read budget. SDK failures are reported per broker and do not
        trigger any request outside the selection. Quotes are not simultaneous.
        """
        if type(brokers) is not tuple or not 1 <= len(brokers) <= len(KNOWN_BROKERS):
            raise kt.InvalidParameter("explicit_broker_tuple_required")
        _check_venue(venue)
        selected: dict[str, kt.BrokerClient] = {}
        for broker in brokers:
            client = self._client(broker, "fetch_ticker")
            if broker in selected:
                raise kt.InvalidParameter("duplicate_broker")
            _check_symbol(symbol, broker)
            if not client.network_enabled:
                raise kt.NetworkDisabled("network_not_enabled")
            selected[broker] = client

        results: list[TickerResult] = []
        for broker, client in selected.items():
            try:
                quote = client.fetch_ticker(symbol, venue=venue)
            except kt.KTradeLinkError as error:
                results.append(TickerResult(broker, self.environment, None, diagnose(error)))
            else:
                results.append(TickerResult(broker, self.environment, quote, None))
        return tuple(results)
