"""All broker HTTP calls in this file terminate at a synthetic TLS boundary."""

import copy
import http.client
import pickle
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
from unittest.mock import Mock

import pytest

import ktradelink as kt
from ktradelink import engine
from ktradelink._credential_runtime import CredentialError, InMemoryCredentialProvider
from ktradelink._https_transport import HttpsTransport
from ktradelink.catalog import Listing
from ktradelink.engine import BrokerEngine, TickerResult
from ktradelink.models import Candle, Market, OrderBook, Ticker
from tests import test_load_markets as listings
from tests import test_meritz_client as meritz
from tests import test_public_fetch_ohlcv as daily
from tests import test_public_fetch_order_book as books
from tests.test_public_db_toss import DB_QUOTE, DB_TOKEN, TOSS_QUOTE, TOSS_TOKEN
from tests.test_public_fetch_ticker import (
    ABS_EXPIRY_MS,
    HOSTS,
    KST_TEST_OFFSET,
    NOW_MS,
    QUOTE_BODIES,
    TOKEN_BODIES,
    Clock,
    body,
    connection,
    serve,
)

SYMBOL = "005930"
BROKERS = ("kis", "kiwoom", "ls", "db", "toss", "meritz")
TOKENS = dict(TOKEN_BODIES, db=DB_TOKEN, toss=TOSS_TOKEN, meritz=meritz.TOKEN)
QUOTES = dict(QUOTE_BODIES, db=DB_QUOTE, toss=TOSS_QUOTE, meritz=meritz.QUOTE)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def block(*args, **kwargs):
        pytest.fail("unexpected network")
    monkeypatch.setattr(socket, "socket", block)
    monkeypatch.setattr(http.client, "HTTPSConnection", block)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: NOW_MS)
    clock = Clock(0)
    monkeypatch.setattr("ktradelink._pacing.monotonic_ns", clock)
    return clock


@pytest.fixture
def native():
    pytest.importorskip("_ktradelink_native")


def add(scope, broker, enabled=True):
    device = meritz.DEVICE if broker == "meritz" else None
    credentials = kt.Credentials("SYNTHETIC_KEY_" + broker, "SYNTHETIC_SECRET_" + broker,
                                 meritz_mac_address=device)
    scope.add_broker(
        broker, credentials=credentials, allow_network=enabled, accept_unverified=enabled,
        kis_expiry_timezone=KST_TEST_OFFSET if broker == "kis" else None,
        db_production_key_acknowledged=broker == "db",
        db_no_prior_token_acknowledged=broker == "db",
    )


def response(data):
    return connection(data=body(data))


def _misdirect(monkeypatch, stage, duplicate=replace):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    send = HttpsTransport.send

    def misdirected(self, request, **options):
        other = duplicate(request) if request.purpose == stage else request
        return send(self, other, **options)

    monkeypatch.setattr(HttpsTransport, "send", misdirected)


@pytest.mark.parametrize("broker", BROKERS)
@pytest.mark.parametrize("stage", ["token", "quote"])
def test_conflicting_lengths_cannot_publish_token_or_price(monkeypatch, broker, stage):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    exchanges = [response(TOKENS[broker])]
    if stage == "quote":
        exchanges.append(response(QUOTES[broker]))
    invalid = exchanges[-1].getresponse.return_value
    size = len(invalid.read.return_value)
    invalid.getheaders.return_value = [
        ("Content-Length", str(size)), ("content-length", str(size + 1)),
    ]
    factory = serve(monkeypatch, *exchanges)
    with BrokerEngine(environment="live") as scope:
        add(scope, broker)
        with pytest.raises(kt.TransportError, match="response_body_read_failed") as caught:
            scope.fetch_ticker(broker, SYMBOL)
        assert caught.value.stage == stage
        assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
        assert scope.status(broker).token_reusable is (stage == "quote")
    invalid.read.assert_not_called()
    assert factory.call_count == len(exchanges)


@pytest.mark.parametrize(("broker", "status", "payload", "error", "reason", "reusable"), [
    ("meritz", 500, {"rsp_cd": "EGW00123"}, kt.BrokerUnavailable, "http_server_error", True),
    ("kis", 200, {"rt_cd": "1", "msg_cd": "EGW00123"}, kt.TransportError,
     "response_body_read_failed", True),
    ("ls", 401, {}, kt.AuthenticationError, "http_unauthorized", False),
])
def test_only_status_can_reject_a_lease_when_body_is_ambiguous(
    monkeypatch, broker, status, payload, error, reason, reusable,
):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    quote = connection(status, body(payload))
    invalid = quote.getresponse.return_value
    invalid.getheaders.return_value = [("Content-Length", "invalid")]
    factory = serve(monkeypatch, response(TOKENS[broker]), quote)
    with BrokerEngine(environment="live") as scope:
        add(scope, broker)
        with pytest.raises(error, match=reason) as caught:
            scope.fetch_ticker(broker, SYMBOL)
        assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
        assert scope.status(broker).token_reusable is reusable
    invalid.read.assert_not_called()
    assert factory.call_count == 2


