# KTradeLink design and status

Details moved from the front page on 2026-12-22.

## Detailed status

> **Pre-alpha.** Six experimental market-data methods are available through
> `ktradelink.connect(...)`. [`fetch_ticker`](../usage/public-fetch-ticker.md)
> covers KIS, Kiwoom, LS, DB, Toss and Meritz. [`fetch_order_book`](../usage/public-fetch-order-book.md)
> covers KIS, Kiwoom, DB and Meritz on KRX, plus explicit Toss composite books. Kiwoom and Meritz
> [quotes](../decisions/0054-quotes-of-each-market.md) also cover NXT and both markets combined.
> [`load_markets`](../usage/market-data-controls.md) provides Toss and Kiwoom
> listings by board. [`fetch_ohlcv`](../usage/public-fetch-ohlcv.md)
> covers bounded adjusted daily candles for Kiwoom and Meritz, and
> [`fetch_minute_ohlcv` and `fetch_trades`](../usage/guide.ko.md#13-분봉과-종목-목록) their
> [minute bars](../decisions/0050-tick-bars-and-more-minutes.md) and [trades](../decisions/0053-trade-lists.md), Korea and US.
> `fetch_tick_ohlcv` is Kiwoom only. Both also read
> [US tickers, books and daily bars](../decisions/0042-us-quotes.md), as do KIS, LS, DB and Toss
> [without a server check](../decisions/0043-us-quotes-four-brokers.md). All are
> `documented_candidate` and tested with mocked HTTPS. The only gateway
> evidence is a [small set of Kiwoom reads](../brokers/kiwoom-paper-reads-2026-12-22.md)
> and a few [Meritz live reads](../brokers/meritz-reads-2026-12-22.md#wider-live-quotes),
> including [US quotes](../brokers/meritz-us-reads-2026-12-22.md).
> Everything else remains unverified. Network access is
> off by default. [`open_broker`](../decisions/0040-declared-broker.md) declares a broker and
> an environment once and turns it on for that client. Separate opt-ins enable reading a
> [Kiwoom account](../decisions/0034-kiwoom-paper-account-reads.md), sending it
> [paper orders](../decisions/0035-kiwoom-paper-orders.md) or, with one more,
> [live orders](../decisions/0041-kiwoom-live-account-and-orders.md), and reading a
> [Meritz live account](../decisions/0038-meritz-daily-and-account-reads.md). The paper account also has
> [US limit orders and account reads](../decisions/0045-kiwoom-us-paper-orders.md), and Meritz has
> [live limit orders](../decisions/0048-meritz-limit-orders.md) with optional
> [caps on one order](../decisions/0049-order-limits.md),
> [US account reads](../decisions/0046-meritz-us-account-reads.md) and
> [order lookups and US minute bars](../decisions/0047-meritz-order-lookups-and-us-minutes.md). KRX and US
> orders at Kiwoom have been checked with one share on the paper server. At Meritz, [two US orders](../brokers/meritz-orders-2026-12-24.md)
> of one share were accepted and cancelled. Its KRX orders are tested with mocked HTTPS only. No live order has been sent to Kiwoom.
> [`stream`](../decisions/0051-real-time-quotes.md) receives real-time trades and books at Kiwoom and Meritz,
> since [ADR 0055](../decisions/0055-real-time-market-choice.md) also of NXT and both Korean markets combined.
> Before any paper access, rebuild the extension for native contract 7.
> Run the [offline checks](../usage/paper-smoke.md) or the
> [six-broker simulator](../usage/simulator.md) without keys.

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
specification, KIS and Kiwoom adapters with tests, real-time trades and order books.

**Later:** live accounts, paper-trading-verified order workflows, real-time
order notices, additional brokers, and other asset classes.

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

## First offline check

[6개사 로컬 시세 재생 가이드](../usage/six-brokers.ko.md) shows how to use
`ktradelink.simulation.connect` with a synthetic ticker or typed local frames.
The simulation client takes no credentials and cannot send requests.

[한국어 설치·점검 가이드](../usage/preflight.ko.md) · [증권사 접속 전 SDK 검증 계획](../roadmap/offline-verification.ko.md) · [API guide](../usage/README.md)

From a checkout with the matching [native module](../usage/rust-core-foundation.md)
installed, run `python tools/check_connection.py`. It exercises eight synthetic
ticker routes and checks four blocked configurations. No keys are needed.
Use `--broker kiwoom --environment paper --json` for one offline result.
The tool cannot contact a gateway.

See [local symbol lookup](../usage/preflight.ko.md#종목-검색),
[diagnostics](../usage/preflight.ko.md#api와-오류-확인) and
[optional read deadlines](../usage/market-data-controls.md#one-budget-across-token-and-data-requests).
