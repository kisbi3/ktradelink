"""Measure repeated, synthetic variable-depth books. No socket, credential or order."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from functools import partial
from http.client import HTTPResponse
from io import BytesIO
from pathlib import Path
from threading import Barrier
from time import perf_counter_ns
from types import SimpleNamespace

from ktradelink._http_body import read_bounded_body
from ktradelink._native import decode_order_book_candidate
from ktradelink.models import OrderBook, OrderBookLevel

if __package__:
    from .benchmark_market_data import _deny_sockets, _measure
else:
    from benchmark_market_data import _deny_sockets, _measure

_RUST = (Path(__file__).resolve().parents[1] / "target" / "release" / "examples"
         / ("benchmark_book.exe" if sys.platform == "win32" else "benchmark_book"))
_SCOPE = "Toss domestic KRX + NXT price-aggregated book"


def fixture(depth: int, padding: int):
    if type(depth) is not int or not 1 <= depth <= 10 or type(padding) is not int or not 0 <= padding <= 4096:
        raise ValueError("invalid fixture bounds")

    def levels(direction):
        return [{"price": str(70000 + direction * (i + 1)), "volume": str(i)} for i in range(depth)]

    row = dict(currency="KRW", symbol="005930", bids=levels(-1), asks=levels(1))
    payload = json.dumps({"result": row}, separators=(",", ":")) + " " * padding
    return row, payload


def construct(row):
    def side(name):
        return tuple(OrderBookLevel(Decimal(v["price"]), int(v["volume"])) for v in row[name])

    return OrderBook("005930", "BROKER_COMPOSITE", "toss", side("bids"), side("asks"),
                     scope_description=_SCOPE)


def receive(frame: bytes) -> bytes:
    with HTTPResponse(SimpleNamespace(makefile=lambda mode: BytesIO(frame))) as response:
        response.begin()
        return read_bounded_body(response, 8192)


def throughput(decode, expected, events, workers):
    # Same aggregate event count. Open the gate only after every worker is ready.
    gate = Barrier(workers, timeout=10)

    def consume(count):
        gate.wait()
        start = perf_counter_ns()
        for _ in range(count):
            book = decode()
        end = perf_counter_ns()
        if book != expected:
            raise ValueError("incorrect final book")
        return start, end

    with ThreadPoolExecutor(max_workers=workers) as pool:
        intervals = list(pool.map(consume, [events // workers] * workers))
    elapsed = max(end for _, end in intervals) - min(start for start, _ in intervals)
    return round(events * 1_000_000_000 / elapsed)


def run(depth: int, padding: int, events: int):
    if type(events) is not int or not 20 <= events <= 10000 or events % 2:
        raise ValueError("expected an even count from 20 through 10000")
    row, payload = fixture(depth, padding)
    raw = payload.encode("ascii")
    frame = f"HTTP/1.1 200 OK\r\nContent-Length: {len(raw)}\r\n\r\n".encode() + raw
    expected = construct(row)
    decode = partial(decode_order_book_candidate, "toss", "005930", "BROKER_COMPOSITE", payload)
    if decode() != expected:
        raise ValueError("native book differs from constructed levels")
    result = subprocess.run([str(_RUST), str(depth), str(events)], input=raw, capture_output=True,
                            check=True, timeout=30)
    median, tail = map(int, result.stdout.split())
    if not 0 <= median <= tail:
        raise ValueError("invalid Rust timing")
    return {
        "depth": depth, "bytes": len(raw), "events": events, "padding": padding,
        "rust_decode": {"p50_ns": median, "p95_ns": tail},
        "python_models": _measure(partial(construct, row), lambda b: b == expected, events, 10),
        "mock_http": _measure(partial(receive, frame), lambda b: b == raw, events, 10),
        "native_to_python": _measure(decode, lambda b: b == expected, events, 10),
        "events_per_second": {str(n): throughput(decode, expected, events, n) for n in (1, 2)},
    }


if __name__ == "__main__":
    sys.addaudithook(_deny_sockets)
    if len(sys.argv) != 1:
        raise SystemExit("No arguments accepted")
    for events in (200, 2000):
        for depth in (1, 5, 10):
            for padding in (0, 4096):
                print(json.dumps(run(depth, padding, events)))
