"""Only synthetic leases, transport and data, including live-labelled templates."""

import socket
from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink._offline_session import FailureKind, OfflineSessionError
from ktradelink._request_plan import QuotePlanUnavailable
from ktradelink._simulator import BROKERS, Fault, QuoteSimulator, Step
from ktradelink.models import Ticker


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("simulator must not access credentials or network")

    monkeypatch.setattr(kt, "connect", deny)
    monkeypatch.setattr(socket, "socket", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)


@pytest.mark.parametrize("broker", BROKERS)
def test_cold_warm_expired_reads_return_exact_typed_values(broker):
    pytest.importorskip("_ktradelink_native")
    sim = QuoteSimulator(broker, environment="live", symbol="000660", lifetime_ms=4)
    steps = (Step(), Step(auth_ms=9999), Step(advance_ms=2))
    cold, warm, renewed = [sim.read(step) for step in steps]
    assert [o.auth_attempts for o in (cold, warm, renewed)] == [1, 0, 1]
    assert [o.elapsed_ms for o in (cold, warm, renewed)] == [2, 1, 2]
    expected = Ticker("000660", "KRX", broker, Decimal("71000"),
                      volume=None if broker in ("toss", "db") else 0)
    for result in cold, warm, renewed:
        assert result.quote == expected
        assert "000660" not in repr(result) and "71000" not in repr(result)
        assert result.outcome == "ok" and result.quote_attempts == 1


@pytest.mark.parametrize("broker", BROKERS)
@pytest.mark.parametrize(("fault", "result"), [
    (Fault.UNAUTHORIZED, FailureKind.UNAUTHORIZED),
    (Fault.THROTTLED, FailureKind.RATE_LIMITED),
    (Fault.UNAVAILABLE, FailureKind.SERVER),
    (Fault.MISMATCH, FailureKind.CONTEXT_MISMATCH),
])
def test_failures_are_single_exchange_and_do_not_need_native(broker, fault, result):
    sim = QuoteSimulator(broker, environment="live")
    event = sim.read(Step(fault))
    assert event.stage == "quote" and event.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    assert (event.outcome, event.quote) == (result.value, None)
    assert (event.auth_attempts, event.quote_attempts) == (1, 1)
    # Only the caller's explicit next operation can issue another lease.
    follow_up = sim.read(Step(Fault.THROTTLED))
    assert follow_up.auth_attempts == int(fault is Fault.UNAUTHORIZED)


@pytest.mark.parametrize("broker", BROKERS)
def test_malformed_body_is_rejected_without_exposing_decoder_text(broker):
    pytest.importorskip("_ktradelink_native")
    event = QuoteSimulator(broker, environment="live").read(Step(Fault.MALFORMED))
    assert event.outcome == FailureKind.DECODER.value and event.quote is None
    assert event.quote_attempts == 1
    assert "{" not in repr(event)


@pytest.mark.parametrize("broker", ["db", "ls", "toss", "meritz"])
def test_no_implicit_production_route(broker):
    with pytest.raises(QuotePlanUnavailable):
        QuoteSimulator(broker, environment="paper")


@pytest.mark.parametrize(("fault", "delivery"), [
    (Fault.AUTH_DENIED, kt.DeliveryState.RESPONSE_RECEIVED),
    (Fault.AUTH_DISCONNECT, kt.DeliveryState.UNKNOWN),
])
def test_failed_issuance_never_produces_a_quote_or_reusable_lease(fault, delivery):
    sim = QuoteSimulator("kiwoom", environment="paper")
    rejected = sim.read(Step(fault))
    assert rejected.stage == "token" and rejected.delivery is delivery
    assert rejected.quote_attempts == 0 and rejected.auth_attempts == 1
    assert sim.read(Step(Fault.DISCONNECT)).auth_attempts == 1


def test_budget_exhaustion_precedes_late_data_and_disconnects_are_ambiguous():
    sim = QuoteSimulator("kis", environment="paper", timeout_ms=5)
    token = sim.read(Step(auth_ms=5))
    late = sim.read(Step(Fault.MISMATCH, auth_ms=3, quote_ms=2))
    dropped = sim.read(Step(Fault.DISCONNECT, quote_ms=2))
    for event in token, late, dropped:
        assert event.delivery is kt.DeliveryState.UNKNOWN and event.quote is None
    assert (token.stage, token.quote_attempts) == ("token", 0)
    assert token.elapsed_ms == late.elapsed_ms == 5
    assert token.outcome == late.outcome == FailureKind.TIMEOUT.value
    assert (late.stage, late.auth_attempts, late.quote_attempts) == ("quote", 1, 1)
    assert (dropped.outcome, dropped.auth_attempts, dropped.elapsed_ms) == ("disconnect", 0, 2)


def test_lease_expiring_during_exchange_is_not_accepted_or_shared():
    sim = QuoteSimulator("ls", environment="live", lifetime_ms=3)
    assert sim.read(Step(quote_ms=3)).outcome == FailureKind.LEASE_INVALID_AFTER_EXCHANGE.value
    assert sim.read(Step(Fault.DISCONNECT)).auth_attempts == 1
    with pytest.raises(ValueError, match="cold lease"):
        sim.read(Step(Fault.AUTH_DENIED))
    other = QuoteSimulator("ls", environment="live", lifetime_ms=3)
    assert other.read(Step(Fault.AUTH_DENIED)).auth_attempts == 1


def test_invalid_inputs_never_become_faults_or_trigger_work():
    with pytest.raises(OfflineSessionError):
        QuoteSimulator("ls", environment="live", timeout_ms=False)
    with pytest.raises(ValueError):
        QuoteSimulator("ls", environment="live", lifetime_ms=0)
    for invalid in (dict(advance_ms=-1), dict(auth_ms=True), dict(quote_ms=1.1), dict(fault="ok")):
        with pytest.raises(ValueError):
            Step(**invalid)
