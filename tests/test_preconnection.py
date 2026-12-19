"""The CLI is run in its own process, with no broker access."""

import importlib.util
import json
import os
import subprocess
import sys
import threading
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import Mock

import pytest

import ktradelink as kt
from ktradelink.diagnostics import Diagnostic, diagnose

TOOL = Path(__file__).resolve().parents[1] / "tools" / "check_connection.py"
MARKER = "SYNTHETIC_PRIVATE_INPUT"


def run_tool(*args):
    result = subprocess.run(
        [sys.executable, str(TOOL), *args], text=True, capture_output=True, timeout=60,
        env={**os.environ, "KTRADELINK_LS_APP_KEY": MARKER, "KTRADELINK_LS_APP_SECRET": MARKER},
    )
    for value in (MARKER, "SYNTHETIC", "71000", "005930", "https://", "Bearer", "Traceback"):
        assert value not in result.stdout + result.stderr
    return result


def test_complete_matrix():
    result = run_tool("--json")
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    assert len(rows) == 12 and all(r["mode"] == "offline" for r in rows)
    assert len({(r["broker"], r["environment"]) for r in rows}) == 12
    assert {(r["broker"], r["environment"]) for r in rows if r["status"] == "blocked"} == {
        (b, "paper") for b in ("ls", "db", "toss", "meritz")
    }
    enabled = [r for r in rows if r["status"] != "blocked"]
    if importlib.util.find_spec("_ktradelink_native") is None:
        assert result.returncode == 1
        for row in enabled:
            assert row["status"] == "failed" and row["code"] == "native_decoder_unavailable"
            assert row["delivery"] == "not_sent"
    else:
        assert result.returncode == 0, result.stdout
        assert all(r["status"] == "pass" for r in enabled)


def test_no_fallback_and_no_secret_options():
    result = run_tool("--broker", "ls", "--environment", "paper")
    assert result.returncode == 2
    assert result.stdout.strip() == "mode=offline broker=ls environment=paper status=blocked"
    assert run_tool("--live", MARKER).returncode == 2
    assert run_tool("--broker", MARKER).returncode == 2


@pytest.fixture
def checker():
    spec = importlib.util.spec_from_file_location("check_connection", TOOL)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


def test_forbid_socket_access(checker):
    for event in ("socket.__new__", "socket.getaddrinfo", "socket.connect"):
        with pytest.raises(RuntimeError):
            checker._deny_sockets(event, (MARKER,))


def test_late_worker_keeps_its_offline_connection(checker, monkeypatch):
    """Pause between calculating the connection timeout and opening HTTPS."""
    wire = checker.wire
    outsider = Mock(side_effect=AssertionError("escaped the local replay"))
    monkeypatch.setattr(wire.http.client, "HTTPSConnection", outsider)
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    arrived, resume, replayed = threading.Event(), threading.Event(), threading.Event()
    caller = threading.get_ident()
    attempt = wire._Attempt(wire._elapsed_ns() + 30_000_000_000)
    wait_done = attempt._done.wait
    open_fake = checker._Replay._open_https

    def remaining():
        if threading.get_ident() != caller:
            arrived.set()
            assert resume.wait(5)
        return 10

    def timeout(_seconds):
        assert arrived.wait(5)
        return False

    def observed(self, *args, **kwargs):
        replayed.set()
        return open_fake(self, *args, **kwargs)

    monkeypatch.setattr(attempt, "remaining", remaining)
    monkeypatch.setattr(attempt._done, "wait", timeout)
    monkeypatch.setattr(wire, "_Attempt", lambda _: attempt)
    monkeypatch.setattr(checker._Replay, "_open_https", observed)
    try:
        with pytest.raises(kt.TransportError, match="deadline_exceeded"):
            checker._check("ls", "live")
    finally:
        resume.set()
        assert wait_done(5)
    outsider.assert_not_called()
    assert replayed.is_set()


@pytest.mark.skipif(importlib.util.find_spec("_ktradelink_native") is None, reason="native")
def test_repeated_check_preserves_db_history(checker):
    from ktradelink import _token_codec

    history = _token_codec._DB_ISSUED
    assert checker._check("db", "live") == "pass"
    assert checker._check("db", "live") == "pass"
    assert history is _token_codec._DB_ISSUED and len(history._seen) == 2


