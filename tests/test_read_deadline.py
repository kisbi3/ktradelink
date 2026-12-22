"""Bounded public reads with fake TLS and synthetic time or blocked I/O."""

import copy
import gc
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink import _pacing
from ktradelink.engine import SharedRequestBudget
from tests import test_meritz_client as meritz
from tests.test_broker_engine import _misdirect
from tests.test_public_fetch_ticker import (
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
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    clock = Clock(1_000_000)
    monkeypatch.setattr(wire, "_elapsed_ns", clock)
    return clock


@pytest.mark.parametrize("value", [True, False, 0, -1, 60_001, 1.0, "50"])
def test_invalid_budget(value):
    with pytest.raises(kt.InvalidParameter, match="invalid_deadline_ms"):
        client(deadline_ms=value)


def timed_out(c, stage, delivery):
    with pytest.raises(kt.TransportError) as result:
        c.fetch_ticker("005930")
    error = result.value
    assert (error.reason, error.stage, error.delivery) == ("deadline_exceeded", stage, delivery)
    assert_clean(error)


@pytest.mark.parametrize("status", [200, 403, 500])
def test_paper_deadline_keeps_headers_and_discards_late_code(monkeypatch, ticks, status):
    entered, release = threading.Event(), threading.Event()
    attempt = wire._Attempt(ticks.now + 5_000_000_000)
    done = attempt._done.wait
    monkeypatch.setattr(wire, "_Attempt", lambda _: attempt)

    def stop_waiting(timeout):
        assert entered.wait(5)
        return False

    def stall(*args):
        entered.set()
        release.wait(10)
        return body({"error_code": "EGW00133"})

    monkeypatch.setattr(attempt._done, "wait", stop_waiting)
    token = connection(status=status)
    token.getresponse.return_value.read.side_effect = stall
    factory = serve(monkeypatch, token)
    report = wire.PaperStatus("quote", 200, "OLD12345")
    with client("kis", "paper", deadline_ms=5000) as c:
        c._transport._paper_status = report
        try:
            timed_out(c, "token", kt.DeliveryState.RESPONSE_RECEIVED)
            assert report.suffix("token", "response_received") == f" http={status}"
        finally:
            release.set()
            assert done(5)
        assert report.suffix("token", "response_received") == f" http={status}"
        assert report.native is None
        assert factory.call_count == 1


def test_shared_budget_at_tls_boundary(monkeypatch, ticks):
    token = connection(data=token_body("ls"))
    quote = connection(data=quote_body("ls"))
    start = ticks.now
    token.close.side_effect = lambda: setattr(ticks, "now", start + 800_000_000)
    quote.connect.side_effect = lambda: setattr(ticks, "now", start + 1_000_000_000)
    factory = serve(monkeypatch, token, quote)
    timed_out(client(deadline_ms=1000, timeout_ms=700), "quote", kt.DeliveryState.NOT_SENT)
    assert [call.kwargs["timeout"] for call in factory.call_args_list] == [0.7, 0.2]
    token.request.assert_called_once()
    quote.request.assert_not_called()
    quote.close.assert_called_once()


@pytest.mark.parametrize(("boundary", "delivery"), [
    ("connect", kt.DeliveryState.NOT_SENT),
    ("request", kt.DeliveryState.UNKNOWN),
    ("response", kt.DeliveryState.RESPONSE_RECEIVED),
])
def test_blocked_io_cannot_delay_return_or_publish_late_token(monkeypatch, ticks, boundary, delivery):
    # Freeze the synthetic clock. Event.wait times out in real time. Even
    # a resumed handshake that still sees time left must not write.
    entered, release, closed = threading.Event(), threading.Event(), threading.Event()
    token = connection(data=token_body("ls"))

    def block(*args, **kwargs):
        entered.set()
        release.wait(5)
        return token_body("ls")

    if boundary == "response":
        token.getresponse.return_value.read.side_effect = block
    else:
        getattr(token, boundary).side_effect = block
    token.close.side_effect = closed.set
    factory = serve(monkeypatch, token)
    c = client(deadline_ms=500)
    try:
        timed_out(c, "token", delivery)
        assert entered.is_set() and not closed.is_set()
        if boundary != "connect":
            token.sock.shutdown.assert_called_once()
    finally:
        release.set()
        assert closed.wait(5)
    assert factory.call_count == 1
    assert token.request.call_count == (0 if boundary == "connect" else 1)
    assert not c._reusable_token()


@pytest.mark.parametrize("boundary", ["connect", "request", "response", "close"])
def test_shared_token_admission_belongs_to_worker_even_after_timeout(monkeypatch, ticks, boundary):
    clock = Clock(42)
    monkeypatch.setattr(_pacing, "monotonic_ns", clock)
    budget = SharedRequestBudget()
    entered, finish = threading.Event(), threading.Event()
    attempt = wire._Attempt(ticks.now + 5_000_000_000)
    worker_done = attempt._done.wait
    monkeypatch.setattr(wire, "_Attempt", lambda _: attempt)

    def stop_waiting(timeout):
        assert entered.wait(5)
        return False

    def stall(*args, **kwargs):
        entered.set()
        finish.wait(10)
        return token_body("ls")

    monkeypatch.setattr(attempt._done, "wait", stop_waiting)
    token = connection(data=token_body("ls"))
    if boundary == "response":
        token.getresponse.return_value.read.side_effect = stall
    else:
        getattr(token, boundary).side_effect = stall
    factory = serve(monkeypatch, token)
    c = client(deadline_ms=5000, rate_limit=True, request_budget=budget)
    try:
        delivery = {"connect": kt.DeliveryState.NOT_SENT, "request": kt.DeliveryState.UNKNOWN}
        timed_out(c, "token", delivery.get(boundary, kt.DeliveryState.RESPONSE_RECEIVED))
        clock.now += 61_000_000_000
        # A handshake that has not reached final admission cannot occupy the slot.
        assert budget.allows("ls", "live", "token", "/token") is (boundary == "connect")
    finally:
        finish.set()
        assert worker_done(5)
    assert budget.allows("ls", "live", "token", "/token")
    assert token.request.call_count == int(boundary != "connect")
    assert factory.call_count == 1 and not c._reusable_token()


def test_expired_token_response_is_not_saved(monkeypatch, ticks):
    token = connection(data=token_body("ls"))
    token.close.side_effect = lambda: setattr(ticks, "now", ticks.now + 1_000_000_000)
    factory = serve(monkeypatch, token)
    c = client(deadline_ms=1000)
    timed_out(c, "token", kt.DeliveryState.RESPONSE_RECEIVED)
    assert not c._reusable_token()
    assert factory.call_count == 1


def test_rejection_and_context_are_preserved(monkeypatch, ticks):
    factory = serve(monkeypatch, connection(data=token_body("ls")),
                    connection(request=OSError("SYNTHETIC_UPSTREAM_TEXT")))
    with pytest.raises(kt.TransportError) as result:
        client(deadline_ms=1000).fetch_ticker("005930")
    assert result.value.reason == "request_write_failed_or_unknown"
    assert result.value.delivery is kt.DeliveryState.UNKNOWN
    assert_clean(result.value)
    assert factory.call_count == 2


def test_no_worker_slot_no_send(monkeypatch, ticks):
    monkeypatch.setattr(wire, "_TIMED_SLOTS", threading.BoundedSemaphore(0))
    factory = serve(monkeypatch)
    with pytest.raises(kt.TransportError, match="deadline_worker_unavailable") as result:
        client(deadline_ms=1000).fetch_ticker("005930")
    assert result.value.delivery is kt.DeliveryState.NOT_SENT
    factory.assert_not_called()


def test_expired_preflight_does_not_issue(monkeypatch, ticks):
    def slow(_):
        ticks.now += 2_000_000_000
        return True

    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", slow)
    factory = serve(monkeypatch)
    timed_out(client(deadline_ms=1000), "quote", kt.DeliveryState.NOT_SENT)
    factory.assert_not_called()


def test_late_decoded_quote_is_discarded_and_next_call_has_fresh_budget(monkeypatch, ticks):
    pytest.importorskip("_ktradelink_native")
    factory = serve(monkeypatch, connection(data=token_body("ls")),
                    connection(data=quote_body("ls")), connection(data=quote_body("ls")))
    c = client(deadline_ms=1000)
    decode = kt.BrokerClient._decode

    def slow(*args):
        result = decode(*args)
        ticks.now += 1_000_000_000
        return result

    with monkeypatch.context() as patch:
        patch.setattr(kt.BrokerClient, "_decode", slow)
        timed_out(c, "quote", kt.DeliveryState.RESPONSE_RECEIVED)
    assert c.fetch_ticker("005930").symbol == "005930"
    assert factory.call_count == 3


@pytest.mark.parametrize("when", ["before_start", "after_start", "wait", "write"])
def test_interrupt_closes_admission_and_releases_slot_once(monkeypatch, ticks, when):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(wire, "_TIMED_SLOTS", slots)
    entered, release = threading.Event(), threading.Event()
    attempt = wire._Attempt(ticks.now + 5_000_000_000)
    token = connection(data=token_body("ls"))

    def block(*args, **kwargs):
        entered.set()
        release.wait(5)

    getattr(token, "request" if when == "write" else "connect").side_effect = block
    factory = serve(monkeypatch, token)
    c = client(deadline_ms=5000)
    monkeypatch.setattr(wire, "_Attempt", lambda _: attempt)
    original = threading.Thread.start

    def interrupt(*args):
        assert entered.wait(5)
        raise KeyboardInterrupt

    def start(thread):
        if when == "before_start":
            raise KeyboardInterrupt
        original(thread)
        if when == "after_start":
            interrupt()

    monkeypatch.setattr(threading.Thread, "start", start)
    if when in ("wait", "write"):
        monkeypatch.setattr(attempt._done, "wait", interrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            c.fetch_ticker("005930")
        if when == "write":
            token.sock.shutdown.assert_called_once()
    finally:
        release.set()
        assert slots.acquire(timeout=5)
        slots.release()
    assert token.request.call_count == int(when == "write")
    assert factory.call_count == int(when != "before_start")
    assert not c._reusable_token()


@pytest.mark.parametrize("paced", [True, False])
def test_late_db_issue_cannot_extend_a_token_on_the_next_call(monkeypatch, ticks, paced):
    from tests.test_public_db_toss import DB_TOKEN
    from tests.test_public_fetch_ticker import body

    monkeypatch.setattr("ktradelink._pacing.monotonic_ns", ticks)
    late = connection(data=body(DB_TOKEN))
    late.close.side_effect = lambda: setattr(ticks, "now", ticks.now + 1_000_000_000)
    factory = serve(monkeypatch, late, connection(data=body(DB_TOKEN)))
    c = client("db", deadline_ms=1000, rate_limit=paced, db_production_key_acknowledged=True,
               db_no_prior_token_acknowledged=True)
    timed_out(c, "token", kt.DeliveryState.RESPONSE_RECEIVED)
    ticks.now += 300_000_000_000
    with pytest.raises(kt.AuthenticationError) as result:
        c.fetch_ticker("005930")
    assert result.value.reason == "db_prior_token_uncertain"
    assert result.value.delivery is kt.DeliveryState.NOT_SENT
    assert result.value.stage == "token"
    assert_clean(result.value)
    assert factory.call_count == 1 and not c._reusable_token()


def test_pre_write_db_failure_does_not_consume_prior_token_confirmation(monkeypatch, ticks):
    factory = serve(monkeypatch, connection(connect=OSError()), connection(connect=OSError()))
    c = client("db", deadline_ms=1000, db_production_key_acknowledged=True,
               db_no_prior_token_acknowledged=True)
    for _ in range(2):
        with pytest.raises(kt.TransportError) as result:
            c.fetch_ticker("005930")
        assert result.value.delivery is kt.DeliveryState.NOT_SENT
    assert factory.call_count == 2


@pytest.mark.parametrize("status", [401, 403, 429])
def test_deadline_preserves_known_401_lease_invalidation(monkeypatch, ticks, status):
    rejected = connection(status=status)
    rejected.close.side_effect = lambda: setattr(ticks, "now", ticks.now + 1_000_000_000)
    factory = serve(monkeypatch, connection(data=token_body("ls")), rejected)
    c = client(deadline_ms=1000)
    timed_out(c, "quote", kt.DeliveryState.RESPONSE_RECEIVED)
    assert bool(c._reusable_token()) is (status != 401)
    assert factory.call_count == 2


@pytest.mark.parametrize("status", [401, 403, 429])
def test_start_failure_after_response_preserves_lease_rejection(monkeypatch, ticks, status):
    factory = serve(monkeypatch, connection(data=token_body("ls")), connection(status=status))
    c = client(deadline_ms=5000)
    c._issue_token()
    original = threading.Thread.start

    def start_then_fail(thread):
        original(thread)
        thread.join(5)
        raise RuntimeError("synthetic partial start")

    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(wire, "_TIMED_SLOTS", slots)
    monkeypatch.setattr(threading.Thread, "start", start_then_fail)
    with pytest.raises(kt.TransportError, match="deadline_worker_unavailable") as result:
        c.fetch_ticker("005930")
    assert result.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    assert result.value.stage == "quote"
    assert_clean(result.value)
    assert c._reusable_token() is (status != 401)
    assert factory.call_count == 2
    assert slots.acquire(blocking=False)
    slots.release()


@pytest.mark.parametrize("status", [401, 429])
@pytest.mark.parametrize("duplicate", [None, replace, copy.copy])
def test_interrupt_after_known_status_drops_only_a_rejected_lease(
    monkeypatch, ticks, status, duplicate,
):
    closed, resume = threading.Event(), threading.Event()
    token_attempt = wire._Attempt(ticks.now + 5_000_000_000)
    quote_attempt = wire._Attempt(ticks.now + 5_000_000_000)
    attempts = iter([token_attempt, quote_attempt])
    monkeypatch.setattr(wire, "_Attempt", lambda _: next(attempts))

    def close():
        closed.set()
        resume.wait(5)

    def interrupt(*args):
        assert closed.wait(5)
        raise KeyboardInterrupt

    monkeypatch.setattr(quote_attempt._done, "wait", interrupt)
    if duplicate is not None:
        _misdirect(monkeypatch, "quote", duplicate)
    rejected = connection(status=status)
    rejected.close.side_effect = close
    factory = serve(monkeypatch, connection(data=token_body("ls")), rejected)
    c = client(deadline_ms=5000)
    try:
        with pytest.raises(KeyboardInterrupt):
            c.fetch_ticker("005930")
        assert c._reusable_token() is (status != 401 or duplicate is not None)
        assert factory.call_count == 2
    finally:
        resume.set()
        assert threading.Event.wait(quote_attempt._done, 5)


@pytest.mark.parametrize("status,code,rejected", [
    (401, None, True), (403, None, False), (429, None, False),
    (500, "EGW00121", True), (500, "EGW00123", True), (500, "EGW00200", False),
])
def test_direct_interrupt_during_close_preserves_known_rejection(
    monkeypatch, ticks, status, code, rejected,
):
    token = token_body("ls") if code is None else body(meritz.TOKEN)
    quote = connection(status, body({"rsp_cd": code}), close=KeyboardInterrupt)
    factory = serve(monkeypatch, connection(data=token), quote)
    with (client() if code is None else meritz.client()) as c:
        with pytest.raises(KeyboardInterrupt):
            c.fetch_ticker("005930")
        assert c._reusable_token() is not rejected
    quote.close.assert_called_once()
    assert factory.call_count == 2


@pytest.mark.parametrize("deadline_ms,stage,status,interrupt", [
    (timeout, stage, status, False)
    for timeout in (None, 5000)
    for stage, status in (("token", 401), ("token", 200), ("quote", 401),
                          ("quote", 429), ("quote", 200))
] + [(None, "token", 200, True), (None, "quote", 401, True)])
def test_handled_failure_releases_requests_without_cyclic_gc(
    monkeypatch, ticks, deadline_ms, stage, status, interrupt,
):
    # HTTP 200 with an empty object exercises the body-error path.
    exchanges = [connection(status=status)]
    if interrupt:
        exchanges[0].close.side_effect = KeyboardInterrupt
    if stage == "quote":
        exchanges.insert(0, connection(data=token_body("ls")))
    serve(monkeypatch, *exchanges)
    requests, workers = [], []
    send, start = wire.HttpsTransport.send, threading.Thread.start

    def observe(sender, request, **options):
        requests.append(weakref.ref(request))
        return send(sender, request, **options)

    def launch(worker):
        workers.append(worker)
        start(worker)

    monkeypatch.setattr(wire.HttpsTransport, "send", observe)
    monkeypatch.setattr(threading.Thread, "start", launch)
    collecting = gc.isenabled()
    gc.disable()
    try:
        with client(deadline_ms=deadline_ms) as c:
            try:
                c.fetch_ticker("005930")
            except KeyboardInterrupt:
                assert interrupt
            except kt.KTradeLinkError as error:
                assert not interrupt and error.stage == stage
            else:
                pytest.fail("expected the synthetic request to fail")
            for worker in workers:
                worker.join(5)
                assert not worker.is_alive()
            assert len(requests) == len(exchanges)
            assert all(ref() is None for ref in requests)
    finally:
        if collecting:
            gc.enable()


@pytest.mark.parametrize("deadline_ms", [None, 5000])
def test_delayed_rejection_cannot_discard_a_replacement(monkeypatch, ticks, deadline_ms):
    closing, resume = threading.Event(), threading.Event()

    def delay_close():
        closing.set()
        resume.wait(10)

    # The next token response even contains the same synthetic bearer value.
    factory = serve(monkeypatch, connection(data=token_body("ls")),
                    connection(status=401, close=delay_close), connection(data=token_body("ls")))
    with client(deadline_ms=deadline_ms) as c, ThreadPoolExecutor(max_workers=1) as pool:
        quote = pool.submit(c.fetch_ticker, "005930")
        try:
            assert closing.wait(5)
            c._issue_token()
            successor = c._cache.get(c._provider, c._identity, now_ms=wire._wall_clock_ms())
        finally:
            resume.set()
        with pytest.raises(kt.AuthenticationError, match="http_unauthorized"):
            quote.result(timeout=5)
        assert c._cache.get(c._provider, c._identity, now_ms=wire._wall_clock_ms()) is successor
    assert factory.call_count == 3


@pytest.mark.parametrize("broker", ["ls", "meritz"])
def test_rejection_first_seen_after_cancellation_cannot_evict(monkeypatch, ticks, broker):
    reading, resume = threading.Event(), threading.Event()
    attempt = wire._Attempt(ticks.now + 5_000_000_000)
    worker_done = attempt._done.wait

    def stop_waiting(timeout):
        assert reading.wait(5)
        return False

    def late(value):
        reading.set()
        resume.wait(10)
        return value

    if broker == "ls":
        token, quote = token_body("ls"), connection(status=401)
        quote.getresponse.side_effect = lambda: late(quote.getresponse.return_value)
    else:
        token, quote = body(meritz.TOKEN), connection(status=500)
        quote.getresponse.return_value.read.side_effect = lambda *_: late(body({"rsp_cd": "EGW00123"}))
    factory = serve(monkeypatch, connection(data=token), quote)
    make_client = client if broker == "ls" else meritz.client
    with make_client(deadline_ms=5000) as c:
        c._issue_token()
        monkeypatch.setattr(wire, "_Attempt", lambda _: attempt)
        monkeypatch.setattr(attempt._done, "wait", stop_waiting)
        try:
            state = kt.DeliveryState.UNKNOWN if broker == "ls" else kt.DeliveryState.RESPONSE_RECEIVED
            timed_out(c, "quote", state)
            assert c._reusable_token()
        finally:
            resume.set()
            assert worker_done(5)
        assert c._reusable_token()
    assert factory.call_count == 2