@pytest.mark.parametrize("broker", BROKERS)
@pytest.mark.parametrize("stage", ["token", "quote"])
def test_response_must_belong_to_the_exact_send(monkeypatch, broker, stage):
    """A different request can have the same credentials, route and attested response."""
    _misdirect(monkeypatch, stage)
    factory = serve(monkeypatch, response(TOKENS[broker]), response(QUOTES[broker]))
    with BrokerEngine(environment="live") as scope:
        add(scope, broker)
        with pytest.raises(kt.ResponseSchemaError, match=f"{stage}_response_unbound") as caught:
            scope.fetch_ticker(broker, SYMBOL)
        assert caught.value.stage == stage
        assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
        assert caught.value.__context__ is caught.value.__cause__ is None
        assert scope.status(broker).token_reusable is (stage == "quote")
        assert factory.call_count == (1 if stage == "token" else 2)


@pytest.mark.parametrize("broker", BROKERS)
def test_401_revokes_once_on_the_calling_thread(monkeypatch, broker):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    factory = serve(monkeypatch, response(TOKENS[broker]), connection(401))
    with BrokerEngine(environment="live") as scope:
        add(scope, broker)
        cache = scope._client(broker, "fetch_ticker")._cache
        revoke = type(cache).revoke_if_current
        callers = []

        def observed(*args):
            callers.append(threading.get_ident())
            return revoke(*args)

        monkeypatch.setattr(type(cache), "revoke_if_current", observed)
        with pytest.raises(kt.AuthenticationError, match="http_unauthorized"):
            scope.fetch_ticker(broker, SYMBOL)
        assert not scope.status(broker).token_reusable
        assert callers == [threading.get_ident()]
    assert factory.call_count == 2


@pytest.mark.parametrize(("broker", "status", "data"), [
    ("ls", 401, {}),
    ("meritz", 500, {"rsp_cd": "EGW00123"}),
])
@pytest.mark.parametrize("duplicate", [replace, copy.copy])
def test_another_send_cannot_revoke_a_quote_lease(monkeypatch, broker, status, data, duplicate):
    _misdirect(monkeypatch, "quote", duplicate)
    factory = serve(monkeypatch, response(TOKENS[broker]), connection(status, body(data)))
    with BrokerEngine(environment="live") as scope:
        add(scope, broker)
        with pytest.raises(kt.ResponseSchemaError, match="quote_response_unbound") as caught:
            scope.fetch_ticker(broker, SYMBOL)
        assert caught.value.delivery is kt.DeliveryState.UNKNOWN
        assert scope.status(broker).token_reusable
        assert factory.call_count == 2


def _reject_untrusted_quote(monkeypatch, broker, method, quote, reason):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    monkeypatch.setattr("ktradelink._public_client._book_decoder_preflight", lambda _: True)
    factory = serve(monkeypatch, response(TOKENS[broker]), quote)
    with BrokerEngine(environment="paper") as scope:
        add(scope, broker)
        with pytest.raises(kt.ResponseSchemaError, match=reason) as caught:
            getattr(scope, method)(broker, SYMBOL)
        assert caught.value.stage == "quote"
        assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
        assert caught.value.__context__ is caught.value.__cause__ is None
        assert "SYNTHETIC" not in repr(vars(caught.value))
        assert scope.status(broker).token_reusable
    assert factory.call_count == 2


@pytest.mark.parametrize(("broker", "method", "echo"), [
    ("kis", "fetch_ticker", "FHKST01010200"),
    ("kis", "fetch_order_book", "FHKST01010100"),
    ("kiwoom", "fetch_ticker", "ka10004"),
    ("kiwoom", "fetch_order_book", "ka10001"),
    ("kiwoom", "fetch_ticker", None),
    ("kiwoom", "fetch_order_book", None),
])
def test_misdirected_body_error_cannot_revoke_a_good_token(monkeypatch, broker, method, echo):
    if broker == "kis":
        quote = response({"rt_cd": "1", "msg_cd": "EGW00123"})
        header = "tr_id"
    else:
        quote = response({"return_code": 8005})
        header = "api-id"
    quote.getresponse.return_value.getheader.side_effect = {header: echo}.get
    _reject_untrusted_quote(monkeypatch, broker, method, quote, "quote_api_id_mismatch")


