"""Measure synthetic local work only. No HTTP, broker authentication or real data."""

import argparse
import json
import subprocess
import sys
import tracemalloc
from collections.abc import Callable
from decimal import Decimal
from functools import partial
from pathlib import Path
from time import perf_counter_ns
from typing import TypeVar

import ktradelink as kt
from ktradelink import _native
from ktradelink._credential_runtime import (
    CredentialIdentity,
    CredentialPair,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
)
from ktradelink._https_transport import build_token_request
from ktradelink._simulator import BROKERS, Observation, QuoteSimulator, _quote_body
from ktradelink.models import Ticker

_SYMBOL = "005930"
_LIFETIME_MS = 1_000_000_000  # Long synthetic lease for stable cache-hit samples.
T = TypeVar("T")
_RUST_EXAMPLE = (Path(__file__).resolve().parents[1] / "target" / "release" / "examples"
                 / ("benchmark_ticker.exe" if sys.platform == "win32" else "benchmark_ticker"))


def _measure(
    operation: Callable[[], T], valid: Callable[[T], bool], samples: int, warmup: int,
) -> dict[str, int]:
    """Time individual operations. Validate results outside the measured region."""
    if tracemalloc.is_tracing():
        raise RuntimeError("benchmark requires tracing off at entry")
    for _ in range(warmup):
        if not valid(operation()):
            raise ValueError("invalid warmup result")
    durations = []
    for _ in range(samples):
        start = perf_counter_ns()
        result = operation()
        elapsed = perf_counter_ns() - start
        if not valid(result):
            raise ValueError("invalid sample")
        durations.append(elapsed)
        del result
    durations.sort()

    # Independent extra call. Keep the return value alive through the peak read.
    tracemalloc.start()
    try:
        result = operation()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    if not valid(result):
        raise ValueError("invalid memory sample")
    return {
        "p50_ns": durations[(50 * samples - 1) // 100],
        "p95_ns": durations[(95 * samples - 1) // 100],
        "python_peak_bytes": peak,
    }


def _cache_costs(samples: int, warmup: int) -> dict:
    identity = CredentialIdentity("kiwoom", "paper", "benchmark")
    provider = InMemoryCredentialProvider()
    snapshot = provider.put(identity, CredentialPair("SYNTHETIC_KEY", "SYNTHETIC_SECRET"))
    cache = InMemoryTokenCache(bound_elapsed=True)
    put = partial(cache.put, provider, snapshot, access_token="SYNTHETIC_LEASE",
                  now_ms=0, expires_at_ms=_LIFETIME_MS)
    get = partial(cache.get, provider, identity, now_ms=0, min_remaining_ms=60_000)
    put()
    replace = _measure(put, lambda lease: lease.snapshot is snapshot, samples, warmup)
    current = get()
    hit = _measure(get, lambda lease: lease is current, samples, warmup)
    return {"replace": replace, "hit": hit}


def _rust_decode(broker: str, payload: str, samples: int, warmup: int) -> dict[str, int]:
    """Time the same fixture inside the Rust process, excluding startup and IPC."""
    result = subprocess.run(
        [str(_RUST_EXAMPLE), broker, str(samples), str(warmup)],
        input=payload.encode("utf-8"), capture_output=True, check=True, timeout=30,
    )
    median, tail = map(int, result.stdout.split())
    if not 0 <= median <= tail:
        raise ValueError("invalid Rust percentiles")
    return {"p50_ns": median, "p95_ns": tail}


def _broker_costs(broker: str, samples: int, warmup: int, *, decoder_layers: bool,
                  ticker_costs: bool = False) -> dict:
    payload = _quote_body(broker, _SYMBOL)
    decode = partial(_native.decode_ticker_candidate, broker, _SYMBOL, "KRX", payload)
    reference = decode()
    if (type(reference) is not Ticker or reference.symbol != _SYMBOL
            or reference.broker != broker or reference.venue != "KRX"
            or reference.last != Decimal("71000")):
        raise ValueError("unexpected synthetic quote")

    costs: dict = {
        "quote_bytes": len(payload.encode("utf-8")),
        "decode": _measure(decode, lambda quote: quote == reference, samples, warmup),
    }
    if decoder_layers or ticker_costs:
        binding = partial(_native._load_native()._decode_ticker_candidate,
                          broker, _SYMBOL, "KRX", payload)
        costs["pyo3_decode"] = _measure(binding, lambda quote: quote == reference, samples, warmup)
    if ticker_costs:
        # The six fixed fixtures have one price and either zero volume or
        # no volume field. Keep input preparation outside both timers.
        last = Decimal("71000")
        args = (_SYMBOL, "KRX", broker, last)
        model = partial(Ticker, *args) if broker in ("db", "toss") else partial(Ticker, *args, volume=0)
        costs["ticker_model"] = _measure(model, lambda quote: quote == reference, samples, warmup)
        costs["decimal_last"] = _measure(
            partial(Decimal, "71000"), lambda price: price.compare_total(last) == 0, samples, warmup,
        )
        return costs

    def valid_read(result: Observation, *, issues: int) -> bool:
        return (result.outcome == "ok" and result.quote == reference
                and result.auth_attempts == issues and result.quote_attempts == 1)

    def first_read() -> Observation:
        return QuoteSimulator(broker, environment="live", lifetime_ms=_LIFETIME_MS).read()

    hot = QuoteSimulator(broker, environment="live", lifetime_ms=_LIFETIME_MS)
    if not valid_read(hot.read(), issues=1):
        raise ValueError("invalid priming read")

    costs["sim_first"] = _measure(first_read, partial(valid_read, issues=1), samples, warmup)
    costs["sim_reuse"] = _measure(hot.read, partial(valid_read, issues=0), samples, warmup)
    if decoder_layers:
        costs["rust_decode"] = _rust_decode(broker, payload, samples, warmup)
    identity = CredentialIdentity(broker, "live", "benchmark")
    provider = InMemoryCredentialProvider()
    provider.put(identity, CredentialPair(
        "SYNTHETIC_KEY", "SYNTHETIC_SECRET",
        meritz_mac_address="0" * 12 if broker == "meritz" else None,
    ))
    costs["token_build"] = _measure(
        partial(build_token_request, identity, provider),
        lambda req: req.purpose == "token" and req.source.broker == broker,
        samples, warmup,
    )
    return costs


def run(samples: int, warmup: int, *, decoder_layers: bool = False, ticker_costs: bool = False) -> dict:
    if (type(samples) is not int or not 20 <= samples <= 10_000
            or type(warmup) is not int or not 1 <= warmup <= 1_000):
        raise ValueError("samples must be 20–10000 and warmup 1–1000")
    if decoder_layers and ticker_costs:
        raise ValueError("choose one benchmark mode")
    report: dict = {
        "schema": 3 if ticker_costs else 2 if decoder_layers else 1,
        "mode": "offline_synthetic",
        "python": sys.version.split()[0],
        "implementation": sys.implementation.name,
        "platform": sys.platform,
        "sdk": kt.__version__,
        "core": _native.core_version(),
        "native_contract": _native._CONTRACT_VERSION,
        "samples": samples,
        "warmup": warmup,
    }
    if not ticker_costs:
        report["cache"] = _cache_costs(samples, warmup)
    report["brokers"] = {
        b: _broker_costs(b, samples, warmup, decoder_layers=decoder_layers, ticker_costs=ticker_costs)
        for b in BROKERS
    }
    return report


def _deny_sockets(event: str, args: object) -> None:
    if event.startswith("socket."):
        raise RuntimeError("socket access disabled")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Use --samples 20..10000, --warmup 1..1000 and at most one of "
                     "--decoder-layers or --ticker-costs.\n")


def main() -> int:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--samples", type=int, default=300)
    parser.add_argument("--warmup", type=int, default=10)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--decoder-layers", action="store_true",
                      help="Include the release Rust example and direct PyO3 timings.")
    mode.add_argument("--ticker-costs", action="store_true",
                      help="Measure Decimal, Ticker, PyO3 and wrapper calls separately.")
    args = parser.parse_args()
    if not 20 <= args.samples <= 10_000 or not 1 <= args.warmup <= 1_000:
        parser.error("invalid counts")
    try:
        results = run(args.samples, args.warmup, decoder_layers=args.decoder_layers,
                      ticker_costs=args.ticker_costs)
    except (FileNotFoundError, subprocess.SubprocessError):
        print("Build and verify the release benchmark_ticker example first.", file=sys.stderr)
        return 1
    except ImportError:
        print("Build the matching native module first.", file=sys.stderr)
        return 1
    except Exception:
        print("Offline benchmark failed. Check fixtures and disable tracing.", file=sys.stderr)
        return 1
    print(json.dumps(results, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.addaudithook(_deny_sockets)
    sys.exit(main())
