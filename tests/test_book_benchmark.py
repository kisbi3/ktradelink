"""Only synthetic HTTP frames and variable-depth in-memory snapshots."""

import json
from types import SimpleNamespace

import pytest

from tools import benchmark_order_book as bench


@pytest.mark.parametrize("depth", [1, 5, 10])
def test_padding_preserves_values_and_zero(depth):
    row, compact = bench.fixture(depth, 0)
    _, padded = bench.fixture(depth, 4096)
    assert json.loads(padded) == json.loads(compact) == {"result": row}
    assert len(padded) == len(compact) + 4096
    book = bench.construct(row)
    assert book.bids[0].quantity == book.asks[0].quantity == 0
    assert len(book.bids) == len(book.asks) == depth
    assert book.bids[-1].price == 70000 - depth
    assert book.asks[-1].price == 70000 + depth


@pytest.mark.parametrize("args", [(0, 0, 20), (11, 0, 20), (1, 4097, 20),
                                  (True, 0, 20), (1, 0, 21), (1, 0, 10002)])
def test_invalid_workload_rejected_before_native(args):
    with pytest.raises(ValueError):
        bench.run(*args)


def test_frame_must_be_complete():
    with pytest.raises(ValueError):
        bench.receive(b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n{}")


def test_all_layers_use_identical_bytes(monkeypatch):
    raw = bench.fixture(5, 128)[1]

    def rust(args, **options):
        assert args[-2:] == ["5", "20"] and options["input"] == raw.encode()
        return SimpleNamespace(stdout=b"10 12")

    def decode(broker, symbol, venue, payload):
        assert (broker, symbol, venue, payload) == ("toss", "005930", "BROKER_COMPOSITE", raw)
        return bench.construct(json.loads(payload)["result"])

    monkeypatch.setattr(bench.subprocess, "run", rust)
    monkeypatch.setattr(bench, "decode_order_book_candidate", decode)
    report = bench.run(5, 128, 20)
    for layer in ("rust_decode", "native_to_python", "mock_http", "python_models"):
        assert 0 <= report[layer]["p50_ns"] <= report[layer]["p95_ns"]
    assert set(report["events_per_second"]) == {"1", "2"}
