"""Async lifecycle and scheduling with synthetic responses only."""

import asyncio
import copy
import gc
import http.client
import pickle
import traceback
import weakref
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from functools import partial
from threading import Event, Thread, get_ident
from unittest.mock import Mock

import pytest

import ktradelink as kt
from ktradelink import async_engine
from ktradelink._credential_runtime import InMemoryCredentialProvider
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.catalog import Listing
from ktradelink.diagnostics import diagnose, recovery_hint
from ktradelink.engine import BrokerEngine, SharedRequestBudget
from ktradelink.models import Candle, Market, OrderBook, Ticker
from tests import test_load_markets as listings
from tests import test_public_fetch_ohlcv as daily
from tests import test_public_fetch_order_book as books
from tests.test_broker_engine import QUOTES, SYMBOL, TOKENS, add, response
from tests.test_public_fetch_ticker import HOSTS, NOW_MS, Clock, connection, serve

MARKER = "SYNTHETIC_PRIVATE_TEXT"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    # asyncio may create a local socket pair for its own wakeups.
    monkeypatch.setattr(http.client, "HTTPSConnection", Mock(side_effect=AssertionError))
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: NOW_MS)
    clock = Clock(0)
    monkeypatch.setattr("ktradelink._pacing.monotonic_ns", clock)
    return clock


@pytest.mark.parametrize("invalid", [True, 0, -1, 7, None, 1.0])
def test_bounds_and_explicit_environment(invalid):
    with pytest.raises(kt.InvalidParameter):
        AsyncBrokerEngine(environment="paper", max_concurrency=invalid)
    with pytest.raises(TypeError):
        AsyncBrokerEngine()
    with pytest.raises(kt.InvalidParameter):
        AsyncBrokerEngine(environment="simulation")
    with pytest.raises(kt.InvalidParameter):
        AsyncBrokerEngine(environment="paper", deadline_ms=None)


def test_local_status_and_listing_gates_never_issue_a_token():
    async def scenario():
        engine = AsyncBrokerEngine(environment="paper")
        with pytest.raises(kt.InvalidParameter, match="async_context_required"):
            engine.status("kiwoom")
        async with engine:
            add(engine, "kiwoom", enabled=False)
            status = engine.status("kiwoom")
            assert not status.network_enabled and not status.token_reusable
            with pytest.raises(kt.InvalidVenue, match="listing_venue_required"):
                await engine.fetch_listing_ticker(Listing("kiwoom", "paper", "KOSPI", SYMBOL))
            with pytest.raises(kt.UnsupportedCapability, match="broker_environment_mismatch"):
                await engine.fetch_listing_ticker(Listing("kiwoom", "live", "KOSPI", SYMBOL, "KRX"))
            with pytest.raises(kt.NetworkDisabled):
                await engine.fetch_listing_ticker(Listing("kiwoom", "paper", "KOSPI", SYMBOL, "KRX"))
            assert engine.status("kiwoom") == status
        with pytest.raises(kt.ClientClosed):
            engine.status("kiwoom")

    asyncio.run(scenario())


def test_sync_and_async_engines_share_only_admission(monkeypatch):
    with pytest.raises(kt.InvalidParameter, match="invalid_shared_request_budget"):
        AsyncBrokerEngine(environment="paper", request_budget=True)
    budget = SharedRequestBudget()
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    factory = serve(monkeypatch, connection(request=OSError()))
    with BrokerEngine(environment="paper", request_budget=budget) as first:
        add(first, "kiwoom")
        with pytest.raises(kt.TransportError) as original:
            first.fetch_ticker("kiwoom", SYMBOL)
        assert original.value.delivery is kt.DeliveryState.UNKNOWN

    async def scenario():
        async with AsyncBrokerEngine(environment="paper", request_budget=budget) as second:
            add(second, "kiwoom")
            with pytest.raises(kt.RateLimitExceeded, match="local_rate_limit") as limited:
                await second.fetch_listing_ticker(Listing("kiwoom", "paper", "KOSPI", SYMBOL, "KRX"))
            assert limited.value.stage == "token"
            assert limited.value.delivery is kt.DeliveryState.NOT_SENT
            assert not second.status("kiwoom").token_reusable

    asyncio.run(scenario())
    assert factory.call_count == 1


