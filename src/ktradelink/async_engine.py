"""Bounded asyncio access to the existing, explicitly configured BrokerEngine."""

import asyncio
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import timezone
from decimal import Decimal
from functools import partial
from os import getpid
from threading import Event
from time import monotonic
from typing import Any, Literal, Never, Self, SupportsIndex, TypeVar

import ktradelink as kt
from ktradelink._error_codes import shown_detail
from ktradelink._public_client import KNOWN_BROKERS
from ktradelink._stream import CLOSE_S, AsyncQuoteStream, Opening, QuoteStream
from ktradelink._stream_wire import CHANNELS
from ktradelink._transport_status import RequestFailure
from ktradelink.catalog import Listing
from ktradelink.diagnostics import diagnose
from ktradelink.engine import BrokerEngine, SessionStatus, SharedRequestBudget, TickerResult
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

__all__ = ["AsyncBrokerEngine"]

_T = TypeVar("_T")


def _invoke(read: Callable[[], _T]) -> _T | RequestFailure:
    """Report read failures without passing worker exception frames to the caller."""
    try:
        try:
            return read()
        except kt.KTradeLinkError as error:
            report = diagnose(error)
            if report.category != "unexpected" and report.delivery != "unknown":
                # Only exact SDK classes and allowlisted codes cross the boundary.
                return RequestFailure(
                    type(error), report.code or report.category,
                    stage=None if report.stage == "request" else report.stage,
                    delivery=kt.DeliveryState(report.delivery),
                    detail=shown_detail(error.detail),
                )
    except (KeyboardInterrupt, SystemExit, GeneratorExit):
        raise
    except BaseException:
        # Classification can fail too. Neither a worker cancellation nor a
        # group containing it establishes cancellation of the awaiting task.
        pass
    return RequestFailure(kt.TransportError, "async_read_failed", delivery=kt.DeliveryState.UNKNOWN)