@pytest.mark.skipif(importlib.util.find_spec("_ktradelink_native") is None, reason="native")
def test_later_success_cannot_hide_an_earlier_mismatch(checker, monkeypatch):
    connect = checker._Replay._open_https

    def retry(replay, host, **options):
        with pytest.raises(ValueError):
            connect(replay, "probe.invalid", **options)
        return connect(replay, host, **options)

    monkeypatch.setattr(checker._Replay, "_open_https", retry)
    with pytest.raises(checker._Mismatch) as caught:
        checker._check("kis", "paper")
    assert (caught.value.stage, caught.value.code) == ("token", "origin_mismatch")


def test_broken_planner_cannot_supply_its_own_expected_host(checker, monkeypatch):
    from ktradelink import _request_plan

    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    monkeypatch.setitem(_request_plan._LIVE_ORIGINS, "ls", "https://probe.invalid:8080")
    with pytest.raises(checker._Mismatch) as caught:
        checker._check("ls", "live")
    assert (caught.value.stage, caught.value.code) == ("token", "origin_mismatch")


@pytest.mark.parametrize(("broker", "env", "stage", "mutation", "reason"), [
    ("kis", "paper", "quote", "symbol", "target_mismatch"),
    ("kiwoom", "paper", "quote", "symbol_body", "body_mismatch"),
    ("ls", "live", "token", "secret", "body_mismatch"),
    ("db", "live", "token", "query", "target_mismatch"),
    ("toss", "live", "quote", "extra_header", "headers_mismatch"),
    ("meritz", "live", "quote", "bearer", "headers_mismatch"),
    ("kiwoom", "live", "token", "wrong_port", "origin_mismatch"),
    ("kis", "live", "quote", "wrong_host", "origin_mismatch"),
])
def test_cli_rejects_wire_drift_without_echoing_it(
        checker, monkeypatch, capsys, broker, env, stage, mutation, reason):
    connect = checker._Replay._open_https
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)

    def altered(replay, host, **options):
        if replay.writes != int(stage == "quote"):
            return connect(replay, host, **options)
        if mutation == "wrong_port":
            options["port"] = 9999
        if mutation == "wrong_host":
            host = "probe.invalid"
        connection = connect(replay, host, **options)
        send = connection.request

        def request(verb, target, *, headers, body):
            if mutation == "query":
                target += "?unexpected=" + MARKER
            if mutation == "symbol":
                target = target.replace("005930", "000660")
            if mutation == "symbol_body":
                body = body.replace(b"005930", b"000660")
            if mutation == "secret":
                body += b"&extra=" + MARKER.encode()
            if mutation == "extra_header":
                headers["x-tossinvest-account"] = MARKER
            if mutation == "bearer":
                del headers["authorization"]
            send(verb, target, headers=headers, body=body)

        connection.request = request
        return connection

    monkeypatch.setattr(checker._Replay, "_open_https", altered)
    monkeypatch.setattr(sys, "argv", [str(TOOL), "--broker", broker, "--environment", env, "--json"])
    assert checker.main() == 1
    output = capsys.readouterr()
    assert not output.err
    assert json.loads(output.out) == dict(mode="offline", broker=broker, environment=env,
                                          status="failed", category="contract", stage=stage,
                                          delivery="not_sent", code=reason)


def test_diagnostic_drops_messages_details_and_unrecognised_reasons():
    error = kt.AuthenticationError(MARKER, detail=MARKER, stage="quote",
                                   delivery=kt.DeliveryState.RESPONSE_RECEIVED)
    summary = diagnose(error)
    assert summary == Diagnostic("authentication", "quote", "response_received", None)
    with pytest.raises(FrozenInstanceError):
        summary.code = MARKER
    error.stage = error.delivery = MARKER
    assert MARKER not in repr(diagnose(error))
    assert diagnose(OSError(MARKER)) == Diagnostic("unexpected", "unknown", "unknown", None)


@pytest.mark.parametrize(("reason", "delivery"), [
    ("local_rate_limit", kt.DeliveryState.NOT_SENT),
    ("http_rate_limited", kt.DeliveryState.RESPONSE_RECEIVED),
])
def test_diagnostic_retains_stage_and_delivery(reason, delivery):
    error = kt.RateLimitExceeded(reason, stage="token", delivery=delivery, detail=MARKER)
    assert diagnose(error) == Diagnostic("throttled", "token", delivery.value, reason)


def test_korean_quickstart_examples_run_offline():
    import re

    guide = TOOL.parents[1] / "docs" / "usage" / "preflight.ko.md"
    examples = re.findall(r"```python\n(.*?)\n```", guide.read_text(encoding="utf-8"), re.S)
    assert len(examples) == 2
    for example in examples:
        exec(compile(example, str(guide), "exec"), {})