@pytest.mark.parametrize(("reason", "hint"), [
    ("token_invalid_before_send", "check_session"),
    ("token_exchange_already_in_flight", "review_failure"),
    ("toss_quote_write_in_flight", "review_failure"),
    ("credential_changed_before_send", "check_credentials_and_environment"),
    ("http_unauthorized", "check_session"),
    ("http_forbidden", "review_failure"),
    ("http_server_error", "check_broker_status"),
    ("http_status_rejected", "check_response_source"),
    ("redirect_refused", "check_response_source"),
    ("quote_status_not_success", "check_broker_status"),
    ("quote_status_missing", "check_response_source"),
    ("quote_status_invalid", "check_response_source"),
    ("order_book_depth_mismatch", "check_response_source"),
])
def test_safe_session_reasons_survive_worker_boundary(monkeypatch, reason, hint):
    failure = kt.TransportError(reason, stage="quote", detail=MARKER)
    monkeypatch.setattr(BrokerEngine, "fetch_ticker", Mock(side_effect=failure))

    async def scenario():
        async with AsyncBrokerEngine(environment="paper") as engine:
            with pytest.raises(kt.TransportError) as caught:
                await engine.fetch_ticker("kiwoom", SYMBOL)
            report = diagnose(caught.value)
            assert report.code == reason and recovery_hint(report) == hint
            assert report.stage == "quote" and report.delivery == "not_sent"
            assert MARKER not in repr((caught.value, vars(caught.value)))

    asyncio.run(scenario())


def test_context_and_synchronous_gates():
    async def scenario():
        engine = AsyncBrokerEngine(environment="paper")
        with pytest.raises(kt.InvalidParameter, match="context"):
            await engine.fetch_ticker("kis", SYMBOL)
        async with engine:
            with pytest.raises(kt.InvalidParameter):
                await engine.__aenter__()
            for op in (copy.copy, copy.deepcopy, pickle.dumps):
                with pytest.raises(TypeError):
                    op(engine)
            with pytest.raises(kt.UnsupportedCapability):
                add(engine, "db")
            with pytest.raises(kt.UnsupportedCapability):
                engine.add_broker("kiwoom", credentials=kt.Credentials("TEST", MARKER),
                                  allow_network=True)
            engine.add_broker("kiwoom", credentials=kt.Credentials("TEST", MARKER))
            assert MARKER not in repr(engine)
            assert engine.environment == "paper" and engine.brokers == ("kiwoom",)
            with pytest.raises(kt.NetworkDisabled):
                await engine.fetch_ticker("kiwoom", SYMBOL)
            with pytest.raises(kt.NetworkDisabled):
                await engine.load_markets("kiwoom", market="KOSPI")
            with pytest.raises(kt.UnsupportedCapability):
                await engine.cancel_order("kiwoom", "0000001", SYMBOL, 1)
        assert engine.closed and not engine.brokers
        await engine.aclose()
        with pytest.raises(kt.ClientClosed):
            await engine.__aenter__()
        with pytest.raises(kt.ClientClosed):
            add(engine, "kiwoom")
        with pytest.raises(kt.ClientClosed):
            await engine.fetch_ticker("kiwoom", SYMBOL)
        http.client.HTTPSConnection.assert_not_called()

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
def test_pool_creation_failure_never_opens_engine(monkeypatch, failure):
    create = Mock(side_effect=failure(MARKER))
    monkeypatch.setattr(async_engine, "ThreadPoolExecutor", create)

    async def scenario():
        engine = AsyncBrokerEngine(environment="paper")
        expected = kt.TransportError if failure is RuntimeError else KeyboardInterrupt
        with pytest.raises(expected) as caught:
            async with engine:
                pytest.fail("worker pool was unavailable")
        if failure is RuntimeError:
            error = caught.value
            assert error.reason == "async_worker_unavailable"
            assert error.delivery is kt.DeliveryState.NOT_SENT
            assert recovery_hint(diagnose(error)) == "check_worker_pool"
            assert error.__cause__ is error.__context__ is None
            assert MARKER not in repr((error, vars(error)))
        assert engine.closed and not engine.brokers and not engine._pending
        assert engine._pool is None
        with pytest.raises(kt.ClientClosed):
            add(engine, "kiwoom", False)
        with pytest.raises(kt.ClientClosed):
            await engine.fetch_ticker("kiwoom", SYMBOL)
        with pytest.raises(kt.ClientClosed):
            await engine.__aenter__()
        await engine.aclose()
        create.assert_called_once()
        http.client.HTTPSConnection.assert_not_called()

    asyncio.run(scenario())