@pytest.mark.parametrize("method", ["fetch_ticker", "fetch_order_book"])
@pytest.mark.parametrize("code", ["EGW00123", "EGW00201", "MCA00124"])
def test_kis_success_cannot_override_a_known_failure(monkeypatch, method, code):
    data = QUOTES["kis"] if method == "fetch_ticker" else books.payload("kis")
    quote = response({**data, "rt_cd": "0", "msg_cd": code, "msg1": "SYNTHETIC"})
    _reject_untrusted_quote(monkeypatch, "kis", method, quote, "quote_status_conflict")


def test_kis_conflicting_status_precedes_a_missing_symbol(monkeypatch):
    quote = response({"rt_cd": "0", "msg_cd": "EGW00123", "output": {}})
    _reject_untrusted_quote(monkeypatch, "kis", "fetch_ticker", quote, "quote_status_conflict")


@pytest.mark.parametrize("broker", ["kis", "kiwoom"])
@pytest.mark.parametrize("symbol", ["000660", None, 5930])
def test_book_rejects_conflicting_optional_symbol(monkeypatch, broker, symbol):
    data = books.payload(broker)
    if broker == "kis":
        data["output1"]["stck_shrn_iscd"] = symbol
    else:
        data["stk_cd"] = symbol
    _reject_untrusted_quote(monkeypatch, broker, "fetch_order_book", books.connection(data),
                            "quote_symbol_unverified")


@pytest.mark.parametrize("broker", ["kis", "kiwoom"])
def test_book_accepts_a_matching_optional_symbol(monkeypatch, broker, native):
    data = books.payload(broker)
    if broker == "kis":
        data["output1"]["stck_shrn_iscd"] = SYMBOL
        data["msg_cd"] = "SYNTHETIC_UNMAPPED"
    else:
        data["stk_cd"] = SYMBOL
    factory = serve(monkeypatch, response(TOKENS[broker]), books.connection(data))
    with BrokerEngine(environment="paper") as scope:
        add(scope, broker)
        assert scope.fetch_order_book(broker, SYMBOL).symbol == SYMBOL
    assert factory.call_count == 2


@pytest.mark.parametrize("wrong_id", [False, True])
def test_kiwoom_wrapped_rejection_must_match_request(monkeypatch, wrong_id):
    data = {"return_code": 3, "return_msg": "[8005:SYNTHETIC]", "stk_cd": "000660"}
    quote = response(data)
    if wrong_id:
        quote.getresponse.return_value.getheader.side_effect = {"api-id": "ka10004"}.get
    _reject_untrusted_quote(monkeypatch, "kiwoom", "fetch_ticker", quote,
                            "quote_api_id_mismatch" if wrong_id else "quote_symbol_unverified")


@pytest.mark.parametrize("broker", ["kis", "kiwoom"])
def test_rejection_for_a_different_symbol_cannot_revoke(monkeypatch, broker):
    if broker == "kis":
        data = {"rt_cd": "1", "msg_cd": "EGW00123", "output": {"stck_shrn_iscd": "000660"}}
    else:
        data = {"return_code": 8005, "stk_cd": "000660"}
    _reject_untrusted_quote(monkeypatch, broker, "fetch_ticker", response(data),
                            "quote_symbol_unverified")


@pytest.mark.parametrize("value", [None, "demo", "simulation", "", "PAPER", True, []])
def test_environment_is_explicit(value):
    with pytest.raises(TypeError):
        BrokerEngine()
    with pytest.raises(kt.InvalidParameter):
        BrokerEngine(environment=value)


@pytest.mark.parametrize("value", [None, True, 0, -1, 60_001, 1.0])
def test_deadline_required(value):
    with pytest.raises(kt.InvalidParameter):
        BrokerEngine(environment="live", deadline_ms=value)


