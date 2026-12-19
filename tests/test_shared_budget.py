"""No credential data, sessions or payloads are sent between processes."""

import multiprocessing
import traceback
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink import _pacing
from ktradelink.engine import BrokerEngine, SharedRequestBudget
from tests.test_broker_engine import BROKERS, SYMBOL, add
from tests.test_public_fetch_ticker import NOW_MS, Clock, connection, serve


def _reserve(budget, broker="kis", environment="paper", purpose="token", path="/token"):
    return budget.allows(broker, environment, purpose, path, reserve=True)


def _reserve_in_child(budget):
    # Fixed timestamps keep the result independent of worker startup time.
    _pacing.monotonic_ns = Clock(42)
    if not _reserve(budget):
        raise RuntimeError("could not reserve a fresh slot")


def test_parent_observes_child_deadline(monkeypatch):
    budget = SharedRequestBudget()
    child = multiprocessing.get_context("spawn").Process(target=_reserve_in_child, args=(budget,))
    child.start()
    child.join(30)
    if child.is_alive():
        child.terminate()
        child.join()
        pytest.fail("timed out waiting for budget test")
    assert child.exitcode == 0
    clock = Clock(42)
    monkeypatch.setattr(_pacing, "monotonic_ns", clock)
    assert not _reserve(budget)
    assert _reserve(budget, environment="live")
    assert _reserve(budget, broker="kiwoom")
    assert _reserve(budget, purpose="quote")
    clock.now += 60_000_000_000
    assert _reserve(budget)


def test_contended_slot_is_fail_closed_and_independent(monkeypatch):
    budget = SharedRequestBudget()
    monkeypatch.setattr(_pacing, "monotonic_ns", Clock(42))
    lock, _ = budget._slots["kis", "paper", "token"]
    with lock:
        assert not _reserve(budget)
        assert _reserve(budget, purpose="quote")
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(lambda _: _reserve(budget), range(64))) == 1


@pytest.mark.parametrize("reserve", [False, True])
@pytest.mark.parametrize("boundary", ["entry", "clock"])
def test_interrupt_before_deadline_check_leaves_slot_free(monkeypatch, reserve, boundary):
    class InterruptedStack(_pacing.ExitStack):
        def __enter__(self):
            super().__enter__()
            # The caller has not installed __exit__ yet.
            raise KeyboardInterrupt

    def interrupted_clock():
        # The caller already owns the slot.
        raise KeyboardInterrupt

    budget = SharedRequestBudget()
    monkeypatch.setattr(_pacing, "monotonic_ns", Clock(42))
    with monkeypatch.context() as interrupt:
        if boundary == "entry":
            interrupt.setattr(_pacing, "ExitStack", InterruptedStack)
        else:
            interrupt.setattr(_pacing, "monotonic_ns", interrupted_clock)
        with pytest.raises(KeyboardInterrupt) as caught:
            budget.allows("kis", "paper", "token", "/token", reserve=reserve)
    assert _reserve(budget)
    assert caught.value.__traceback__ is not None
    # Break pytest's exception -> frame -> ExceptionInfo cycle before the
    # next test registers another set of multiprocessing semaphores.
    del caught


@pytest.mark.parametrize("broker,path", [
    ("db", "/api/v1/quote/kr-stock/inquiry/orderbook"), ("toss", "/api/v1/stocks/all"),
])
def test_separate_request_groups(monkeypatch, broker, path):
    monkeypatch.setattr(_pacing, "monotonic_ns", Clock(42))
    budget = SharedRequestBudget()
    assert _reserve(budget, broker, "live", "quote", "/price")
    assert _reserve(budget, broker, "live", "quote", path)
    assert not _reserve(budget, broker, "live", "quote", path)