def test_another_loop_cannot_dispatch_or_close():
    async def attempt(engine):
        with pytest.raises(kt.InvalidParameter, match="loop_mismatch"):
            add(engine, "kiwoom")
        with pytest.raises(kt.InvalidParameter, match="loop_mismatch"):
            await engine.fetch_ticker("kiwoom", SYMBOL)
        with pytest.raises(kt.InvalidParameter, match="loop_mismatch"):
            await engine.aclose()

    async def scenario():
        async with AsyncBrokerEngine(environment="paper") as engine:
            await asyncio.to_thread(asyncio.run, attempt(engine))
            assert not engine.closed

    asyncio.run(scenario())


def test_inherited_engine_never_touches_an_inherited_pool(monkeypatch):
    async def scenario():
        engine = AsyncBrokerEngine(environment="paper")
        async with engine:
            with monkeypatch.context() as patch:
                patch.setattr(async_engine, "getpid", lambda: -1)
                patch.setattr("ktradelink.engine.getpid", lambda: -1)
                patch.setattr(engine._pool, "shutdown", Mock(side_effect=AssertionError))
                with pytest.raises(kt.ClientClosed):
                    await engine.fetch_ticker("kiwoom", SYMBOL)
                await engine.aclose()

    asyncio.run(scenario())


def test_reads_overlap_off_loop_and_do_not_exceed_capacity(monkeypatch):
    async def scenario():
        loop = asyncio.get_running_loop()
        gate = Event()
        started = {broker: asyncio.Event() for broker in ("kis", "kiwoom")}
        threads = set()

        def read(self, broker, symbol, **kwargs):
            threads.add(get_ident())
            loop.call_soon_threadsafe(started[broker].set)
            if not gate.wait(5):
                raise AssertionError("event loop was blocked")
            return Ticker(symbol, "KRX", broker, Decimal("12.000"))

        monkeypatch.setattr(BrokerEngine, "fetch_ticker", read)
        async with AsyncBrokerEngine(environment="paper", max_concurrency=2) as engine:
            tasks = [asyncio.create_task(engine.fetch_ticker(b, SYMBOL)) for b in started]
            try:
                for event in started.values():
                    await asyncio.wait_for(event.wait(), timeout=3)
                assert get_ident() not in threads and len(threads) == 2
                with pytest.raises(kt.RateLimitExceeded) as rejected:
                    await engine.fetch_ticker("kiwoom", SYMBOL)
                assert rejected.value.delivery is kt.DeliveryState.NOT_SENT
                assert recovery_hint(diagnose(rejected.value)) == "check_async_capacity"
            finally:
                gate.set()
            assert [row.broker for row in await asyncio.gather(*tasks)] == list(started)
            assert (await engine.fetch_ticker("kis", SYMBOL)).broker == "kis"

    asyncio.run(scenario())


def test_cancelled_waiter_cannot_free_a_shared_token_slot(monkeypatch, offline):
    budget = SharedRequestBudget()
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)

    async def scenario():
        loop = asyncio.get_running_loop()
        entered, finish = asyncio.Event(), Event()

        def stalled_read(limit):
            loop.call_soon_threadsafe(entered.set)
            finish.wait(10)
            raise OSError(MARKER)

        pending = connection()
        pending.getresponse.return_value.read.side_effect = stalled_read
        factory = serve(monkeypatch, pending)
        async with (AsyncBrokerEngine(environment="paper", request_budget=budget) as first,
                    AsyncBrokerEngine(environment="paper", request_budget=budget) as second):
            add(first, "kiwoom")
            add(second, "kiwoom")
            task = asyncio.create_task(first.fetch_ticker("kiwoom", SYMBOL))
            try:
                await asyncio.wait_for(entered.wait(), timeout=5)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                offline.now += 61_000_000_000
                with pytest.raises(kt.RateLimitExceeded, match="local_rate_limit") as blocked:
                    await second.fetch_ticker("kiwoom", SYMBOL)
                assert blocked.value.delivery is kt.DeliveryState.NOT_SENT
                assert blocked.value.stage == "token"
            finally:
                finish.set()
        assert factory.call_count == 1
        assert budget.allows("kiwoom", "paper", "token", "/token")

    asyncio.run(scenario())