def test_no_default_network_duplicate_or_copy(monkeypatch):
    created = []
    factory = kt.connect

    def record(*args, **kwargs):
        assert kwargs["rate_limit"] is True and kwargs["deadline_ms"] == 500
        created.append(factory(*args, **kwargs))
        return created[-1]

    monkeypatch.setattr(kt, "connect", record)
    with BrokerEngine(environment="paper", deadline_ms=500) as scope:
        scope.add_broker("kiwoom", credentials=kt.Credentials("SYNTHETIC_KEY", "SYNTHETIC_SECRET"))
        add(scope, "kis", False)
        assert scope.brokers == ("kiwoom", "kis")
        assert scope.environment == "paper" and "SYNTHETIC" not in repr(scope)
        with pytest.raises(AttributeError):
            scope.environment = "live"
        with pytest.raises(kt.InvalidParameter, match="already_registered"):
            add(scope, "kiwoom")
        with pytest.raises(kt.NetworkDisabled):
            scope.fetch_ticker("kiwoom", SYMBOL)
        for op in (copy.copy, copy.deepcopy, pickle.dumps):
            with pytest.raises(TypeError):
                op(scope)
        assert len(created) == 2 and not any(c.closed for c in created)
    assert all(c.closed for c in created) and scope.closed and scope.brokers == ()
    scope.close()
    with pytest.raises(kt.ClientClosed):
        add(scope, "kis")
    with pytest.raises(kt.ClientClosed):
        scope.fetch_ticker("kiwoom", SYMBOL)
    with pytest.raises(kt.ClientClosed):
        scope.__enter__()


def test_closing_stops_later_batch_reads_before_first_client_cleanup(monkeypatch):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    started, closing, release = threading.Event(), threading.Event(), threading.Event()
    first, later = connection(status=401), connection(status=401)
    factory = serve(monkeypatch, first, later)
    scope = BrokerEngine(environment="paper")
    add(scope, "kis")
    add(scope, "kiwoom")
    provider = scope._clients["kis"]._provider
    clear = InMemoryCredentialProvider.clear

    def wait_for_close():
        started.set()
        assert closing.wait(5)
        return first.getresponse.return_value

    def blocked_clear(self, identity):
        if self is provider:
            closing.set()
            assert release.wait(5)
        clear(self, identity)

    first.getresponse.side_effect = wait_for_close
    monkeypatch.setattr(InMemoryCredentialProvider, "clear", blocked_clear)
    with ThreadPoolExecutor(max_workers=2) as pool:
        read = pool.submit(scope.fetch_tickers, SYMBOL, brokers=("kis", "kiwoom"))
        assert started.wait(5)
        cleanup = pool.submit(scope.close)
        try:
            results = read.result(timeout=5)
            assert scope.closed and not scope.brokers
        finally:
            release.set()
        cleanup.result(timeout=5)
    assert [row.broker for row in results] == ["kis", "kiwoom"]
    assert results[0].error.category == "authentication"
    assert results[1].error.category == "closed"
    assert results[1].error.delivery == kt.DeliveryState.NOT_SENT.value
    assert factory.call_count == 1
    later.request.assert_not_called()


@pytest.mark.parametrize("stage", ["token", "quote"])
def test_engine_shutdown_blocks_a_peer_already_in_handshake(monkeypatch, stage):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    scope = BrokerEngine(environment="paper")
    add(scope, "kis", False)
    add(scope, "kiwoom")
    first, peer = scope._clients.values()
    provider, identity = peer._provider, peer._identity
    snapshot = provider.load(identity)
    connected, retiring, release = threading.Event(), threading.Event(), threading.Event()
    clear = InMemoryCredentialProvider.clear

    def pause(self, key):
        if self is first._provider:
            retiring.set()
            assert release.wait(5)
        clear(self, key)

    def handshake():
        connected.set()
        assert retiring.wait(5)

    monkeypatch.setattr(InMemoryCredentialProvider, "clear", pause)
    blocked = connection()
    blocked.connect.side_effect = handshake
    earlier = [response(TOKENS["kiwoom"])] if stage == "quote" else []
    factory = serve(monkeypatch, *earlier, blocked)
    with ThreadPoolExecutor(max_workers=2) as pool:
        read = pool.submit(scope.fetch_ticker, "kiwoom", SYMBOL)
        assert connected.wait(5)
        cleanup = pool.submit(scope.close)
        try:
            error = read.exception(timeout=5)
            assert isinstance(error, kt.ClientClosed)
            assert (error.stage, error.delivery) == (stage, kt.DeliveryState.NOT_SENT)
            assert peer.closed and not peer._token_ready()
            with pytest.raises(CredentialError):
                provider.load(identity)
            with pytest.raises(CredentialError):
                provider.put(identity, snapshot.pair)
        finally:
            release.set()
        cleanup.result(timeout=5)
    blocked.request.assert_not_called()
    blocked.close.assert_called_once()
    assert factory.call_count == len(earlier) + 1
    assert not provider._entries and not peer._cache._entries