def test_ambiguous_token_write_blocks_a_second_engine(monkeypatch):
    budget = SharedRequestBudget()
    monkeypatch.setattr(_pacing, "monotonic_ns", Clock(42))
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", Clock(NOW_MS))
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    factory = serve(monkeypatch, connection(request=OSError))
    with BrokerEngine(environment="paper", request_budget=budget) as first:
        add(first, "kiwoom")
        with pytest.raises(kt.TransportError) as caught:
            first.fetch_ticker("kiwoom", "005930")
        assert caught.value.delivery is kt.DeliveryState.UNKNOWN
        del caught
    with BrokerEngine(environment="paper", request_budget=budget) as second:
        add(second, "kiwoom")
        with pytest.raises(kt.RateLimitExceeded) as limited:
            second.fetch_ticker("kiwoom", "005930")
        assert limited.value.stage == "token"
        assert limited.value.delivery is kt.DeliveryState.NOT_SENT
        del limited
    assert factory.call_count == 1


def test_shared_budget_cannot_disable_pacing():
    with pytest.raises(kt.InvalidParameter):
        BrokerEngine(environment="paper", request_budget=True)
    with pytest.raises(kt.InvalidParameter):
        kt.connect("kiwoom", environment="paper", credentials=kt.Credentials("TEST", "TEST"),
                   rate_limit=False, request_budget=SharedRequestBudget())


@pytest.mark.parametrize("broker", BROKERS)
def test_unfinished_token_blocks_another_engine_past_the_interval(monkeypatch, broker):
    clock = Clock(42)
    monkeypatch.setattr(_pacing, "monotonic_ns", clock)
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    budget = SharedRequestBudget()
    entered, finish = Event(), Event()

    def stalled_body(limit):
        entered.set()
        finish.wait(10)
        raise OSError("synthetic read failure")

    pending = connection()
    pending.getresponse.return_value.read.side_effect = stalled_body
    factory = serve(monkeypatch, pending, connection(status=429))
    with (BrokerEngine(environment="live", request_budget=budget) as first,
          BrokerEngine(environment="live", request_budget=budget) as second,
          ThreadPoolExecutor(max_workers=1) as pool):
        add(first, broker)
        add(second, broker)
        job = pool.submit(first.fetch_ticker, broker, SYMBOL)
        try:
            assert entered.wait(5)
            clock.now += 61_000_000_000
            with pytest.raises(kt.RateLimitExceeded, match="local_rate_limit") as blocked:
                second.fetch_ticker(broker, SYMBOL)
            assert blocked.value.delivery is kt.DeliveryState.NOT_SENT
            assert blocked.value.stage == "token"
            del blocked
            assert factory.call_count == 1
            assert budget.allows(broker, "live", "quote", "/price")
            assert budget.allows(broker, "paper", "token", "/token")
        finally:
            finish.set()
        error = job.exception(timeout=5)
        assert isinstance(error, kt.TransportError)
        assert error.reason == "response_body_read_failed"
        # A new explicit call can reserve once both the send and interval end.
        assert budget.allows(broker, "live", "token", "/token")
        assert factory.call_count == 1


def _start_toss_in_child(budget, start, entered, finish):
    """The child receives only a pacing budget and synchronization events."""
    def stall(limit):
        entered.set()
        if not finish.wait(20):
            raise AssertionError("parent did not release the response")
        raise OSError("synthetic read failure")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(_pacing, "monotonic_ns", Clock(42))
        patch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
        token = connection()
        token.getresponse.return_value.read.side_effect = stall
        factory = serve(patch, token)
        with BrokerEngine(environment="live", request_budget=budget, deadline_ms=30_000) as engine:
            add(engine, "toss")
            assert start.wait(20)
            with pytest.raises(kt.TransportError, match="response_body_read_failed") as caught:
                engine.fetch_ticker("toss", SYMBOL)
            assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
            assert finish.is_set() and factory.call_count == token.request.call_count == 1


