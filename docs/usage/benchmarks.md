# Offline market-data benchmark

Run this developer tool to compare local processing costs across revisions.
It uses fixed synthetic data and in-memory providers. It requires no broker
credentials, reads no account data and sends no requests. The CLI also rejects
Python socket audit events. There is no network mode.

## Reproduce a run

Use a clean checkout, an activated virtual environment and the Rust toolchain.
Build the SDK and the release extension from the same revision. Dependency
installation and compilation are separate from the benchmark.

### Compare the decoder, binding and wrapper

For a paired run, complete the Python and native installation below, then
build the Rust example in Cargo's default target directory. Use a trusted
checkout and rebuild both binaries at the same revision.

```bash
cargo build --locked --release -p ktradelink-decoders --example benchmark_ticker
python tools/benchmark_market_data.py --decoder-layers --samples 1000 --warmup 50
```

This opt-in mode emits schema 2. The default command retains schema 1.
Each broker uses the same UTF-8 fixture at all three layers. Both processes
check the broker, symbol, venue and last price outside the timed region.

| Metric | Timed work |
| --- | --- |
| `rust_decode` | Parse broker and venue, decode and construct the Rust ticker. The example reads one synthetic fixture from stdin before starting its clock. |
| `pyo3_decode` | Call the preloaded extension directly, including argument conversion, decoding and construction of the typed Python model and decimals. |
| `decode` | Call through the Python wrapper, including native module lookup, version and output checks. |

Rust uses `Instant` and reports the same nearest-rank percentiles. Startup,
stdin and stdout are outside the timers. Only the Python layers include a
Python allocation probe. Differences include separate build, clock, dispatch
and allocation costs. Subtracting medians cannot isolate a pure FFI cost.

### Measure Python ticker construction

After installing the SDK and release extension, run
`python tools/benchmark_market_data.py --ticker-costs --samples 3000 --warmup 200`.
This mode uses schema 3 and needs no standalone Rust executable. Choose either
`--ticker-costs` or `--decoder-layers` per invocation.

| Metric | Timed call |
| --- | --- |
| `decimal_last` | Construct one Decimal from the fixed last-price text. The result check includes its exponent. |
| `ticker_model` | Construct and validate the existing Python Ticker with a prepared Decimal. Include zero volume for KIS, Kiwoom, LS and Meritz. Leave volume absent for DB and Toss. |
| `pyo3_decode` | Decode the corresponding synthetic JSON through the preloaded extension. |
| `decode` | Decode the same input through the wrapper. |

The first two calls use prebound Python arguments. Each runs independently
of the other timers. These are controls for the cost of constructing values
in Python. They do not measure individual steps inside the Rust call.
The report omits token, cache and simulator measurements.

### Install and run the default workload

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
| `brokers.<name>.token_build` | Construct a [token request](../brokers/six-broker-quote-request-auth.md) using synthetic credentials. All six builders use synthetic inputs, including the explicit Meritz device field. |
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

## Local baseline on 2026-12-19 KST