def test_interrupted_cleanup_closes_peers_and_can_be_finished(monkeypatch):
    scope = BrokerEngine(environment="paper")
    add(scope, "kis")
    add(scope, "kiwoom")
    first, second = scope._clients.values()
    clear = InMemoryCredentialProvider.clear
    calls = []

    def interrupt_once(provider, identity):
        calls.append(identity.broker)
        if len(calls) == 1:
            raise KeyboardInterrupt
        clear(provider, identity)

    monkeypatch.setattr(InMemoryCredentialProvider, "clear", interrupt_once)
    with pytest.raises(KeyboardInterrupt):
        scope.close()
    assert scope.closed and not scope.brokers
    assert first.closed and second.closed
    assert not second._provider._entries
    with pytest.raises(kt.ClientClosed):
        scope.fetch_ticker("kiwoom", SYMBOL)
    scope.close()
    scope.close()
    assert calls == ["kis", "kiwoom", "kis"]
    assert not first._provider._entries and not scope._clients


def test_interrupted_retirement_cannot_leave_a_selected_client_open(monkeypatch):
    scope = BrokerEngine(environment="paper")
    add(scope, "kis")
    add(scope, "kiwoom")
    first, second = scope._clients.values()
    retire = InMemoryCredentialProvider.retire

    def interrupt(provider):
        if provider is second._provider:
            monkeypatch.setattr(InMemoryCredentialProvider, "retire", retire)
            raise KeyboardInterrupt
        retire(provider)

    monkeypatch.setattr(InMemoryCredentialProvider, "retire", interrupt)
    with pytest.raises(KeyboardInterrupt):
        scope.close()
    assert scope.closed and first.closed and second.closed and not scope.brokers
    with pytest.raises(kt.ClientClosed):
        second.fetch_ticker(SYMBOL)
    with pytest.raises(CredentialError):
        second._provider.load(second._identity)
    scope.close()
    assert not first._provider._entries and not second._provider._entries


@pytest.mark.parametrize("stage", ["registration", "cleanup"])
def test_nested_close_does_not_deadlock_or_lose_cleanup(monkeypatch, stage):
    scope = BrokerEngine(environment="paper")
    created = []
    connect = kt.connect
    clear = InMemoryCredentialProvider.clear

    def register(*args, **kwargs):
        client = connect(*args, **kwargs)
        created.append(client)
        if stage == "registration":
            scope.close()
        return client

    def nested(provider, identity):
        if stage == "cleanup":
            monkeypatch.setattr(InMemoryCredentialProvider, "clear", clear)
            scope.close()
            raise KeyboardInterrupt
        clear(provider, identity)

    monkeypatch.setattr(kt, "connect", register)
    monkeypatch.setattr(InMemoryCredentialProvider, "clear", nested)
    errors = []

    def run():
        try:
            if stage == "registration":
                with pytest.raises(kt.ClientClosed):
                    add(scope, "kiwoom")
            else:
                add(scope, "kiwoom")
                with pytest.raises(KeyboardInterrupt):
                    scope.close()
                scope.close()
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(5)
    assert not worker.is_alive()
    if errors:
        raise errors[0]
    assert scope.closed and not scope._clients
    assert created[0].closed and not created[0]._provider._entries


def test_concurrent_close_preserves_interrupted_cleanup(monkeypatch):
    scope = BrokerEngine(environment="paper")
    add(scope, "kiwoom")
    client = scope._clients["kiwoom"]
    started, release = threading.Event(), threading.Event()
    clear = InMemoryCredentialProvider.clear

    def interrupt(provider, identity):
        monkeypatch.setattr(InMemoryCredentialProvider, "clear", clear)
        started.set()
        assert release.wait(5)
        raise KeyboardInterrupt

    monkeypatch.setattr(InMemoryCredentialProvider, "clear", interrupt)
    with ThreadPoolExecutor(max_workers=1) as pool:
        closing = pool.submit(scope.close)
        try:
            assert started.wait(5)
            detached = scope._clients
            scope.close()
            # An empty observer must never publish a replacement mapping
            # that could overwrite another closer's restored work.
            assert scope._clients is detached
        finally:
            release.set()
        with pytest.raises(KeyboardInterrupt):
            closing.result(timeout=5)
    assert client.closed and client._provider._entries
    scope.close()
    assert not client._provider._entries and not scope._clients


def test_reentrant_registration_keeps_one_client_and_clears_the_other(monkeypatch):
    scope = BrokerEngine(environment="paper")
    connect = kt.connect
    created = []

    def register(*args, **kwargs):
        client = connect(*args, **kwargs)
        created.append(client)
        if len(created) == 1:
            add(scope, "kiwoom")
        return client

    monkeypatch.setattr(kt, "connect", register)
    with scope:
        with pytest.raises(kt.InvalidParameter, match="already_registered"):
            add(scope, "kiwoom")
        assert scope._clients["kiwoom"] is created[1]
        assert created[0].closed and not created[1].closed
    assert all(c.closed and not c._provider._entries for c in created)


