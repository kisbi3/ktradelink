"""Same-thread shutdown at synthetic client state transitions."""

import http.client
import threading
from concurrent.futures import Future
from unittest.mock import Mock

import pytest

import ktradelink as kt
from ktradelink import _credential_runtime as runtime
from ktradelink import _public_client
from tests.test_public_fetch_ticker import (
    NOW_MS,
    TOKEN,
    assert_clean,
    client,
    connection,
    serve,
    token_body,
)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(http.client, "HTTPSConnection", Mock(side_effect=AssertionError))
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: NOW_MS)


def bounded(operation):
    """A lock regression should fail the test without hanging the suite."""
    result = Future()

    def run():
        try:
            result.set_result(operation())
        except BaseException as error:
            result.set_exception(error)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(5)
    assert not worker.is_alive()
    return result.result()


def check_empty(session):
    assert session.closed
    assert not session._provider._entries
    assert not session._cache._entries and not session._cache._deadlines
    assert not session._market_cache


def save(session):
    return session._cache.put(
        session._provider, session._provider.load(session._identity),
        access_token=TOKEN, now_ms=NOW_MS, expires_at_ms=NOW_MS + 120_000, issue_sequence=1,
    )


def test_close_during_credential_replacement_discards_the_new_snapshot(monkeypatch):
    session = client()
    provider = session._provider
    pair = provider.load(session._identity).pair
    init = runtime.CredentialSnapshot.__init__

    def close_after_init(snapshot, *args):
        init(snapshot, *args)
        session.close()

    monkeypatch.setattr(runtime.CredentialSnapshot, "__init__", close_after_init)
    with pytest.raises(runtime.CredentialError) as caught:
        bounded(lambda: provider.put(session._identity, pair))
    assert caught.value.kind is runtime.CredentialFailure.STALE
    check_empty(session)


@pytest.mark.parametrize("target", ["credentials", "deadline", "lease", "markets"])
def test_close_then_interrupt_the_resumed_write_leaves_no_entries(monkeypatch, target):
    session = client("toss")

    class InterruptedWrite(dict):
        def __setitem__(self, key, value):
            session.close()
            super().__setitem__(key, value)
            raise KeyboardInterrupt

    def write():
        if target == "credentials":
            provider = session._provider
            provider._entries = InterruptedWrite(provider._entries)
            pair = provider.load(session._identity).pair
            provider.put(session._identity, pair)
        elif target == "markets":
            session._market_cache = InterruptedWrite()
            monkeypatch.setattr(_public_client, "markets_ready", lambda _: True)
            monkeypatch.setattr(kt.BrokerClient, "_ensure_token", lambda *a: None)
            monkeypatch.setattr(kt.BrokerClient, "_fetch_quote", lambda *a: ())
            session.load_markets(market="KOSPI")
        else:
            if target == "deadline":
                session._cache._deadlines = InterruptedWrite()
            else:
                session._cache._entries = InterruptedWrite()
            save(session)

    with pytest.raises(KeyboardInterrupt):
        bounded(write)
    check_empty(session)
    session.close()
    check_empty(session)


@pytest.mark.parametrize("stage", ["lease", "clock"])
def test_close_during_token_save_never_restores_a_lease(monkeypatch, stage):
    session = client()
    factory = serve(monkeypatch, connection(data=token_body("ls")))
    monkeypatch.setattr(_public_client, "_decoder_preflight", lambda _: True)
    validate = runtime.BearerLease.__post_init__

    def close_after_validation(lease):
        validate(lease)
        session.close()

    def close_at_clock():
        session.close()
        return 1

    if stage == "lease":
        monkeypatch.setattr(runtime.BearerLease, "__post_init__", close_after_validation)
    else:
        monkeypatch.setattr(runtime, "monotonic_ns", close_at_clock)
    with pytest.raises(kt.ClientClosed) as caught:
        bounded(lambda: session.fetch_ticker("005930"))
    assert_clean(caught.value)
    assert caught.value.stage == "token"
    assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    assert factory.call_count == 1
    check_empty(session)
    session.close()
    check_empty(session)


@pytest.mark.parametrize("operation", ["peek", "get", "resave"])
def test_close_during_elapsed_check_cannot_reuse_a_lease(monkeypatch, operation):
    session = client()
    save(session)

    def clock():
        session.close()
        return 1

    monkeypatch.setattr(runtime, "monotonic_ns", clock)
    if operation == "resave":
        with pytest.raises(runtime.CredentialError) as caught:
            bounded(lambda: save(session))
        assert caught.value.kind is runtime.CredentialFailure.STALE
    else:
        read = session._token_ready if operation == "peek" else session._reusable_token
        assert not bounded(read)
    check_empty(session)


@pytest.mark.parametrize("operation", ["clear", "revoke"])
def test_nested_close_preserves_interruption_and_allows_retry(monkeypatch, operation):
    session = client()
    save(session)
    store = type(session._provider if operation == "clear" else session._cache)
    original = getattr(store, operation)

    def interrupt(*args):
        monkeypatch.setattr(store, operation, original)
        session.close()
        raise KeyboardInterrupt

    monkeypatch.setattr(store, operation, interrupt)
    with pytest.raises(KeyboardInterrupt):
        bounded(session.close)
    assert session.closed
    with pytest.raises(kt.ClientClosed):
        session.fetch_ticker("005930")
    session.close()
    check_empty(session)


@pytest.mark.parametrize("hit", [True, False])
def test_close_during_market_cache_clock_rejects_result(monkeypatch, hit):
    session = client("toss")
    if hit:
        session._market_cache["KOSPI"] = (100, ())
    monkeypatch.setattr(_public_client, "markets_ready", lambda _: True)
    monkeypatch.setattr(kt.BrokerClient, "_ensure_token", lambda *a: None)
    quote = Mock(return_value=())
    monkeypatch.setattr(kt.BrokerClient, "_fetch_quote", quote)

    def clock():
        session.close()
        return 1

    monkeypatch.setattr(_public_client, "monotonic_ns", clock)
    with pytest.raises(kt.ClientClosed) as caught:
        bounded(lambda: session.load_markets(market="KOSPI"))
    assert caught.value.delivery is (
        kt.DeliveryState.NOT_SENT if hit else kt.DeliveryState.RESPONSE_RECEIVED
    )
    assert quote.call_count == int(not hit)
    check_empty(session)