@pytest.mark.parametrize("operation", ["clear", "retire"])
def test_interrupted_client_cleanup_still_shuts_down_and_drains_workers(monkeypatch, operation):
    class Interrupted(BaseException):
        pass

    async def scenario():
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), Event()
        original = getattr(InMemoryCredentialProvider, operation)

        def read(*args, **kwargs):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
            raise kt.ClientClosed("client_closed")

        def interrupt(provider, *args):
            if provider is not client._provider:
                return original(provider, *args)
            monkeypatch.setattr(InMemoryCredentialProvider, operation, original)
            loop.call_soon(release.set)
            raise Interrupted

        monkeypatch.setattr(BrokerEngine, "fetch_ticker", read)
        async with AsyncBrokerEngine(environment="paper") as engine:
            add(engine, "kis", False)
            add(engine, "kiwoom", False)
            client = engine._engine._clients["kiwoom"]
            task = asyncio.create_task(engine.fetch_ticker("kiwoom", SYMBOL))
            await asyncio.wait_for(started.wait(), timeout=3)
            monkeypatch.setattr(InMemoryCredentialProvider, operation, interrupt)
            with pytest.raises(Interrupted):
                await engine.aclose()
            assert engine.closed and engine._pool is None and not engine._pending
            assert client.closed
            with pytest.raises(kt.ClientClosed):
                await engine.fetch_ticker("kiwoom", SYMBOL)
            with pytest.raises(kt.ClientClosed):
                await task
        assert not client._provider._entries

    asyncio.run(scenario())


def test_cancelled_waiter_retains_capacity_and_close_drains_late_error(monkeypatch):
    async def scenario():
        loop = asyncio.get_running_loop()
        unhandled = []
        loop.set_exception_handler(lambda loop, context: unhandled.append(context))
        started, release, finished = asyncio.Event(), Event(), Event()
        calls = []

        def delayed(self, broker, *args, **kwargs):
            calls.append(broker)
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise AssertionError
            finished.set()
            raise RuntimeError(MARKER)

        monkeypatch.setattr(BrokerEngine, "fetch_ticker", delayed)
        async with AsyncBrokerEngine(environment="paper", max_concurrency=1) as engine:
            add(engine, "kiwoom", False)
            task = asyncio.create_task(engine.fetch_ticker("kiwoom", SYMBOL))
            try:
                await asyncio.wait_for(started.wait(), timeout=3)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                with pytest.raises(kt.RateLimitExceeded):
                    await engine.fetch_ticker("kiwoom", SYMBOL)
                closing = asyncio.create_task(engine.aclose())
                await asyncio.sleep(0)
                assert engine.closed and not engine.brokers and not closing.done()
                closing.cancel()
                await asyncio.sleep(0)
                assert not closing.done()
            finally:
                release.set()
            with pytest.raises(asyncio.CancelledError):
                await closing
            assert finished.is_set() and not engine._pending
        assert calls == ["kiwoom"] and not unhandled

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", [
    ValueError(MARKER), kt.TransportError(MARKER, stage="token", detail=MARKER,
                                         delivery=kt.DeliveryState.UNKNOWN),
])
def test_worker_error_is_sanitised_with_no_chain(monkeypatch, failure):
    read = Mock(side_effect=failure)
    monkeypatch.setattr(BrokerEngine, "fetch_ticker", read)

    async def scenario():
        async with AsyncBrokerEngine(environment="paper") as engine:
            with pytest.raises(kt.TransportError) as caught:
                await engine.fetch_ticker("kiwoom", SYMBOL)
            error = caught.value
            assert error.__cause__ is error.__context__ is None
            assert error.delivery is kt.DeliveryState.UNKNOWN
            assert MARKER not in repr((error, vars(error)))
            read.assert_called_once()

    asyncio.run(scenario())


