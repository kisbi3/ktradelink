"""Synthetic process boundaries. No credentials or requests leave the test."""

import itertools
import multiprocessing
import sys
import threading
import time
import weakref
from unittest.mock import MagicMock

import pytest

from ktradelink import _https_transport as wire
from ktradelink import _pacing
from ktradelink import _token_codec as codec
from ktradelink._credential_runtime import InMemoryTokenCache
from ktradelink.engine import SharedRequestBudget
from tests.test_db_wire import ACKS, GOOD, _body, _setup


class _SyntheticSender(wire.HttpsTransport):
    def _open_https(self, *args, **kwargs):
        connection = MagicMock()
        response = connection.getresponse.return_value
        response.status, response.length = 200, None
        response.read.return_value = _body(GOOD)
        return connection


def _issue(*, timed):
    identity, provider = _setup()
    sender = _SyntheticSender(network_enabled=True)
    deadline = time.monotonic_ns() + 5_000_000_000 if timed else None
    response = sender.send(wire.build_token_request(identity, provider), deadline_ns=deadline)
    lease = codec.save_example_token_response(
        response, identity, provider, InMemoryTokenCache(), now_ms=1_000, **ACKS,
    )
    return response, lease.issue_sequence


def _check_child(parent_response, budget):
    # Check before trying to acquire either lock, including on regression.
    assert not wire._TOKEN_STATE_LOCK.locked()
    assert not codec._DB_ISSUED._lock.locked()
    assert not wire._TOKENS_IN_FLIGHT and not wire._TOSS_QUOTE_WRITES
    assert not wire._TOSS_TOKEN_WRITES
    assert wire._token_send_attestation(parent_response) is None
    assert codec._DB_ISSUED._pruned_through_ns == 42
    assert not budget.allows("kis", "paper", "token", "/token")
    assert budget.allows("kiwoom", "paper", "token", "/token", reserve=True)
    # A fresh sender gets a worker and completes a mock exchange. The parent's
    # DB digest still prevents giving the returned token a second lifetime.
    with pytest.raises(codec.TokenError) as caught:
        _issue(timed=True)
    assert caught.value.kind is codec.TokenFailure.REISSUED


@pytest.mark.parametrize("real_fork", [
    False,
    pytest.param(True, marks=pytest.mark.skipif(sys.platform != "linux", reason="Linux fork")),
])
def test_child_resets_workers_but_preserves_db_evidence_and_shared_pacing(monkeypatch, real_fork):
    monkeypatch.setattr(wire, "_wall_clock_ms", lambda: 1_000)
    monkeypatch.setattr(wire, "_TOKEN_SEQUENCE", itertools.count(1))
    monkeypatch.setattr(wire, "_TOKEN_STATE_LOCK", threading.Lock())
    monkeypatch.setattr(wire, "_TOKEN_ATTESTATIONS", weakref.WeakKeyDictionary())
    monkeypatch.setattr(wire, "_TOKENS_IN_FLIGHT", {})
    monkeypatch.setattr(wire, "_TIMED_SLOTS", threading.BoundedSemaphore(0))
    monkeypatch.setattr(_pacing, "monotonic_ns", lambda: 42)
    budget = SharedRequestBudget()
    assert budget.allows("kis", "paper", "token", "/token", reserve=True)
    response, sequence = _issue(timed=False)
    assert sequence == 1
    codec._DB_ISSUED._pruned_through_ns = 42
    wire._TOKENS_IN_FLIGHT["toss", b"synthetic"] = 2
    wire._TOSS_TOKEN_WRITES[b"synthetic"] = 2
    owner = object()
    wire._TOSS_QUOTE_WRITES[b"synthetic"] = {owner}

    with wire._TOKEN_STATE_LOCK, codec._DB_ISSUED._lock:
        if real_fork:
            child = multiprocessing.get_context("fork").Process(
                target=_check_child, args=(response, budget),
            )
            child.start()
            child.join(20)
            if child.is_alive():
                child.kill()
                child.join(5)
                pytest.fail("child stalled on inherited state")
            assert child.exitcode == 0
        else:
            # Also run the callback contract on platforms without os.fork.
            wire._after_fork_child()
            codec._after_fork_child()
            _check_child(response, budget)

    assert not budget.allows("kiwoom", "paper", "token", "/token")
    if real_fork:
        assert wire._token_send_attestation(response).sequence == 1
        assert ("toss", b"synthetic") in wire._TOKENS_IN_FLIGHT
        assert wire._TOSS_TOKEN_WRITES == {b"synthetic": 2}
        assert wire._TOSS_QUOTE_WRITES == {b"synthetic": {owner}}
        assert not wire._TIMED_SLOTS.acquire(blocking=False)