def test_inherited_engine_detaches_without_inherited_lock(monkeypatch):
    scope = BrokerEngine(environment="paper")
    add(scope, "kiwoom")
    child = scope._clients["kiwoom"]
    monkeypatch.setattr(engine, "getpid", lambda: -1)
    with scope._lock:
        with pytest.raises(kt.ClientClosed, match="inherited"):
            scope.fetch_ticker("kiwoom", SYMBOL)
        scope.close()
    assert scope.closed and child.closed


@pytest.mark.parametrize("broker", ["ls", "db", "toss", "meritz"])
def test_paper_excludes_unreviewed_brokers_before_connect(monkeypatch, broker):
    factory = Mock(side_effect=AssertionError)
    monkeypatch.setattr(kt, "connect", factory)
    with BrokerEngine(environment="paper") as scope:
        with pytest.raises(kt.UnsupportedCapability, match="paper_route"):
            add(scope, broker)
        assert not scope.brokers
    factory.assert_not_called()


def test_registration_preserves_all_explicit_gates():
    creds = kt.Credentials("SYNTHETIC_KEY", "SYNTHETIC_SECRET")
    with BrokerEngine(environment="live") as scope:
        with pytest.raises(kt.InvalidParameter, match="timezone"):
            scope.add_broker("kis", credentials=creds)
        with pytest.raises(kt.UnsupportedCapability, match="acknowledged"):
            scope.add_broker("ls", credentials=creds, allow_network=True)
        for broker in ("db", "meritz"):
            with pytest.raises(kt.UnsupportedCapability):
                scope.add_broker(broker, credentials=creds, allow_network=True,
                                 accept_unverified=True)
        assert not scope.brokers


@pytest.mark.parametrize("selection", [
    (), None, [], "kis", ("kis", "kis"), ("kis", "kiwoom"), ("kis", "db"), ("kis", []),
    ("kis", "other"), ("kis", "ls"), ("kis",) * 7,
])
def test_validate_whole_selection_before_first_write(selection):
    with BrokerEngine(environment="paper") as scope:
        add(scope, "kis")
        with pytest.raises(kt.KTradeLinkError) as caught:
            scope.fetch_tickers(SYMBOL, brokers=selection)
        assert caught.value.delivery is kt.DeliveryState.NOT_SENT


def test_validate_later_broker_before_first_write():
    with BrokerEngine(environment="paper") as scope:
        add(scope, "kis")
        add(scope, "kiwoom", False)
        with pytest.raises(kt.NetworkDisabled):
            scope.fetch_tickers(SYMBOL, brokers=scope.brokers)
        with pytest.raises(kt.UnsupportedCapability):
            scope.fetch_tickers("0101N0", brokers=scope.brokers)
        with pytest.raises(kt.UnsupportedCapability):
            scope.fetch_tickers(SYMBOL, brokers=scope.brokers, venue="NXT")


def test_method_and_venue_gates():
    with BrokerEngine(environment="paper") as scope:
        add(scope, "kis")
        with pytest.raises(kt.UnsupportedCapability):
            scope.fetch_ohlcv("kis", SYMBOL, adjustment="adjusted")
        with pytest.raises(kt.UnsupportedCapability):
            scope.load_markets("kis", market="KOSPI")
    with BrokerEngine(environment="live") as scope:
        add(scope, "ls")
        add(scope, "toss")
        with pytest.raises(kt.UnsupportedCapability):
            scope.fetch_order_book("ls", SYMBOL)
        with pytest.raises(kt.UnsupportedCapability, match="composite"):
            scope.fetch_order_book("toss", SYMBOL)


def test_six_broker_dispatch_through_real_clients_and_decoders(monkeypatch, native):
    wires = [response(data) for b in BROKERS for data in (TOKENS[b], QUOTES[b])]
    factory = serve(monkeypatch, *wires)
    with BrokerEngine(environment="live") as scope:
        for broker in reversed(BROKERS):
            add(scope, broker)
        assert factory.call_count == 0
        rows = scope.fetch_tickers(SYMBOL, brokers=BROKERS)
    assert factory.call_count == 12
    assert tuple(r.broker for r in rows) == BROKERS
    for i, row in enumerate(rows):
        assert type(row) is TickerResult and row.error is None, row
        assert type(row.ticker) is Ticker and row.environment == "live"
        assert (row.ticker.broker, row.ticker.symbol, row.ticker.venue) == (row.broker, SYMBOL, "KRX")
        auth, read = wires[2*i:2*i+2]
        auth.request.assert_called_once()
        read.request.assert_called_once()
        assert "SYNTHETIC_KEY_" + row.broker in repr(auth.request.call_args)
        for other in set(BROKERS) - {row.broker}:
            assert "SYNTHETIC_KEY_" + other not in repr((auth.request.call_args, read.request.call_args))
    with pytest.raises(FrozenInstanceError):
        rows[0].broker = "other"


