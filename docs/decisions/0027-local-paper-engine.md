# ADR 0027 — Local execution and a separate paper market-data input

Proposed 2026-12-19 KST for #56, building on [ADR 0026](0026-six-broker-tickers.md).
Maintainer decision pending. No gateway access is authorized by this proposal.

## Decision

A local order belongs to a single `simulation.PaperEngine` with one broker
profile, venue and KRW cash ledger. Construct it explicitly. It cannot take
credentials, fetch data, send orders or inherit a network client. Keep
`ktradelink.connect`, capability discovery and the public market types unchanged.
The six labels select symbol and venue rules, without claims about actual
broker behavior. See the [operator guide](../usage/paper-engine.ko.md).

The pure Rust matcher allocates one side of displayed depth to pre-existing
orders, using market priority, then price and FIFO. Use checked unsigned
fixed-point inputs through private PyO3 contract 7. Rebuild the extension.
A missing matcher disables execution while typed frame replay remains usable.
Python handles reservations, FIFO acquisition costs, fees and immutable
snapshots. Commit both sides of a book together. Require a monotonically
increasing sequence and reject repeated known symbol timestamps. An event
is a fresh snapshot, so data providers must prevent replay under a new
sequence when there is no timestamp.

## Tradeoffs

The single-consumer ledger copies state and retains history in memory.
This favors reproducibility over throughput or persistence. Amounts use
10^-8 KRW price units and 10^-12 KRW ledger units. No estimated queue,
taxes, corporate actions, transaction latency, hidden depth or broker rules.
Future matching assumptions require an explicit revision and tests.

For a separately approved check, the CLI can read one KIS or Kiwoom paper
book through existing market-data methods. It stages one local instruction
before the read and matches after closing the client. Never convert local
instructions to broker requests. Reject missing data, route drift and
unsupported environments. No retries, fallback, account API, market-data
storage or remote execution. The [evidence ledger](../brokers/paper-readiness-2026-12-19.md)
separates documented routes from actual gateway verification.