Measured [82bc317](https://github.com/kisbi3/ktradelink/commit/82bc31735e6daa314cfb5932859e64bec4b43a56)
on a shared x86-64 Linux worker reporting AMD EPYC 9V74, CPython 3.12.16,
rustc 1.99.1, release build, native contract 6. Three fresh processes used
300 samples and 10 warmups each. Each column shows the median of the three
per-process statistics, in microseconds. Fixtures and work differ by broker.

| Synthetic input | Decode p50 | Decode p95 | First simulated read p50 | Reused lease p50 | Token request build p50 |
| --- | ---: | ---: | ---: | ---: | ---: |
| KIS | 8.15 | 8.83 | 41.82 | 33.38 | 12.35 |
| Kiwoom | 8.32 | 9.78 | 50.16 | 39.70 | 12.38 |
| LS | 8.19 | 12.23 | 52.12 | 41.27 | 16.37 |
| DB | 7.96 | 8.75 | 51.50 | 40.89 | 16.32 |
| Toss | 8.07 | 8.78 | 42.33 | 33.40 | 14.69 |
| Meritz | 8.36 | 8.73 | 42.20 | 33.78 | unavailable |

Meritz had no enabled token builder at this historical revision. Current runs include it.
The separate synthetic cache measured 1.061 µs for a hit and 2.203 µs for
replacement at p50. These are local processing times with no broker IO.
Scheduling noise is visible in the tails. Use this as a reproducibility
example only. There is no release threshold or before/after speedup claim.

## Paired ticker measurements on Windows

Measured [96c734e](https://github.com/kisbi3/ktradelink/commit/96c734ea692665e7ed0cc6ac6120a5dad5833daf)
on Windows x86-64, AMD Ryzen 5 9600X, CPython 3.12.10, rustc 1.90.0,
release profile and native contract 6. The local compiler differs from
the CI pin. Seven fresh Python processes each used `--decoder-layers
--samples 3000 --warmup 200`. Times are in microseconds. Each column
reports the median of the seven corresponding process statistics.

| Broker | Bytes | Rust p50 | Rust p95 | PyO3 p50 | PyO3 p95 | Wrapper p50 | Wrapper p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| KIS | 85 | 0.6 | 0.8 | 5.2 | 6.8 | 5.6 | 5.8 |
| Kiwoom | 68 | 0.5 | 0.6 | 5.2 | 5.3 | 5.6 | 5.7 |
| LS | 79 | 0.6 | 0.7 | 5.1 | 7.1 | 5.5 | 5.6 |
| DB | 41 | 0.4 | 0.7 | 4.9 | 5.1 | 5.4 | 6.7 |
| Toss | 69 | 0.5 | 0.8 | 5.1 | 7.6 | 5.5 | 6.0 |
| Meritz | 82 | 0.6 | 0.8 | 5.2 | 8.0 | 5.6 | 5.9 |

The direct extension call already accounts for most of the Python path's
median time. Profile Python model and Decimal construction before changing
the parser. The p95 measurements come from separate loops and show visible
scheduling noise. They cannot be added or interpreted as nested timings.
The Linux baseline above uses a different CPU, compiler and SDK revision.

## Ticker argument conversion on Windows

The binding now passes the four required Ticker arguments directly. It
passes optional values only when present, including zero, and lets the
Python model create its own empty metadata mapping. Rust decoding and
Python validation are unchanged.

Compared the [baseline binding](https://github.com/kisbi3/ktradelink/commit/a935effc6b2e0bb21318d91e8739797212300a80)
and [updated binding](https://github.com/kisbi3/ktradelink/commit/61fbb3420f660434f1225902d00a73d321d822e5)
using the same schema 3 harness, contract 6, Windows x86-64, AMD Ryzen 5
9600X, CPython 3.12.10 and rustc 1.90.0 release builds. The baseline wheel
was built at [main](https://github.com/kisbi3/ktradelink/commit/a72c3a7e365937eb01296645b7aad92ad47532e7)
with identical native sources. Eight pairs of fresh processes alternated
which build ran first. Each used 3,000 samples and 200 warmups per metric.
All times are medians of the eight process p50 values, in microseconds.
The two construction controls use the updated run.

| Fixture | Decimal | Ticker | PyO3 before | PyO3 after | Wrapper before | Wrapper after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| KIS | 0.10 | 2.60 | 5.10 | 4.15 | 5.55 | 4.60 |
| Kiwoom | 0.10 | 2.70 | 5.10 | 4.10 | 5.50 | 4.60 |
| LS | 0.10 | 2.50 | 5.00 | 4.10 | 5.50 | 4.60 |
| DB | 0.10 | 2.40 | 4.90 | 3.75 | 5.30 | 4.20 |
| Toss | 0.10 | 2.50 | 5.10 | 4.00 | 5.50 | 4.40 |
| Meritz | 0.10 | 2.65 | 5.20 | 4.20 | 5.60 | 4.70 |

The wrapper p50 fell in all 48 paired comparisons. The direct extension
p50 fell in 46 of 48. The fixtures contain one price each. Payloads with
more fields can benefit less. Individual p95 values varied between runs
and the Decimal samples are close to timer resolution. These measurements
exclude transport and broker latency and impose no CI timing thresholds.
