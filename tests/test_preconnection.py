"""The CLI is run in its own process, with no broker access."""

import importlib.util
import json
import os
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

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


def test_forbid_socket_access():
    spec = importlib.util.spec_from_file_location("check_connection", TOOL)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    for event in ("socket.__new__", "socket.getaddrinfo", "socket.connect"):
        with pytest.raises(RuntimeError):
            tool._deny_sockets(event, (MARKER,))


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
