"""Benchmark contracts. Timing values are never performance gates."""

import importlib.util
import json
import os
import subprocess
import sys
import tracemalloc
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "benchmark_market_data.py"
MARKER = "SYNTHETIC_PRIVATE_BENCHMARK_INPUT"


@pytest.fixture(scope="module")
def bench():
    spec = importlib.util.spec_from_file_location("benchmark_market_data", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_nearest_rank_excludes_warmup_and_separate_memory_call(bench, monkeypatch):
    ticks = iter(tick for elapsed in range(20, 0, -1) for tick in (0, elapsed))
    monkeypatch.setattr(bench, "perf_counter_ns", lambda: next(ticks))
    phases = []

    def call():
        phases.append(tracemalloc.is_tracing())
        return 1

    result = bench._measure(call, lambda value: value == 1, 20, 2)
    assert result["p50_ns"] == 10 and result["p95_ns"] == 19
    assert phases == [False] * 22 + [True]
    assert not tracemalloc.is_tracing()


def test_failed_operation_does_not_leave_tracing_enabled(bench):
    def call():
        if tracemalloc.is_tracing():
            raise ValueError("memory probe failed")
        return True

    with pytest.raises(ValueError, match="memory probe failed"):
        bench._measure(call, bool, 20, 1)
    assert not tracemalloc.is_tracing()


def test_invalid_result_aborts_measurement(bench):
    results = iter([True, False])
    with pytest.raises(ValueError, match="invalid sample"):
        bench._measure(lambda: next(results), bool, 20, 1)


@pytest.mark.parametrize(("samples", "warmup"), [
    (True, 1), (20, False), (19, 1), (10001, 1), (20, 0), (20, 1001),
])
def test_counts_are_bounded(bench, samples, warmup):
    with pytest.raises(ValueError):
        bench.run(samples, warmup)


def run_tool(*options):
    result = subprocess.run(
        [sys.executable, str(TOOL), *options], text=True, capture_output=True,
        env={**os.environ, "KTRADELINK_LS_APP_SECRET": MARKER}, timeout=60,
    )
    for forbidden in (MARKER, "SYNTHETIC_", "http://", "https://", "Bearer", "Traceback"):
        assert forbidden not in result.stdout + result.stderr
    return result


def test_arbitrary_input_is_not_an_option_or_diagnostic(bench):
    assert run_tool("--secret", MARKER).returncode == 2
    assert run_tool("--samples", MARKER).returncode == 2
    assert run_tool("--samples", "0").returncode == 2
    with pytest.raises(RuntimeError):
        bench._deny_sockets("socket.connect", ())


def test_cli_covers_six_shapes_or_fails_before_reporting():
    result = run_tool("--samples", "20", "--warmup", "1")
    if importlib.util.find_spec("_ktradelink_native") is None:
        assert result.returncode == 1 and result.stdout == ""
        assert "native module" in result.stderr
        return

    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["mode"] == "offline_synthetic" and report["schema"] == 1
    assert (report["samples"], report["warmup"]) == (20, 1)
    assert set(report["cache"]) == {"replace", "hit"}
    metrics = list(report["cache"].values())
    assert set(report["brokers"]) == {"kis", "kiwoom", "ls", "db", "toss", "meritz"}
    for broker, row in report["brokers"].items():
        assert row.pop("quote_bytes") > 0
        expected = {"decode", "sim_first", "sim_reuse"}
        if broker != "meritz":
            expected.add("token_build")
        assert set(row) == expected
        metrics.extend(row.values())
    for metric in metrics:
        assert set(metric) == {"p50_ns", "p95_ns", "python_peak_bytes"}
        assert all(type(value) is int and value >= 0 for value in metric.values())
        assert metric["p50_ns"] <= metric["p95_ns"]
