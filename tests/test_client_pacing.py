"""Synthetic clocks and mocked HTTPS. No network or retries."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink._pacing import SharedRequestBudget, WritePacer
from tests.test_public_db_toss import TOSS_TOKEN
from tests.test_public_fetch_ticker import (
    NOW_MS,
    Clock,
    assert_clean,
    body,
    client,
    connection,
    quote_body,
    serve,
    token_body,
)


@pytest.fixture
def ticks(monkeypatch):
    timer = Clock(0)
    monkeypatch.setattr("ktradelink._pacing.monotonic_ns", timer)
    monkeypatch.setattr("ktradelink._https_transport._elapsed_ns", timer)
    monkeypatch.setattr("ktradelink._credential_runtime.monotonic_ns", timer)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", Clock(NOW_MS))
    return timer


@pytest.mark.parametrize("broker,environment,spacing", [
    ("kis", "live", 56), ("kis", "paper", 1_000), ("ls", "live", 100),
    ("db", "live", 200), ("kiwoom", "live", 334), ("kiwoom", "paper", 334),
    ("toss", "live", 67),
])
def test_pacing_is_atomic_across_quote_paths(ticks, broker, environment, spacing):
    pacer = WritePacer()

    def send(route):
        return pacer.allows(broker, environment, "quote", route, reserve=True)

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(send, ["/a", "/b"] * 8)) == 1
    assert pacer.allows(broker, environment, "token", "/token", reserve=True)
    ticks.now = spacing * 1_000_000 - 1
    assert not send("/a")
    ticks.now += 1
    assert send("/b")
    assert WritePacer().allows(broker, environment, "quote", "/a")


@pytest.mark.parametrize("value", [None, 1, "true", [], 0])
def test_rate_limit_requires_bool(value):
    with pytest.raises(kt.InvalidParameter):
        client(rate_limit=value)


@pytest.mark.parametrize("broker", ["kis", "db"])
def test_unknown_token_write_charges_token_budget(ticks, monkeypatch, broker):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    factory = serve(monkeypatch, connection(request=OSError()), connection(request=OSError()))
    c = client(broker, rate_limit=True, db_production_key_acknowledged=broker == "db",
               db_no_prior_token_acknowledged=broker == "db")
    with pytest.raises(kt.TransportError) as first:
        c.fetch_ticker("005930")
    assert first.value.delivery is kt.DeliveryState.UNKNOWN
    for elapsed in (1_000_000_000, 60_000_000_000 - 1):
        ticks.now = elapsed
        with pytest.raises(kt.RateLimitExceeded) as error:
            c.fetch_ticker("005930")
        assert (error.value.delivery, error.value.stage) == (kt.DeliveryState.NOT_SENT, "token")
        assert_clean(error.value)
        assert factory.call_count == 1
    ticks.now = 60_000_000_000
    if broker == "db":
        with pytest.raises(kt.AuthenticationError, match="db_prior_token_uncertain"):
            c.fetch_ticker("005930")
        assert factory.call_count == 1
        return
    with pytest.raises(kt.TransportError) as second:
        c.fetch_ticker("005930")
    assert second.value.delivery is kt.DeliveryState.UNKNOWN
    assert factory.call_count == 2


def test_no_extra_auth_when_paced_and_elapsed_time_bounds_reuse(ticks, monkeypatch):
    pytest.importorskip("_ktradelink_native")

    def token():
        return connection(data=token_body("ls"))

    def quote():
        return connection(data=quote_body("ls"))

    factory = serve(monkeypatch, token(), quote(), quote(), token(), quote())
    c = client(rate_limit=True)
    c.fetch_ticker("005930")
    with pytest.raises(kt.RateLimitExceeded) as error:
        c.fetch_ticker("005930")
    assert error.value.reason == "local_rate_limit"
    assert (error.value.delivery, error.value.stage) == (kt.DeliveryState.NOT_SENT, "quote")
    assert factory.call_count == 2
    ticks.now = 100_000_000
    c.fetch_ticker("005930")
    assert factory.call_count == 3
    # Frozen wall time cannot extend a token beyond its elapsed lifetime margin.
    ticks.now = (86_400_000 - 60_000) * 1_000_000
    c.fetch_ticker("005930")
    assert factory.call_count == 5


def test_recheck_after_tls_detects_a_concurrent_write(ticks, monkeypatch):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    c = client("ls", rate_limit=True)
    quote = connection()
    quote.connect.side_effect = lambda: c._transport._pacer.allows(
        "ls", "live", "quote", "/stock/market-data", reserve=True
    )
    serve(monkeypatch, connection(data=token_body("ls")), quote)
    with pytest.raises(kt.RateLimitExceeded) as error:
        c.fetch_ticker("005930")
    assert error.value.delivery is kt.DeliveryState.NOT_SENT
    quote.request.assert_not_called()
    quote.close.assert_called_once()


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("deadline_ms", [None, 5_000])
@pytest.mark.parametrize("stage", ["token", "quote"])
def test_close_while_reserving_a_write_stops_before_http(
    ticks, monkeypatch, shared, deadline_ms, stage,
):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    token, quote = connection(data=token_body("ls")), connection(data=quote_body("ls"))
    factory = serve(monkeypatch, token, quote)
    budget = SharedRequestBudget() if shared else None
    c = client(rate_limit=True, request_budget=budget, deadline_ms=deadline_ms)
    reserved, resume = Event(), Event()
    original = wire.HttpsTransport._admit_write

    def pause(transport, request, scope):
        admitted = original(transport, request, scope)
        if admitted and request.purpose == stage:
            reserved.set()
            assert resume.wait(5)
        return admitted

    monkeypatch.setattr(wire.HttpsTransport, "_admit_write", pause)
    with ThreadPoolExecutor(max_workers=1) as worker:
        read = worker.submit(c.fetch_ticker, "005930")
        try:
            assert reserved.wait(5)
            c.close()
        finally:
            resume.set()
        # Reraising here would retain the budget through the caller's traceback.
        error = read.exception(timeout=5)
    assert isinstance(error, kt.ClientClosed)
    assert (error.stage, error.delivery) == (stage, kt.DeliveryState.NOT_SENT)
    assert_clean(error)
    assert factory.call_count == (1 if stage == "token" else 2)
    assert token.request.call_count == (0 if stage == "token" else 1)
    quote.request.assert_not_called()
    (token if stage == "token" else quote).close.assert_called_once()
    assert not c._cache._entries
    # Keep the reserved interval, but never leave the token slot locked.
    pacer = c._transport._pacer
    assert not pacer.allows("ls", "live", stage, "/")
    ticks.now += 1_000_000_000
    assert pacer.allows("ls", "live", stage, "/")


@pytest.mark.parametrize("event", ["revoke", "replace", "wall_expiry", "elapsed_expiry"])
def test_lease_must_still_match_after_quote_reservation(ticks, monkeypatch, event):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    wall = Clock(NOW_MS)
    monkeypatch.setattr(wire, "_wall_clock_ms", wall)
    quote = connection(data=quote_body("ls"))
    factory = serve(monkeypatch, connection(data=token_body("ls")), quote)
    c = client(rate_limit=True)
    original = wire.HttpsTransport._admit_write
    successor = None

    def change_lease(transport, request, scope):
        nonlocal successor
        admitted = original(transport, request, scope)
        if admitted and request.purpose == "quote":
            old = request.bearer_lease
            if event == "revoke":
                c._drop_token(old)
            elif event == "replace":
                successor = c._cache.put(
                    c._provider, old.snapshot, access_token=old.access_token,
                    expires_at_ms=old.expires_at_ms, now_ms=wall.now,
                    issue_sequence=old.issue_sequence + 1,
                )
            elif event == "wall_expiry":
                wall.now = old.expires_at_ms
            else:
                ticks.now += (old.expires_at_ms - wall.now) * 1_000_000
        return admitted

    monkeypatch.setattr(wire.HttpsTransport, "_admit_write", change_lease)
    with c:
        with pytest.raises(kt.TransportError, match="token_invalid_before_send") as caught:
            c.fetch_ticker("005930")
        if event == "replace":
            assert c._cache.get(c._provider, c._identity, now_ms=wall.now) is successor
    assert (caught.value.stage, caught.value.delivery) == ("quote", kt.DeliveryState.NOT_SENT)
    assert_clean(caught.value)
    assert factory.call_count == 2
    quote.request.assert_not_called()
    quote.close.assert_called_once()


def test_close_during_tls_does_not_spend_a_pacing_interval(ticks, monkeypatch):
    c = client(rate_limit=True)
    token = connection()
    token.connect.side_effect = c.close
    serve(monkeypatch, token)
    with pytest.raises(kt.ClientClosed) as caught:
        c._issue_token()
    assert caught.value.delivery is kt.DeliveryState.NOT_SENT
    assert c._transport._pacer.allows("ls", "live", "token", "/")
    token.request.assert_not_called()
    token.close.assert_called_once()


def test_token_clocks_are_sampled_after_reservation(ticks, monkeypatch):
    wall = Clock(NOW_MS)
    monkeypatch.setattr(wire, "_wall_clock_ms", wall)
    original = wire.HttpsTransport._admit_write

    def delayed(transport, request, scope):
        wall.now += 1_250
        ticks.now += 1_250_000_000
        return original(transport, request, scope)

    monkeypatch.setattr(wire.HttpsTransport, "_admit_write", delayed)
    serve(monkeypatch, connection(data=token_body("ls")))
    with client(rate_limit=True) as c:
        request = wire.build_token_request(c._identity, c._provider)
        attestation = wire._token_send_attestation(c._transport.send(request))
        assert attestation.send_start_ms == NOW_MS + 1_250
        assert attestation.send_start_ns == 1_250_000_000


def test_failed_final_clock_check_preserves_previous_toss_lease(ticks, monkeypatch):
    budget = SharedRequestBudget()
    wall = Clock(NOW_MS)
    monkeypatch.setattr(wire, "_wall_clock_ms", wall)
    blocked = connection()
    serve(monkeypatch, connection(data=body(TOSS_TOKEN)), blocked)
    original = wire.HttpsTransport._admit_write
    observations = []

    def fail_clock(transport, request, scope):
        admitted = original(transport, request, scope)
        wall.now = None
        return admitted

    def during_cleanup():
        ticks.now += 1_000_000_000
        observations.append(budget.allows("toss", "live", "token", "/"))

    with (client("toss", rate_limit=True, request_budget=budget) as first,
          client("toss", rate_limit=True, request_budget=budget) as second):
        first._issue_token()
        assert first._token_ready()
        ticks.now += 1_000_000_000
        blocked.close.side_effect = during_cleanup
        monkeypatch.setattr(wire.HttpsTransport, "_admit_write", fail_clock)
        with pytest.raises(kt.TransportError) as caught:
            second._issue_token()
        assert (caught.value.stage, caught.value.delivery) == ("token", kt.DeliveryState.NOT_SENT)
        del caught  # Release the traceback's references to shared locks.
        blocked.request.assert_not_called()
        blocked.close.assert_called_once()
        blocked.close.side_effect = None
        wall.now = NOW_MS
        assert observations == [False] and budget.allows("toss", "live", "token", "/")
        assert first._token_ready() and not second._token_ready()


def test_delayed_rejection_is_atomic_and_independent_of_wall_clock(ticks, monkeypatch):
    from ktradelink._credential_runtime import CredentialError

    c = client()
    provider, identity = c._provider, c._identity

    def issue(sequence):
        return c._cache.put(provider, provider.load(identity), access_token="SYNTHETIC",
                            now_ms=1, expires_at_ms=1000, issue_sequence=sequence)

    old = issue(1)
    fresh = issue(2)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: None)
    c._drop_token(old)
    assert c._cache.get(provider, identity, now_ms=2) is fresh
    c._drop_token(fresh)
    with pytest.raises(CredentialError):
        c._cache.get(provider, identity, now_ms=2)
    assert not c._cache._deadlines
    with pytest.raises(CredentialError):
        issue(1)


@pytest.mark.parametrize("delay_ms", [0, 15_000])
def test_wall_rollback_during_token_issue_cannot_extend_elapsed_reuse(ticks, monkeypatch, delay_ms):
    wall = Clock(NOW_MS)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", wall)
    issued = connection(data=token_body("ls"))

    def rollback(*args, **kwargs):
        wall.now -= 3_600_000
        ticks.now += delay_ms * 1_000_000

    issued.request.side_effect = rollback
    serve(monkeypatch, issued)
    c = client("ls")
    c._issue_token()
    ticks.now = (86_400_000 - 60_000) * 1_000_000 - 1
    assert c._reusable_token()
    ticks.now += 1
    assert not c._reusable_token()


def test_elapsed_expiry_while_waiting_for_token_never_sends_quote(ticks, monkeypatch):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    issued = connection(data=token_body("ls"))
    issued.request.side_effect = lambda *a, **kw: setattr(ticks, "now", 86_400_000_000_000)
    factory = serve(monkeypatch, issued)
    c = client("ls")
    with pytest.raises(kt.ResponseSchemaError) as caught:
        c.fetch_ticker("005930")
    assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    assert caught.value.stage == "token"
    assert factory.call_count == 1 and not c._reusable_token()
    assert_clean(caught.value)


def test_close_cannot_leave_a_lease_installed_by_an_in_flight_response(ticks, monkeypatch):
    from ktradelink._credential_runtime import InMemoryTokenCache

    c = client()
    issued = connection(data=token_body("ls"))
    serve(monkeypatch, issued)
    sent, removed, saved = Event(), Event(), Event()

    def await_close(*args, **kwargs):
        sent.set()
        assert removed.wait(5)

    issued.request.side_effect = await_close
    original = InMemoryTokenCache.revoke

    def interleave(cache, provider, identity):
        original(cache, provider, identity)
        removed.set()
        assert saved.wait(5)

    monkeypatch.setattr(InMemoryTokenCache, "revoke", interleave)
    with ThreadPoolExecutor(max_workers=2) as worker:
        issuing = worker.submit(c._issue_token)
        assert sent.wait(5)
        closing = worker.submit(c.close)
        try:
            with pytest.raises(kt.ClientClosed) as exc:
                issuing.result(timeout=5)
            assert exc.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
        finally:
            saved.set()
        closing.result(timeout=5)
    assert c.closed and not c._cache._entries and not c._cache._deadlines


@pytest.mark.parametrize(("environment", "maximum"), [("live", 18), ("paper", 1)])
def test_kis_cross_route_writes_in_one_second(ticks, environment, maximum):
    pacer = WritePacer()
    accepted = []
    for ms in range(1000):
        ticks.now = ms * 1_000_000
        path = "/price" if ms % 3 else "/book"
        if pacer.allows("kis", environment, "quote", path, reserve=True):
            accepted.append(ms)
    assert len(accepted) == maximum
    assert accepted[0] == 0