def test_worker_cancellation_is_not_a_cancelled_waiter():
    class CancelledMapping(dict):
        def __len__(self):
            raise asyncio.CancelledError(MARKER)

    async def scenario():
        async with AsyncBrokerEngine(environment="paper", max_concurrency=1) as engine:
            add(engine, "kiwoom", False)
            task = asyncio.create_task(
                engine.fetch_ticker("kiwoom", SYMBOL, params=CancelledMapping()),
            )
            with pytest.raises(kt.TransportError, match="async_read_failed") as caught:
                await task
            assert not task.cancelled()
            error = caught.value
            assert error.delivery is kt.DeliveryState.UNKNOWN
            report = diagnose(error)
            assert report.code == "async_read_failed"
            assert recovery_hint(report) == "verify_delivery_before_retry"
            assert error.__cause__ is error.__context__ is None
            assert MARKER not in repr((error, vars(error)))
            with pytest.raises(kt.NetworkDisabled):
                await engine.fetch_ticker("kiwoom", SYMBOL)
            http.client.HTTPSConnection.assert_not_called()

    asyncio.run(scenario())


@pytest.mark.parametrize("case", ["cancel_group", "missing_field", "classification"])
def test_unexpected_worker_failures_remain_private(monkeypatch, case):
    failure = kt.InvalidParameter(MARKER)
    if case == "missing_field":
        del failure.stage
    elif case == "classification":
        monkeypatch.setattr(async_engine, "diagnose", Mock(side_effect=RuntimeError(MARKER)))

    class Params(dict):
        def __len__(self):
            if case == "cancel_group":
                raise BaseExceptionGroup(MARKER, [asyncio.CancelledError(MARKER)])
            raise failure

    async def scenario():
        async with AsyncBrokerEngine(environment="paper") as engine:
            add(engine, "kiwoom", False)
            with pytest.raises(kt.TransportError, match="async_read_failed") as caught:
                await engine.fetch_ticker("kiwoom", SYMBOL, params=Params())
            error = caught.value
            assert error.delivery is kt.DeliveryState.UNKNOWN
            assert error.__cause__ is error.__context__ is None
            assert MARKER not in repr((error, vars(error)))
            assert "_invoke" not in {f.name for f in traceback.extract_tb(error.__traceback__)}
            http.client.HTTPSConnection.assert_not_called()

    asyncio.run(scenario())


def test_handled_worker_error_keeps_no_worker_traceback_or_request_cycle():
    class Params(dict):
        pass

    async def fail_once(engine):
        params = Params(extra=MARKER)
        ref = weakref.ref(params)
        try:
            await engine.fetch_ticker("kiwoom", SYMBOL, params=params)
        except kt.InvalidParameter as error:
            frames = {frame.name for frame in traceback.extract_tb(error.__traceback__)}
            assert not frames.intersection({"gated", "_invoke"})
            assert error.__cause__ is error.__context__ is None
        else:
            pytest.fail("expected invalid parameters")
        return ref

    async def scenario():
        async with AsyncBrokerEngine(environment="paper", max_concurrency=1) as engine:
            add(engine, "kiwoom", False)
            collecting = gc.isenabled()
            gc.disable()
            try:
                ref = await fail_once(engine)
                # Dispatch on the same worker so it has released the first work item.
                with pytest.raises(kt.NetworkDisabled):
                    await engine.fetch_ticker("kiwoom", SYMBOL)
                assert ref() is None
            finally:
                if collecting:
                    gc.enable()

    asyncio.run(scenario())


