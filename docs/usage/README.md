# KTradeLink Usage Guide

> **Status: pre-alpha (offline / `documented_candidate`).** KTradeLink provides
> experimental ticker, listing, order-book and daily candle methods based on publisher
> documentation and tested against mocked HTTPS. Apart from a
> [small set of Kiwoom reads](../brokers/kiwoom-paper-reads-2026-12-22.md) and
> a few [Meritz live reads](../brokers/meritz-reads-2026-12-22.md#wider-live-quotes),
> gateways remain unverified. Network
> access is disabled by default. [Kiwoom](guide.ko.md#12-모의-계좌-잔고) and
> [Meritz live](guide.ko.md#16-메리츠-일봉과-실전-잔고) balance reads and
> [Kiwoom paper orders](guide.ko.md#14-모의-주문), [US ones](guide.ko.md#미국-모의-주문과-잔고) included, each need a separate opt-in,
> [Kiwoom live orders](guide.ko.md#17-키움-실전-잔고와-주문) one more. Kiwoom and Meritz also have
> [real-time trades and books](guide.ko.md#19-실시간-체결과-호가).

This page is the single entry point for using KTradeLink and finding every
usage guide in `docs/usage/`.

**[한국어 사용 가이드](guide.ko.md)** walks through installation, keys, quotes,
daily and minute candles, balance, orders, errors and known data limits with Kiwoom paper examples.

[한국어 설치·점검 가이드](preflight.ko.md) includes runnable examples for
`ktradelink.catalog.MarketCatalog` and `ktradelink.diagnostics.diagnose`.
For time limits across authentication and data reads see
[the deadline option](market-data-controls.md#one-budget-across-token-and-data-requests).

[6개사 공통 시세 예제](six-brokers.ko.md) covers local playback for all six
brokers and the distinction between replay and a broker paper account.
[통합 엔진 사용법](broker-engine.ko.md) covers environment-scoped clients,
typed reads and batch tickers. The [paper guide](paper-smoke.md) covers
enrollment and separate ticker or book checks for KIS and Kiwoom.
Use the [six-broker simulator](simulator.md) to reproduce failures and
the [benchmark](benchmarks.md) for local CPU and allocation measurements.
Rebuild the optional extension for native contract 7 before these checks.

[비동기 시세 조회](async-engine.ko.md) covers bounded asyncio reads.
[실시간 구독 상태 관리](streaming.ko.md) tracks intended and confirmed
topics offline. It is separate from [`stream`](guide.ko.md#19-실시간-체결과-호가), which connects.

## 1. Current capability overview

| Broker | Public `fetch_ticker` (KRX) | Offline quote / token wire | KRX `fetch_order_book` | KRX `fetch_ohlcv` | Symbol grammar (ADR 0016) |
| --- | --- | --- | --- | --- | --- |
| **KIS** | `documented_candidate` (`live`, `paper`) | Implemented | `documented_candidate` (`live`, `paper`) | — | 6 ASCII `[0-9A-Z]` |
| **Kiwoom REST** | `documented_candidate` (`live`, `paper`) | Implemented | `documented_candidate` (`live`, `paper`) | `documented_candidate` (adjusted daily, live and paper) | 6 ASCII `[0-9A-Z]` |
| **LS** | `documented_candidate` (`live` only) | Implemented (`live`) | `unsupported` (offline decoder only) | — | 6 ASCII digits (`[0-9]`) |
| **DB** | `documented_candidate` (`live` only, acks required) | Implemented (ADR 0015) | `documented_candidate` (live only, five ranks) | — | 6 ASCII `[0-9A-Z]` |
| **Toss** | `documented_candidate` (`live` only) | Implemented (ADR 0015) | — | — | 6 ASCII `[0-9A-Z]` |
| **Meritz** | `documented_candidate` (live only, explicit device) | [Implemented](../brokers/meritz-ticker-2026-12-19.md) | [`documented_candidate`](../brokers/meritz-reads-2026-12-22.md) (live only) | `documented_candidate` (adjusted daily, `extended` session, live only) | 6 ASCII `[0-9A-Z]` |

Toss and Kiwoom also offer [listings by board](market-data-controls.md). Kiwoom and Meritz have
[minute bars and trade lists](guide.ko.md#13-분봉과-종목-목록), and Kiwoom tick bars. Toss has explicit
BROKER_COMPOSITE books in live configurations only. A dash means
the corresponding KRX route is unavailable. Discovery returns 28 rows per
broker, two per method. Filter by both `method` and `environment`, including
when selecting ticker rows. Each client's `capabilities` contains the thirteen
rows for its environment.

```python
import ktradelink

for cap in ktradelink.capabilities("kis"):
    print(cap.method, cap.environment, cap.venue, cap.state, cap.reason)
```

## 2. Installation & offline verification

Python 3.11+ is required.

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check .
```

To run the market-data methods with the native Rust decoders, build the optional local
PyO3 extension (requires a Rust toolchain and `maturin`):

```bash
python -m pip install "maturin==1.16.0"
python -m maturin develop --locked --release --manifest-path bindings/python/Cargo.toml
python -m pytest -q tests bindings/python/tests
python tools/check_connection.py
```

## 3. Quick start: `fetch_ticker`

### Safe offline default (sends nothing)

```python
import ktradelink

creds = ktradelink.Credentials("SYNTHETIC_KEY", "SYNTHETIC_SECRET")
client = ktradelink.connect("ls", environment="live", credentials=creds)

try:
    client.fetch_ticker("005930")
except ktradelink.NetworkDisabled as err:
    print(err.reason, err.delivery)  # network_not_enabled DeliveryState.NOT_SENT
```

### Opting in to network calls (your own key, your own machine)

With key files in `~/.ktradelink/kiwoom-paper`, one call
[declares the broker](../decisions/0040-declared-broker.md):
`ktradelink.open_broker("kiwoom", "paper", account="1234")`. To pass keys yourself:

```python
from datetime import timedelta, timezone
import ktradelink

creds = ktradelink.Credentials("YOUR_APP_KEY", "YOUR_APP_SECRET")

# KIS requires an explicit kis_expiry_timezone (e.g., KST = UTC+9 if confirmed).
client = ktradelink.connect(
    "kis",
    environment="paper",        # "live" or "paper" (never defaulted)
    credentials=creds,          # connect() never reads env/files
    allow_network=True,         # explicit network opt-in
    accept_unverified=True,     # acknowledges documented_candidate state
    kis_expiry_timezone=timezone(timedelta(hours=9)),
)

with client:
    ticker = client.fetch_ticker("005930")  # venue="KRX", params=None
    print(ticker.symbol, ticker.last, ticker.volume)
```

### Error handling & safety rules

Every exception inherits from `ktradelink.KTradeLinkError` and exposes only
static library strings (`reason`, `stage`, `delivery`, optional `detail`):

- **Never retry blindly:** check `err.delivery` (`NOT_SENT`, `UNKNOWN`,
  `RESPONSE_RECEIVED`). `UNKNOWN` means the request may have reached the
  broker. KTradeLink never retries automatically.
- **Rate limits & token expiry (ADR 0017):** HTTP 429 and pinned KIS/Kiwoom
  body throttle codes raise `RateLimitExceeded`. HTTP 401 and pinned KIS/Kiwoom
  in-body token rejection codes raise `AuthenticationError` and drop that
  cached token so the *next* call requests a fresh one (still zero retry).
- **Credentials stay out of logs and Git:** `Credentials` redacts `repr`/`str`
  and refuses `copy`/`pickle`; closing the client (`with client:` or
  `client.close()`) drops in-memory references.

## 4. All usage guides in `docs/usage/`

### Public API & live/paper smoke
- [`public-fetch-ticker.md`](public-fetch-ticker.md) — Full guide to
  `ktradelink.connect()`, `Credentials`, `fetch_ticker()`, symbol rules,
  thread safety and error taxonomy.
- [`public-fetch-order-book.md`](public-fetch-order-book.md) — KRX and explicit
  composite order books, per-side limits and response restrictions.
- [`market-data-controls.md`](market-data-controls.md) — Active listings, token
  reuse, request intervals and private daily observations.
- [`public-fetch-ohlcv.md`](public-fetch-ohlcv.md) — Kiwoom adjusted daily
  candles, required date bounds and missing-day errors.
- [`live-smoke-ls.md`](live-smoke-ls.md) — Opt-in local smoke check for the LS
  gateway using `tools/live_smoke_ls.py` (never run in CI).

### Core models & native Rust foundation
- [`value-models.md`](value-models.md) — Immutable, typed `Ticker`, `Candle`
  and `OrderBook` value objects (Decimal prices, provenance, validation).
- [`rust-core-foundation.md`](rust-core-foundation.md) — Building and testing
  the pure Rust core (`ktradelink-core`) and PyO3 binding (`ktradelink-native`).

### Private offline developer modules
- [`offline-daily-candles.md`](offline-daily-candles.md) — Synthetic daily
  pages for Kiwoom, LS and DB, with request bounds and date checks.
- [`offline-six-broker-ticker-decoders.md`](offline-six-broker-ticker-decoders.md)
  — Six-broker current-price Rust decoder candidates (offline fixtures only).
- [`offline-order-book-decoders.md`](offline-order-book-decoders.md) —
  KIS/Kiwoom/LS offline 10-level order-book decoder candidates and plans.
- [`offline-six-broker-request-plans.md`](offline-six-broker-request-plans.md)
  — Six-broker quote request templates and authentication requirements.
- [`offline-auth-transport.md`](offline-auth-transport.md) — Offline fake
  session and auth/transport contract rehearsal.
- [`private-credential-https-foundation.md`](private-credential-https-foundation.md)
  — In-memory credential provider, token cache, single-flight token sends and
  opt-in `HttpsTransport`.

## 5. Architecture, evidence & collaboration docs

- **Architecture Decision Records:** [`docs/decisions/`](../decisions/)
  (ADR 0001–0055)
- **Six-broker publisher evidence ledgers:** [`docs/brokers/README.md`](../brokers/README.md)
- **Market-data specification draft:** [`docs/specifications/market-data-v0.1-draft.md`](../specifications/market-data-v0.1-draft.md)
- **Releases:** [changelog](../../CHANGELOG.md) and [how to publish](../contributing/release.md)
- **Contribution & safety rules:** [`AGENTS.md`](../../AGENTS.md) and [`CONTRIBUTING.md`](../../CONTRIBUTING.md)