@pytest.mark.parametrize("broker", ["kis", "kiwoom"])
def test_paper_ticker_and_book_reuse_token_with_shared_pacing(monkeypatch, offline, native, broker):
    factory = serve(monkeypatch, response(TOKENS[broker]), response(QUOTES[broker]),
                    books.connection(books.payload(broker)))
    with BrokerEngine(environment="paper") as scope:
        add(scope, broker)
        assert scope.fetch_ticker(broker, SYMBOL).broker == broker
        with pytest.raises(kt.RateLimitExceeded):
            scope.fetch_order_book(broker, SYMBOL, limit=1)
        assert factory.call_count == 2
        offline.now += 1_000_000_000
        book = scope.fetch_order_book(broker, SYMBOL, limit=1)
        assert type(book) is OrderBook and len(book.asks) == 1
    assert factory.call_count == 3
    assert all((c.args[0], c.kwargs["port"]) == HOSTS[broker, "paper"]
               for c in factory.call_args_list)


def test_partial_failure_is_sanitised_and_never_retried(monkeypatch, native):
    bad = connection(401, b"SYNTHETIC_PRIVATE")
    factory = serve(monkeypatch, bad, response(TOKENS["kis"]), response(QUOTES["kis"]))
    with BrokerEngine(environment="paper") as scope:
        add(scope, "kis")
        add(scope, "kiwoom")
        failed, ok = scope.fetch_tickers(SYMBOL, brokers=("kiwoom", "kis"))
    assert failed.broker == "kiwoom" and failed.ticker is None
    assert (failed.error.category, failed.error.stage) == ("authentication", "token")
    assert ok.ticker.broker == "kis" and ok.error is None
    assert "SYNTHETIC" not in repr(failed)
    assert [c.args[0] for c in factory.call_args_list] == [
        HOSTS[b, "paper"][0] for b in ("kiwoom", "kis", "kis")
    ]
    bad.request.assert_called_once()


def test_other_typed_methods_reach_reviewed_routes(monkeypatch, native):
    factory = serve(monkeypatch, daily.token(), daily.connection(daily.page("20261103", "20261102")),
                    listings.token(), listings.response(listings.ROW))
    with BrokerEngine(environment="paper") as scope:
        add(scope, "kiwoom")
        candles = scope.fetch_ohlcv("kiwoom", **daily.QUERY)
        assert len(candles) == 2 and type(candles[0]) is Candle
    with BrokerEngine(environment="live") as scope:
        add(scope, "toss")
        markets = scope.load_markets("toss", market="KOSPI")
        assert len(markets) == 1 and type(markets[0]) is Market
    assert factory.call_count == 4


def test_invalid_result_cannot_mix_data_and_diagnostics():
    error = engine.diagnose(kt.BrokerRejected("ignored"))
    ticker = Ticker(SYMBOL, "KRX", "kis", Decimal("1"))
    for broker, environment, value, failure in (
        ("kis", "paper", ticker, error), ("kis", "paper", None, None),
        ("kiwoom", "paper", ticker, None), ("kis", "paper", None, "raw message"),
        ("kis", "mock", None, error), ("unknown", "paper", ticker, None),
    ):
        with pytest.raises(kt.InvalidParameter):
            TickerResult(broker, environment, value, failure)


def test_live_and_paper_instances_do_not_share_tokens_or_pacing(monkeypatch, native):
    wires = []
    markers = ("SYNTHETIC_PAPER_ONLY", "SYNTHETIC_LIVE_ONLY")
    for marker in markers:
        wires.extend([response(dict(TOKENS["kiwoom"], token=marker)), response(QUOTES["kiwoom"])])
    factory = serve(monkeypatch, *wires)
    with BrokerEngine(environment="paper") as paper, BrokerEngine(environment="live") as live:
        for i, scope in enumerate((paper, live)):
            scope.add_broker("kiwoom", credentials=kt.Credentials("KEY_" + markers[i],
                             "SECRET_" + markers[i]), allow_network=True, accept_unverified=True)
            assert scope.fetch_ticker("kiwoom", SYMBOL).symbol == SYMBOL
            call = wires[i*2+1].request.call_args
            assert call.kwargs["headers"]["authorization"] == "Bearer " + markers[i]
            assert markers[1-i] not in repr(call)
    assert [c.args[0] for c in factory.call_args_list] == [
        HOSTS["kiwoom", env][0] for env in ("paper", "paper", "live", "live")
    ]


