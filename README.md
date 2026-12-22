# KTradeLink

**One API. Every Korean Broker.**

KTradeLink is an open-source, Python-native project to provide one consistent
interface to the Open APIs of Korean securities brokers. It takes inspiration
from the [CCXT](https://github.com/ccxt/ccxt) unified API approach.

> **Pre-alpha.** Five experimental market-data methods are available through
> `ktradelink.connect(...)`. [`fetch_ticker`](docs/usage/public-fetch-ticker.md)
> covers KIS, Kiwoom, LS, DB, Toss and Meritz. [`fetch_order_book`](docs/usage/public-fetch-order-book.md)
> covers KIS, Kiwoom, DB and Meritz on KRX, plus explicit Toss composite books.
> [`load_markets`](docs/usage/market-data-controls.md) provides Toss and Kiwoom
> listings by board. [`fetch_ohlcv`](docs/usage/public-fetch-ohlcv.md)
> covers bounded adjusted daily candles for Kiwoom and Meritz, and
> [`fetch_minute_ohlcv`](docs/usage/guide.ko.md#13-분봉과-종목-목록) its minute bars. All five are
> `documented_candidate` and tested with mocked HTTPS. The only gateway
> evidence is a [small set of Kiwoom paper reads](docs/brokers/kiwoom-paper-reads-2026-12-22.md)
> and a few [Meritz live reads](docs/brokers/meritz-reads-2026-12-22.md#wider-live-quotes).
> Everything else remains unverified. Network access is
> off by default. [`open_broker`](docs/decisions/0040-declared-broker.md) declares a broker and
> an environment once and turns it on for that client. Separate opt-ins enable reading a
> [Kiwoom account](docs/decisions/0034-kiwoom-paper-account-reads.md), sending it
> [paper orders](docs/decisions/0035-kiwoom-paper-orders.md) or, with one more,
> [live orders](docs/decisions/0041-kiwoom-live-account-and-orders.md), and reading a
> [Meritz live account](docs/decisions/0038-meritz-daily-and-account-reads.md). Orders are
> tested with mocked HTTPS only. No live order has been sent. No streaming operations exist.
> Before any paper access, rebuild the extension for native contract 7.
> Run the [offline checks](docs/usage/paper-smoke.md) or the
> [six-broker simulator](docs/usage/simulator.md) without keys.

> **[처음이라면: 한국어 사용 가이드](docs/usage/guide.ko.md)** · [통합 엔진 사용법](docs/usage/broker-engine.ko.md) · [모의투자 신청과 시세 조회](docs/usage/paper-smoke.md) · [연결 전 진단과 성능 측정](docs/usage/prepaper.ko.md) · [Usage hub](docs/usage/README.md)

Use `from ktradelink.engine import BrokerEngine` for multiple brokers in one
explicit environment. Each broker has its own session and opt-in. An explicit
ticker batch preserves broker identity and reports failures separately.

## First offline check

[6개사 로컬 시세 재생 가이드](docs/usage/six-brokers.ko.md) shows how to use
`ktradelink.simulation.connect` with a synthetic ticker or typed local frames.
The simulation client takes no credentials and cannot send requests.

[한국어 설치·점검 가이드](docs/usage/preflight.ko.md) · [증권사 접속 전 SDK 검증 계획](docs/roadmap/offline-verification.ko.md) · [API guide](docs/usage/README.md)

From a checkout with the matching [native module](docs/usage/rust-core-foundation.md)
installed, run `python tools/check_connection.py`. It exercises eight synthetic
ticker routes and checks four blocked configurations. No keys are needed.
Use `--broker kiwoom --environment paper --json` for one offline result.
The tool cannot contact a gateway.

See [local symbol lookup](docs/usage/preflight.ko.md#종목-검색),
[diagnostics](docs/usage/preflight.ko.md#api와-오류-확인) and
[optional read deadlines](docs/usage/market-data-controls.md#one-budget-across-token-and-data-requests).

## Mission

Users should be able to change broker adapters without rewriting their
application's market-data and account workflows, provided that the capability
is actually supported by both brokers.

The first intended integrations are **Korea Investment & Securities (KIS)** and
**Kiwoom Securities**. Additional brokers, real-time data, and trading APIs are
planned but not promised for a particular release.

## Principles

- **Unified, not misleading:** expose common semantics; never silently emulate
  an unsupported broker capability.
- **Native escape hatch:** retain a documented route to broker-specific features.
- **Safe by default:** do not place real orders implicitly; keep credentials out
  of logs, source control, and LLM review materials.
- **Evidence-driven:** map each broker adapter to official API documentation and
  contract tests; mark undocumented assumptions explicitly.
- **Traceability:** make small, meaningful, tested commits and preserve their
  history through non-squash pull-request merges.

## Scope

**Near term:** Python package foundation, unified domestic-equity market-data
specification, KIS and Kiwoom adapters with tests.

**Later:** live accounts, paper-trading-verified order workflows, WebSocket event
streams, additional brokers, and other asset classes.

**Not in scope for the core library:** strategy hosting, portfolio management
UI, backtesting engine, centralized brokerage credentials, or custody.

## Architecture

KTradeLink separates Python request/auth/transport orchestration from strict
Rust decoding and a pure-Rust domain core (`#![forbid(unsafe_code)]`). The Rust
and PyO3 layers have no network, credential, or token access.

```mermaid
flowchart TB
    User["Caller: ktradelink.connect(...).fetch_ticker('005930')"]

    subgraph PY["Python orchestration layer (src/ktradelink)"]
        direction TB
        Pub["Public client (_public_client.py, errors.py)"]
        Plan["Request planners (_request_plan, _order_book_plan, _daily_history)"]
        Auth["In-memory credentials & token cache (_credential_runtime, _token_codec)"]
        Http["HTTPS transport (_https_transport.py: TLS required, zero retries)"]
        Err["Body error classifier (_error_codes.py: ADR 0017)"]
        Native["Native loader (_native.py: CONTRACT_VERSION = 7)"]
        Models["Public immutable models (Ticker, OrderBook, Candle, Market)"]
    end

    Broker["Broker REST gateways (KIS, Kiwoom, LS, DB, Toss, Meritz)"]

    subgraph PYO3["PyO3 bridge (bindings/python)"]
        Bridge["_ktradelink_native extension"]
    end

    subgraph RSDEC["Rust decoders (crates/ktradelink-decoders)"]
        Dec["Strict JSON decoders (lib.rs ticker, order_book.rs, candle.rs)"]
    end

    subgraph RSCORE["Pure Rust core (crates/ktradelink-core)"]
        Core["Domain invariants (Price, Venue, CoreTicker, CoreOrderBook, CoreCandle)"]
    end

    User --> Pub
    Pub -->|"1. Validate args & build plan"| Plan
    Pub -->|"2. Check or save token"| Auth
    Plan --> Http
    Auth --> Http
    Http <-->|"3. Single HTTPS send (opt-in only)"| Broker
    Http -->|"4. Root status & body error check"| Err
    Err -->|"5. Valid JSON payload"| Native
    Native --> Bridge
    Bridge --> Dec
    Dec --> Core
    Core -->|"6. Validated values"| Bridge
    Bridge -->|"7. Ticker, OrderBook or typed tuple"| Models
    Models --> User
```

## Development installation

Python 3.11 or newer is required.

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check .
```

These commands run the Python checks. Native tests require the matching extension. Production and live-account use is **not supported**.

## Collaboration

GitHub is the source of truth. ChatGPT and Claude Code implement changes on
separate topic branches and independently review each other's pull requests
at a fixed commit SHA; Gemini Web review is paused. The human maintainer
approves merges. See [AGENTS.md](AGENTS.md) and
[CONTRIBUTING.md](CONTRIBUTING.md).

## Safety and licensing

KTradeLink is software infrastructure, not investment advice. Future users are
responsible for complying with broker API contracts, exchange market-data terms,
and applicable regulations. No broker credentials should appear in public
issues or pull requests.

MIT licensed. See [LICENSE](LICENSE).