def test_parent_rechecks_after_tls_while_child_is_still_receiving(monkeypatch):
    context = multiprocessing.get_context("spawn")
    start, entered, finish = context.Event(), context.Event(), context.Event()
    budget = SharedRequestBudget()
    clock = Clock(42)
    monkeypatch.setattr(_pacing, "monotonic_ns", clock)
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)

    def handshake():
        # The parent already passed its preflight. Let the child write first,
        # then advance the parent clock well beyond the original interval.
        start.set()
        assert entered.wait(15)
        clock.now += 61_000_000_000

    parent = connection(status=429)
    parent.connect.side_effect = handshake
    factory = serve(monkeypatch, parent)
    child = context.Process(target=_start_toss_in_child, args=(budget, start, entered, finish))
    child.start()
    try:
        with BrokerEngine(environment="live", request_budget=budget, deadline_ms=30_000) as engine:
            add(engine, "toss")
            with pytest.raises(kt.RateLimitExceeded, match="local_rate_limit") as caught:
                engine.fetch_ticker("toss", SYMBOL)
            assert entered.is_set() and caught.value.stage == "token"
            assert caught.value.delivery is kt.DeliveryState.NOT_SENT
            del caught
            assert not budget.allows("toss", "live", "token", "/token")
            assert factory.call_count == 1
            parent.request.assert_not_called()
            parent.close.assert_called_once()
    finally:
        start.set()
        finish.set()
        child.join(20)
        if child.is_alive():
            child.kill()
            child.join(5)
            pytest.fail("token worker did not finish")
    assert child.exitcode == 0
    assert budget.allows("toss", "live", "token", "/token")


def test_refused_reservation_does_not_hold_the_slot_through_cleanup(monkeypatch):
    budget = SharedRequestBudget()
    clock = Clock(42)
    monkeypatch.setattr(_pacing, "monotonic_ns", clock)
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    observations = []

    def close_after_interval():
        clock.now += 61_000_000_000
        observations.append(budget.allows("kis", "paper", "token", "/token"))

    token = connection()
    token.connect.side_effect = lambda: _reserve(budget)
    token.close.side_effect = close_after_interval
    serve(monkeypatch, token)
    with BrokerEngine(environment="paper", request_budget=budget) as engine:
        add(engine, "kis")
        with pytest.raises(kt.RateLimitExceeded, match="local_rate_limit") as caught:
            engine.fetch_ticker("kis", SYMBOL)
        assert caught.value.delivery is kt.DeliveryState.NOT_SENT
        del caught
    token.request.assert_not_called()
    assert observations == [True]
    # Both callbacks close over the budget. Release them before the mock's
    # parent/child cycle is collected during a later semaphore registration.
    token.connect.side_effect = token.close.side_effect = None


@pytest.mark.parametrize("boundary", ["request", "getresponse", "read", "close"])
def test_interrupt_releases_token_even_with_retained_traceback(monkeypatch, boundary):
    class InterruptedStack(wire.ExitStack):
        def _push_cm_exit(self, *args):
            # Simulate interruption between dynamic context entry and exit
            # registration if admission ever uses that two-step path again.
            raise KeyboardInterrupt

    budget = SharedRequestBudget()
    clock = Clock(42)
    monkeypatch.setattr(_pacing, "monotonic_ns", clock)
    monkeypatch.setattr(wire, "ExitStack", InterruptedStack)
    token = connection()
    target = token.getresponse.return_value if boundary == "read" else token
    getattr(target, boundary).side_effect = KeyboardInterrupt
    serve(monkeypatch, token)
    with BrokerEngine(environment="live", request_budget=budget) as engine:
        add(engine, "toss")
        client = engine._client("toss", "fetch_ticker")
        request = wire.build_token_request(client._identity, client._provider)
        with pytest.raises(KeyboardInterrupt) as interrupted:
            client._transport.send(request)
        clock.now += 61_000_000_000
        assert budget.allows("toss", "live", "token", "/token")
        assert not wire._TOKENS_IN_FLIGHT
        assert interrupted.value.__traceback__ is not None
        token.close.assert_called_once()
        # ExitStack can retain its own frame when close() is interrupted.
        traceback.clear_frames(interrupted.value.__traceback__)
        del interrupted
