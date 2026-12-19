# Offline market-data benchmark

Run this developer tool to compare local processing costs across revisions.
It uses fixed synthetic data and in-memory providers. It requires no broker
credentials, reads no account data and sends no requests. The CLI also rejects
Python socket audit events. There is no network mode.

## Reproduce a run

Use a clean checkout, an activated virtual environment and the Rust toolchain.
Build the SDK and the release extension from the same revision. Dependency
installation and compilation are separate from the benchmark.

```bash
git rev-parse HEAD
rustc --version
python -m pip install -e ".[dev]" "maturin==1.16.0"
python -m maturin develop --locked --release --manifest-path bindings/python/Cargo.toml
python -m pytest -q tests/test_market_data_benchmark.py
python tools/benchmark_market_data.py --samples 300 --warmup 10
```

The defaults above apply to each operation. Choose 20–10,000 samples and
1–1,000 warmups. Save stdout as JSON alongside the Git SHA, compiler version,
build profile and machine details. The report includes Python, platform, SDK,
core and native contract versions. For comparisons run at least three fresh
processes per revision on the same idle machine with matching settings. Check
the fixture sizes and implementation changes before interpreting differences.
A missing or incompatible extension or a failed result check aborts the run
without emitting partial JSON.

## Work measured

Each broker uses one small, fixed happy-path [ticker fixture](../brokers/six-broker-ticker-decoders.md)
for `005930` in the caller's KRX context with a synthetic last price of 71,000.
`quote_bytes` gives its UTF-8 length. The simulator and token request builders
use `live` as a local request-plan label. No environment is contacted.

| JSON field | One measured operation |
| --- | --- |
| `brokers.<name>.decode` | Decode a prebuilt JSON string via the private Python wrapper, Rust decoder and PyO3 binding into a Python `Ticker`. |
| `brokers.<name>.sim_first` | Construct a fresh simulator and request plan, issue one fake lease and read one generated quote. |
| `brokers.<name>.sim_reuse` | Read one generated quote from a primed simulator with a valid fake lease. |
| `brokers.<name>.token_build` | Construct a [token request](../brokers/six-broker-quote-request-auth.md) using synthetic credentials. Meritz has no enabled builder and omits this field. |
| `cache.replace` | Replace a long-lived synthetic lease for one fixed Kiwoom paper identity in `InMemoryTokenCache` with elapsed-time checks enabled. |
| `cache.hit` | Look up the same valid lease with a minimum remaining lifetime of 60 seconds. |

The six simulator scenarios use a separate fake provider. They include response
generation, virtual clock bookkeeping and decoding. The virtual delays never
sleep. Since simulator construction is included in the first read, subtracting
the two timings cannot isolate authentication cost. Token construction excludes
sending, response parsing and issuance. The cache cases cover one key without
contention, refresh or expiry.

## Read the measurements

- `p50_ns` and `p95_ns` use nearest ranks, rounding the percentile times the
  sample count up to a one-based index in the sorted observations. Each
  observation is a single elapsed call measured with `perf_counter_ns()`.
  Warmup, result checks, sorting and JSON formatting are outside the timed
  region. Timer overhead, Python call overhead, GC and scheduling noise remain.
- `python_peak_bytes` is the peak observed by `tracemalloc` during one extra
  untimed call with its result still alive. Tracing starts after timing and
  stops before validation. This excludes pre-existing allocations and does
  not capture total process memory or Rust heap usage. A single peak cannot
  establish retained memory or leaks. Disable pre-existing tracing before use.

These figures characterize local code paths only. They cannot establish
broker latency, availability, throughput limits, quote provenance or paper
or live account support. Tests check workloads and report structure without
imposing performance thresholds.