def test_session_status_is_local_immutable_and_scoped():
    with BrokerEngine(environment="paper") as scope:
        with pytest.raises(kt.InvalidParameter):
            scope.status("kiwoom")
        add(scope, "kiwoom", enabled=False)
        snapshot = scope.status("kiwoom")
        assert snapshot == engine.SessionStatus("kiwoom", "paper", False, False)
        with pytest.raises(FrozenInstanceError):
            snapshot.network_enabled = True
        with pytest.raises(kt.NetworkDisabled):
            scope.fetch_listing_ticker(Listing("kiwoom", "paper", "KOSPI", SYMBOL, "KRX"))
    with pytest.raises(kt.ClientClosed):
        scope.status("kiwoom")


@pytest.mark.parametrize(("row", "error"), [
    (None, kt.InvalidParameter),
    (Listing("kiwoom", "live", "KOSPI", SYMBOL, "KRX"), kt.UnsupportedCapability),
    (Listing("kiwoom", "paper", "KOSPI", SYMBOL), kt.InvalidVenue),
    (Listing("kiwoom", "paper", "KOSDAQ", SYMBOL, "NXT"), kt.UnsupportedCapability),
    (Listing("kiwoom", "paper", "KOSPI", SYMBOL, "BROKER_COMPOSITE"), kt.UnsupportedCapability),
    (Listing("kis", "paper", "KOSPI", SYMBOL, "KRX"), kt.InvalidParameter),
])
def test_listing_preserves_venue_environment_and_registration(row, error):
    with BrokerEngine(environment="paper") as scope:
        add(scope, "kiwoom")
        with pytest.raises(error):
            scope.fetch_listing_ticker(row)


def test_session_snapshot_never_issues_refreshes_or_evicts(monkeypatch, native, offline):
    clock = Clock(NOW_MS)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", clock)
    factory = serve(monkeypatch, response(TOKENS["kiwoom"]), response(QUOTES["kiwoom"]),
                    response(QUOTES["kiwoom"]))
    row = Listing("kiwoom", "paper", "KOSPI", SYMBOL, "KRX")
    with BrokerEngine(environment="paper") as scope:
        add(scope, "kiwoom")
        assert scope.status("kiwoom") == engine.SessionStatus("kiwoom", "paper", True, False)
        factory.assert_not_called()
        assert scope.fetch_listing_ticker(row).symbol == SYMBOL
        snapshot = scope.status("kiwoom")
        assert snapshot.token_reusable and "SYNTHETIC" not in repr(snapshot)
        offline.now += 400_000_000
        scope.fetch_listing_ticker(row)
        cache = scope._clients["kiwoom"]._cache
        entries = cache._entries.copy()
        assert len(entries) == 1
        clock.now = ABS_EXPIRY_MS - 60_000
        assert not scope.status("kiwoom").token_reusable
        assert cache._entries == entries
        assert factory.call_count == 3


def test_toss_session_status_checks_latest_issuance_without_mutation(monkeypatch, native, offline):
    budget = engine.SharedRequestBudget()
    replacement = dict(TOSS_TOKEN, access_token="SYNTHETIC_REPLACEMENT")
    factory = serve(monkeypatch, response(TOSS_TOKEN), response(TOSS_QUOTE),
                    response(replacement), response(TOSS_QUOTE))
    with (BrokerEngine(environment="live", request_budget=budget) as first,
          BrokerEngine(environment="live", request_budget=budget) as second):
        for scope in (first, second):
            add(scope, "toss")
            scope.fetch_ticker("toss", SYMBOL)
            assert scope.status("toss").token_reusable
            offline.now += 1_000_000_000
        cache = first._clients["toss"]._cache
        entries = cache._entries.copy()
        assert len(entries) == 1
        assert not first.status("toss").token_reusable
        assert cache._entries == entries
        assert second.status("toss").token_reusable
        assert factory.call_count == 4
        with pytest.raises(kt.TransportError, match="token_invalid_before_send") as exc:
            first.fetch_ticker("toss", SYMBOL)
        assert exc.value.delivery is kt.DeliveryState.NOT_SENT
        assert factory.call_count == 4