def test_typed_batch_prevalidation_and_partial_outcome(monkeypatch):
    pytest.importorskip("_ktradelink_native")
    factory = serve(monkeypatch, connection(401, MARKER.encode()),
                    response(TOKENS["kis"]), response(QUOTES["kis"]))

    async def scenario():
        async with AsyncBrokerEngine(environment="paper", max_concurrency=1) as engine:
            add(engine, "kis")
            add(engine, "kiwoom")
            with pytest.raises(kt.InvalidParameter):
                await engine.fetch_tickers(SYMBOL, brokers=("kis", "kis"))
            factory.assert_not_called()
            failed, ok = await engine.fetch_tickers(SYMBOL, brokers=("kiwoom", "kis"))
            assert failed.error.category == "authentication" and failed.ticker is None
            assert MARKER not in repr(failed)
            assert ok.ticker.broker == "kis" and ok.error is None
            assert [c.args[0] for c in factory.call_args_list] == [
                HOSTS[b, "paper"][0] for b in ("kiwoom", "kis", "kis")
            ]

    asyncio.run(scenario())


def test_typed_reads_share_the_existing_client_pacing_and_token(monkeypatch, offline):
    pytest.importorskip("_ktradelink_native")
    factory = serve(
        monkeypatch, response(TOKENS["kiwoom"]), response(QUOTES["kiwoom"]),
        books.connection(books.payload("kiwoom")),
        daily.connection(daily.page("20261103", "20261102")),
        listings.token(), listings.response(listings.ROW),
    )

    async def scenario():
        async with AsyncBrokerEngine(environment="paper") as engine:
            add(engine, "kiwoom")
            assert type(await engine.fetch_ticker("kiwoom", SYMBOL)) is Ticker
            with pytest.raises(kt.RateLimitExceeded, match="local_rate_limit"):
                await engine.fetch_order_book("kiwoom", SYMBOL)
            offline.now += 1_000_000_000
            book = await engine.fetch_order_book("kiwoom", SYMBOL, limit=1)
            assert type(book) is OrderBook and len(book.bids) == 1
            offline.now += 1_000_000_000
            candles = await engine.fetch_ohlcv("kiwoom", **daily.QUERY)
            assert len(candles) == 2 and type(candles[0]) is Candle
        async with AsyncBrokerEngine(environment="live") as engine:
            add(engine, "toss")
            markets = await engine.load_markets("toss", market="KOSPI")
            assert type(markets[0]) is Market
        assert factory.call_count == 6

    asyncio.run(scenario())


def test_executor_start_failure_closes_admission_without_raw_exception(monkeypatch):
    async def scenario():
        async with AsyncBrokerEngine(environment="paper") as engine:
            add(engine, "kiwoom")
            rejected = Mock(side_effect=RuntimeError(MARKER))
            monkeypatch.setattr(engine._pool, "submit", rejected)
            with pytest.raises(kt.TransportError, match="async_worker_unavailable") as caught:
                await engine.fetch_ticker("kiwoom", SYMBOL)
            assert caught.value.__context__ is None
            assert caught.value.delivery is kt.DeliveryState.UNKNOWN
            assert engine.closed and not engine.brokers
            with pytest.raises(kt.ClientClosed):
                await engine.fetch_ticker("kiwoom", SYMBOL)
            rejected.assert_called_once()

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel_waiter", [False, True])
def test_submit_failure_does_not_cancel_an_earlier_waiter(monkeypatch, cancel_waiter):
    async def scenario():
        loop = asyncio.get_running_loop()
        starting, release = asyncio.Event(), Event()

        def delay_worker():
            loop.call_soon_threadsafe(starting.set)
            release.wait(10)

        monkeypatch.setattr(async_engine, "ThreadPoolExecutor",
                            partial(ThreadPoolExecutor, initializer=delay_worker))
        read = Mock(side_effect=AssertionError("closed engine started a read"))
        monkeypatch.setattr(BrokerEngine, "fetch_ticker", read)
        async with AsyncBrokerEngine(environment="paper", max_concurrency=2) as engine:
            add(engine, "kiwoom", False)
            first = asyncio.create_task(engine.fetch_ticker("kiwoom", SYMBOL))
            try:
                await asyncio.wait_for(starting.wait(), timeout=3)
                if cancel_waiter:
                    first.cancel()
                monkeypatch.setattr(engine._pool, "submit", Mock(side_effect=RuntimeError(MARKER)))
                with pytest.raises(kt.TransportError, match="async_worker_unavailable") as second:
                    await engine.fetch_ticker("kiwoom", SYMBOL)
                assert second.value.delivery is kt.DeliveryState.UNKNOWN
                assert recovery_hint(diagnose(second.value)) == "verify_delivery_before_retry"
                assert engine.closed
            finally:
                release.set()
            if cancel_waiter:
                with pytest.raises(asyncio.CancelledError):
                    await first
            else:
                with pytest.raises(kt.ClientClosed, match="engine_closed") as earlier:
                    await first
                assert earlier.value.delivery is kt.DeliveryState.NOT_SENT
            assert first.cancelled() is cancel_waiter
        assert not engine._pending
        read.assert_not_called()
        http.client.HTTPSConnection.assert_not_called()

    asyncio.run(scenario())


