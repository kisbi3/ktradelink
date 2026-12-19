"""No credential data, sessions or payloads are sent between processes."""

import multiprocessing
from concurrent.futures import ThreadPoolExecutor

import pytest

import ktradelink as kt
from ktradelink import _pacing
from ktradelink.engine import BrokerEngine, SharedRequestBudget
from tests.test_broker_engine import add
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
    factory = serve(monkeypatch, connection(request=OSError()))
    with BrokerEngine(environment="paper", request_budget=budget) as first:
        add(first, "kiwoom")
        with pytest.raises(kt.TransportError) as caught:
            first.fetch_ticker("kiwoom", "005930")
        assert caught.value.delivery is kt.DeliveryState.UNKNOWN
    with BrokerEngine(environment="paper", request_budget=budget) as second:
        add(second, "kiwoom")
        with pytest.raises(kt.RateLimitExceeded) as limited:
            second.fetch_ticker("kiwoom", "005930")
        assert limited.value.stage == "token"
        assert limited.value.delivery is kt.DeliveryState.NOT_SENT
    assert factory.call_count == 1


def test_shared_budget_cannot_disable_pacing():
    with pytest.raises(kt.InvalidParameter):
        BrokerEngine(environment="paper", request_budget=True)
    with pytest.raises(kt.InvalidParameter):
        kt.connect("kiwoom", environment="paper", credentials=kt.Credentials("TEST", "TEST"),
                   rate_limit=False, request_budget=SharedRequestBudget())
