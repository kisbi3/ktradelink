"""Run the offline simulator in its own Python process, with and without native."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "simulate_quotes.py"
MARKER = "SYNTHETIC_INPUT_NEVER_ECHO"


def run_tool(*args, expected=0):
    result = subprocess.run(
        [sys.executable, str(TOOL), "--json", *args], text=True, capture_output=True, timeout=30,
        env={**os.environ, "KTRADELINK_LS_APP_KEY": MARKER, "KTRADELINK_LS_APP_SECRET": MARKER},
    )
    for private in (MARKER, "005930", "71000", "https://", "Bearer", "stck_prpr", "Traceback"):
        assert private not in result.stdout + result.stderr
    assert result.returncode == expected
    return [json.loads(line) for line in result.stdout.splitlines()]


def test_matrix_is_deterministic_and_checks_native_installation():
    expected = 1 if importlib.util.find_spec("_ktradelink_native") is None else 0
    rows = run_tool("--scenario", "all", expected=expected)
    assert rows == run_tool("--scenario", "all", expected=expected)
    assert len(rows) == len({(row["broker"], row["scenario"]) for row in rows}) == 66
    for row in rows:
        assert row["mode"] == "offline" and row["template"] == "live"
        if expected and row["scenario"] in ("reuse", "malformed", "unauthorized"):
            assert row["status"] == "failed" and row["outcomes"] == "native_decoder_unavailable"
        else:
            assert row["status"] == "pass"
        if row["scenario"] == "quote-timeout":
            assert row["elapsed_ms"] == 5000
            assert row["stages"] == "quote" and row["delivery"] == "may_have_been_sent"
        if row["scenario"] == "reuse" and not expected:
            assert row["auth_attempts"] == 2 and row["quote_attempts"] == 3


def test_only_explicit_paper_templates_are_simulated():
    rows = run_tool("--template", "paper", "--scenario", "throttled")
    assert len(rows) == 6
    for row in rows:
        assert row["template"] == "paper"
        if row["broker"] in ("kis", "kiwoom"):
            assert row["outcomes"] == "http_rate_limited" and row["status"] == "pass"
        else:
            assert row["status"] == "blocked" and "quote_attempts" not in row
    blocked, = run_tool("--broker", "meritz", "--template", "paper", expected=2)
    assert blocked["status"] == "blocked"


@pytest.mark.parametrize("flag", ["--broker", "--token", "--live", "--scenario"])
def test_bad_arguments_are_not_reflected(flag):
    assert run_tool(flag, MARKER, expected=2) == []
