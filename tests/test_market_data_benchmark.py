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
    assert spec is not None and spec.loader is not None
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
    for row in report["brokers"].values():
        assert row.pop("quote_bytes") > 0
        expected = {"decode", "sim_first", "sim_reuse", "token_build"}
        assert set(row) == expected
        metrics.extend(row.values())
    for metric in metrics:
        assert set(metric) == {"p50_ns", "p95_ns", "python_peak_bytes"}
        assert all(type(value) is int and value >= 0 for value in metric.values())
        assert metric["p50_ns"] <= metric["p95_ns"]


@pytest.mark.parametrize("output", [b"1", b"2 1", b"-1 4", b"1 2 3", b"not times"])
def test_rust_measurement_rejects_unusable_output(bench, monkeypatch, output):
    def fake_run(command, **kwargs):
        assert command == [str(bench._RUST_EXAMPLE), "kis", "20", "2"]
        assert kwargs["input"] == b"fixture"
        return subprocess.CompletedProcess(command, 0, stdout=output)

    monkeypatch.setattr(bench.subprocess, "run", fake_run)
    with pytest.raises(ValueError):
        bench._rust_decode("kis", "fixture", 20, 2)


def test_optional_layers_require_both_builds_or_emit_no_report(bench):
    result = run_tool("--decoder-layers", "--samples", "20", "--warmup", "1")
    if (not bench._RUST_EXAMPLE.is_file()
            or importlib.util.find_spec("_ktradelink_native") is None):
        assert result.returncode == 1 and not result.stdout
        return
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["schema"] == 2 and set(report["brokers"]) == set(bench.BROKERS)
    for broker, row in report["brokers"].items():
        assert row["quote_bytes"] == len(bench._quote_body(broker, "005930").encode())
        for layer in ("rust_decode", "pyo3_decode", "decode"):
            assert 0 <= row[layer]["p50_ns"] <= row[layer]["p95_ns"]
        assert "python_peak_bytes" not in row["rust_decode"]


def test_ticker_costs_exclude_rust_process_and_simulated_sessions(bench, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("ticker costs require only the installed extension")

    with pytest.raises(ValueError, match="one benchmark mode"):
        bench.run(20, 1, decoder_layers=True, ticker_costs=True)
    assert run_tool("--decoder-layers", "--ticker-costs").returncode == 2
    result = run_tool("--ticker-costs", "--samples", "20", "--warmup", "1")
    if importlib.util.find_spec("_ktradelink_native") is None:
        assert result.returncode == 1 and not result.stdout
        assert "native module" in result.stderr
        return
    assert result.returncode == 0, result.stderr
    monkeypatch.setattr(bench, "_cache_costs", unexpected)
    monkeypatch.setattr(bench, "_rust_decode", unexpected)
    monkeypatch.setattr(bench, "QuoteSimulator", unexpected)
    for report in (json.loads(result.stdout), bench.run(20, 1, ticker_costs=True)):
        assert report["schema"] == 3 and report["mode"] == "offline_synthetic"
        assert "cache" not in report and set(report["brokers"]) == set(bench.BROKERS)
        for broker, row in report["brokers"].items():
            assert row.pop("quote_bytes") == len(bench._quote_body(broker, "005930").encode())
            assert set(row) == {"decimal_last", "ticker_model", "pyo3_decode", "decode"}
            for metric in row.values():
                assert 0 <= metric["p50_ns"] <= metric["p95_ns"]
                assert metric["python_peak_bytes"] >= 0