def test_already_complete_job_does_not_hold_capacity_until_next_loop_tick(monkeypatch):
    async def scenario():
        loop = asyncio.get_running_loop()

        def complete_now(pool, fn, read):
            job = loop.create_future()
            job.set_exception(kt.InvalidParameter("invalid_symbol"))
            return job

        monkeypatch.setattr(loop, "run_in_executor", complete_now)
        async with AsyncBrokerEngine(environment="paper", max_concurrency=1) as engine:
            for _ in range(3):
                with pytest.raises(kt.InvalidParameter):
                    await engine.fetch_ticker("kis", "")
        assert not engine._pending

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
@pytest.mark.parametrize("registration", [1, 2], ids=["retirement", "shield"])
def test_callback_registration_failure_does_not_leave_an_orphan(monkeypatch, failure, registration):
    read = Mock(return_value=None)
    monkeypatch.setattr(BrokerEngine, "fetch_ticker", read)

    async def scenario():
        loop = asyncio.get_running_loop()
        submit = loop.run_in_executor
        jobs = []

        def incomplete(*args):
            job = submit(*args)
            jobs.append(job)
            register = job.add_done_callback
            calls = 0

            def intercept(*args, **kwargs):
                nonlocal calls
                calls += 1
                if calls == registration:
                    raise failure(MARKER)
                return register(*args, **kwargs)

            job.add_done_callback = intercept
            return job

        async with AsyncBrokerEngine(environment="paper") as engine:
            monkeypatch.setattr(loop, "run_in_executor", incomplete)
            expected = kt.TransportError if failure is RuntimeError else KeyboardInterrupt
            with pytest.raises(expected) as caught:
                await engine.fetch_ticker("kiwoom", SYMBOL)
            if failure is RuntimeError:
                assert caught.value.__context__ is None
                assert MARKER not in str(caught.value)
            assert engine.closed
            assert len(jobs) == 1
            del jobs[0].add_done_callback
            await asyncio.wait_for(jobs[0], timeout=3)
        assert not engine._pending
        read.assert_not_called()

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
def test_abort_job_dequeued_before_submit_fails(monkeypatch, failure):
    # ThreadPoolExecutor can queue an item before starting an additional
    # worker. Model an existing worker taking it, then submit raising.
    entered = Event()
    finished = Event()
    read = Mock(return_value=None)
    monkeypatch.setattr(BrokerEngine, "fetch_ticker", read)
    threads = []

    def enqueue_then_fail(fn, *args):
        def already_running():
            entered.set()
            try:
                fn(*args)
            except kt.ClientClosed:
                pass
            finally:
                finished.set()

        thread = Thread(target=already_running, daemon=True)
        threads.append(thread)
        thread.start()
        assert entered.wait(3)
        raise failure(MARKER)

    async def scenario():
        async with AsyncBrokerEngine(environment="paper", max_concurrency=2) as engine:
            monkeypatch.setattr(engine._pool, "submit", enqueue_then_fail)
            expected = kt.TransportError if failure is RuntimeError else KeyboardInterrupt
            with pytest.raises(expected):
                await engine.fetch_ticker("kis", SYMBOL)
            assert finished.wait(3)
            read.assert_not_called()
            assert engine.closed and not engine._pending

    asyncio.run(scenario())
    threads[0].join(3)
    assert not threads[0].is_alive()