class AsyncBrokerEngine:
    """One loop and one environment per async context, with no retry or backlog.

    Each admitted call runs the corresponding synchronous SDK operation in a
    dedicated pool. Cancelling the await does not undo or interrupt that operation.
    Its slot remains occupied until completion, including all reads of a batch.
    """

    __slots__ = ("_ending", "_engine", "_limit", "_loop", "_pending", "_pid", "_pool")

    def __init__(self, *, environment: str, deadline_ms: int = 10_000,
                 max_concurrency: int = len(KNOWN_BROKERS),
                 request_budget: SharedRequestBudget | None = None):
        if type(max_concurrency) is not int or not 1 <= max_concurrency <= len(KNOWN_BROKERS):
            raise kt.InvalidParameter("invalid_async_concurrency")
        self._engine = BrokerEngine(environment=environment, deadline_ms=deadline_ms,
                                    request_budget=request_budget)
        self._pid = getpid()
        self._limit = max_concurrency
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pool: ThreadPoolExecutor | None = None
        self._pending: set[asyncio.Future[Any]] = set()
        self._ending: list[QuoteStream] = []  # Streams whose threads aclose() waits for.

    @property
    def environment(self) -> str:
        return self._engine.environment

    @property
    def brokers(self) -> tuple[str, ...]:
        return self._engine.brokers

    @property
    def closed(self) -> bool:
        return self._engine.closed

    def __reduce_ex__(self, protocol: SupportsIndex) -> Never:
        raise TypeError("AsyncBrokerEngine cannot be pickled or copied")

    async def __aenter__(self) -> Self:
        if self.closed:
            raise kt.ClientClosed("engine_closed")
        if self._loop is not None:
            raise kt.InvalidParameter("async_engine_already_active")
        loop = asyncio.get_running_loop()
        try:
            self._pool = ThreadPoolExecutor(max_workers=self._limit, thread_name_prefix="ktradelink")
            self._loop = loop
        except BaseException as exc:
            self._stop_admission()
            if not isinstance(exc, Exception):
                raise
        else:
            return self
        raise kt.TransportError("async_worker_unavailable", delivery=kt.DeliveryState.NOT_SENT)

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    def _active_loop(self) -> asyncio.AbstractEventLoop:
        if self.closed:
            raise kt.ClientClosed("engine_closed")
        if self._loop is None:
            raise kt.InvalidParameter("async_context_required")
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not self._loop:
            raise kt.InvalidParameter("async_loop_mismatch")
        return self._loop

    def add_broker(
        self, broker: str, *, credentials: kt.Credentials, allow_network: bool = False,
        accept_unverified: bool = False, kis_expiry_timezone: timezone | None = None,
        db_production_key_acknowledged: bool = False,
        db_no_prior_token_acknowledged: bool = False, allow_account: bool = False,
        allow_orders: bool = False, allow_live_orders: bool = False,
        max_order_quantity: int | None = None, max_order_value: int | Decimal | None = None,
        max_order_value_usd: int | Decimal | None = None,
    ) -> None:
        """Local registration only. Network access remains off by default."""
        self._active_loop()
        self._engine.add_broker(
            broker, credentials=credentials, allow_network=allow_network,
            accept_unverified=accept_unverified, kis_expiry_timezone=kis_expiry_timezone,
            db_production_key_acknowledged=db_production_key_acknowledged,
            db_no_prior_token_acknowledged=db_no_prior_token_acknowledged,
            allow_account=allow_account, allow_orders=allow_orders,
            allow_live_orders=allow_live_orders,
            max_order_quantity=max_order_quantity, max_order_value=max_order_value,
            max_order_value_usd=max_order_value_usd,
        )

    def status(self, broker: str) -> SessionStatus:
        """Inspect the local session on its owning loop without scheduling I/O."""
        self._active_loop()
        return self._engine.status(broker)

    def _retire(self, job: asyncio.Future[Any]) -> None:
        self._pending.discard(job)
        if not job.cancelled():
            job.exception()  # An abandoned await must not produce an unhandled exception log.

    async def _read(self, read: Callable[[], _T]) -> _T:
        loop = self._active_loop()
        if len(self._pending) >= self._limit:
            # shield() can return an already-completed future inline, before
            # its done callbacks get a loop turn. Count only unfinished jobs.
            for job in tuple(self._pending):
                if job.done():
                    self._retire(job)
            if len(self._pending) >= self._limit:
                raise kt.RateLimitExceeded("async_read_capacity")
        assert self._pool is not None
        # submit() can fail after a worker has already dequeued the call.
        # No worker may enter the SDK until the loop owns its completion.
        registered = Event()
        admitted = False

        def gated(operation: Callable[[], _T]) -> _T | RequestFailure:
            registered.wait()
            if not admitted:
                return RequestFailure(kt.ClientClosed, "async_submission_aborted")
            if self._engine.closed:
                return RequestFailure(kt.ClientClosed, "engine_closed")
            return _invoke(operation)

        try:
            job = loop.run_in_executor(self._pool, gated, read)
            # Both retirement and shield install callbacks. Keep the gate
            # closed until all registrations and pending tracking succeed.
            job.add_done_callback(self._retire)
            waiter = asyncio.shield(job)
            self._pending.add(job)
            admitted = True
        except BaseException as exc:
            self._stop_admission()
            if not isinstance(exc, Exception):
                raise
        finally:
            registered.set()
        if not admitted:
            raise kt.TransportError("async_worker_unavailable", delivery=kt.DeliveryState.UNKNOWN)
        result = await waiter
        if isinstance(result, RequestFailure):
            raise result.exception()
        return result

    def _stop_admission(self) -> None:
        try:
            self._ending += self._engine._close(wait=False)  # The loop must go on running.
        finally:
            if self._pool is not None:
                pool, self._pool = self._pool, None
                # Cancelling queued futures would turn a later submit failure into
                # CancelledError for an unrelated waiter. Let the gate report closure.
                pool.shutdown(wait=False)

    async def aclose(self) -> None:
        """Stop admission, close registered clients, then drain even cancelled awaits.

        Waits up to five seconds for the threads of open streams. The event loop goes on meanwhile.
        """
        if self._pid != getpid():
            self._engine.close()  # No inherited executor or loop locks in the child.
            return
        if self._loop is not None and asyncio.get_running_loop() is not self._loop:
            raise kt.InvalidParameter("async_loop_mismatch")
        try:
            self._stop_admission()
        finally:
            interrupted = await self._drain()
        if interrupted:
            raise asyncio.CancelledError

    async def _drain(self) -> bool:
        """Finish admitted work even when client cleanup raised. Report cancellation separately."""
        interrupted = False
        if self._pending:
            drain = asyncio.gather(*self._pending, return_exceptions=True)
            while not drain.done():
                try:
                    await asyncio.shield(drain)
                except asyncio.CancelledError:
                    interrupted = True
            # gather can finish inline before a completed job's callback
            # runs. Admission has stopped and every tracked job is now done.
            self._pending.clear()
        stop = monotonic() + CLOSE_S
        while any(not stream.closed for stream in self._ending) and monotonic() < stop:
            try:
                await asyncio.sleep(0.01)
            except asyncio.CancelledError:
                interrupted = True
        self._ending.clear()
        return interrupted

    async def fetch_ticker(self, broker: str, symbol: str, *, venue: str = "KRX",
                           params: Mapping[str, object] | None = None) -> Ticker:
        return await self._read(partial(
            self._engine.fetch_ticker, broker, symbol, venue=venue, params=params,
        ))

    async def stream(self, broker: str, symbols: list[str] | tuple[str, ...], *,
                     channels: tuple[str, ...] = CHANNELS, venue: str = "KRX",
                     buffer: int = 10_000) -> AsyncQuoteStream:
        """Trades and order books as they happen. See ``BrokerClient.stream()``.

            async with await engine.stream("kiwoom", ["005930"]) as stream:
                async for event in stream:
                    ...

        Only opening it takes a place in the pool. Cancelling the await stops the opening:
        a request already sent is finished, and no other request or connection follows.
        """
        opening = Opening()
        if type(symbols) is list:
            symbols = tuple(symbols)  # Another task may change the list meanwhile.
        try:
            return AsyncQuoteStream(await self._read(partial(
                self._engine._open_stream, opening, broker, symbols, channels, venue, buffer)))
        except asyncio.CancelledError:
            opening.cancel()
            raise

    async def fetch_listing_ticker(self, listing: Listing) -> Ticker:
        """Run the same listing and venue checks as the synchronous engine."""
        return await self._read(partial(self._engine.fetch_listing_ticker, listing))

    async def fetch_tickers(self, symbol: str, *, brokers: tuple[str, ...],
                            venue: str = "KRX") -> tuple[TickerResult, ...]:
        """Run the SDK's ordered, prevalidated batch as one admitted operation."""
        return await self._read(partial(
            self._engine.fetch_tickers, symbol, brokers=brokers, venue=venue,
        ))

    async def fetch_order_book(self, broker: str, symbol: str, *, venue: str = "KRX",
                               limit: int | None = None,
                               params: Mapping[str, object] | None = None) -> OrderBook:
        return await self._read(partial(
            self._engine.fetch_order_book, broker, symbol, venue=venue, limit=limit, params=params,
        ))

    async def fetch_ohlcv(
        self, broker: str, symbol: str, timeframe: str = "1d", since: int | None = None,
        limit: int | None = None, *, until: int | None = None, venue: str = "KRX",
        adjustment: str, session: str = "regular", params: Mapping[str, object] | None = None,
    ) -> tuple[Candle, ...]:
        return await self._read(partial(
            self._engine.fetch_ohlcv, broker, symbol, timeframe, since, limit,
            until=until, venue=venue, adjustment=adjustment, session=session, params=params,
        ))

    async def load_markets(self, broker: str, *, market: str,
                           reload: bool = False) -> tuple[Market, ...]:
        return await self._read(partial(
            self._engine.load_markets, broker, market=market, reload=reload,
        ))

    async def fetch_balance(self, broker: str, *, venue: str = "KRX") -> Balance:
        return await self._read(partial(self._engine.fetch_balance, broker, venue=venue))

    async def fetch_positions(self, broker: str, *, venue: str = "KRX") -> tuple[Position, ...]:
        return await self._read(partial(self._engine.fetch_positions, broker, venue=venue))

    async def fetch_minute_ohlcv(
        self, broker: str, symbol: str, minutes: int = 1, *, until_date: str | None = None,
        limit: int | None = None, venue: str = "KRX",
    ) -> tuple[MinuteCandle, ...]:
        return await self._read(partial(
            self._engine.fetch_minute_ohlcv, broker, symbol, minutes,
            until_date=until_date, limit=limit, venue=venue,
        ))

    async def fetch_tick_ohlcv(
        self, broker: str, symbol: str, ticks: int = 1, *, limit: int | None = None,
        venue: str = "KRX",
    ) -> tuple[TickCandle, ...]:
        return await self._read(partial(
            self._engine.fetch_tick_ohlcv, broker, symbol, ticks, limit=limit, venue=venue,
        ))

    async def fetch_trades(self, broker: str, symbol: str, *, limit: int | None = None,
                           venue: str = "KRX") -> tuple[Trade, ...]:
        return await self._read(partial(
            self._engine.fetch_trades, broker, symbol, limit=limit, venue=venue))

    async def fetch_open_orders(
        self, broker: str, symbol: str | None = None, *, venue: str = "KRX",
    ) -> tuple[OpenOrder, ...]:
        return await self._read(partial(self._engine.fetch_open_orders, broker, symbol, venue=venue))

    async def fetch_fills(
        self, broker: str, symbol: str | None = None, *, venue: str = "KRX",
    ) -> tuple[Fill, ...]:
        return await self._read(partial(self._engine.fetch_fills, broker, symbol, venue=venue))

    async def _order(self, send: Callable[[], OrderReceipt]) -> OrderReceipt:
        """Any doubt about the worker becomes doubt about the order, never a safe retry."""
        try:
            return await self._read(send)
        except kt.KTradeLinkError as error:
            # A doubtful token request was never followed by the order.
            if (type(error) is kt.OrderOutcomeUnknown or error.stage == "token"
                    or error.delivery is not kt.DeliveryState.UNKNOWN):
                raise
            reason = error.reason
        raise kt.OrderOutcomeUnknown(reason, delivery=kt.DeliveryState.UNKNOWN, stage="order")

    async def create_order(
        self, broker: str, symbol: str, side: Literal["buy", "sell"], quantity: int, *,
        order_type: Literal["limit", "market"], price: int | Decimal | None = None,
        venue: str = "KRX",
    ) -> OrderReceipt:
        """Same single send as ``BrokerEngine``. Cancelling the await does not cancel the order."""
        return await self._order(partial(
            self._engine.create_order, broker, symbol, side, quantity,
            order_type=order_type, price=price, venue=venue,
        ))

    async def amend_order(self, broker: str, order_id: str, symbol: str,
                          quantity: int | None = None, *, price: int | Decimal,
                          venue: str = "KRX") -> OrderReceipt:
        return await self._order(partial(
            self._engine.amend_order, broker, order_id, symbol, quantity, price=price, venue=venue,
        ))

    async def cancel_order(self, broker: str, order_id: str, symbol: str,
                           quantity: int | None = None, *, venue: str = "KRX") -> OrderReceipt:
        return await self._order(partial(
            self._engine.cancel_order, broker, order_id, symbol, quantity, venue=venue,
        ))
