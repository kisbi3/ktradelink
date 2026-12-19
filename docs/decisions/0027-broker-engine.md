# ADR 0027 — Explicit broker sessions and read-only paper integration

Proposed 2026-12-19 KST for #56, based on [ADR 0026](0026-six-broker-tickers.md).
Maintainer decision pending. This replaces the withdrawn local execution proposal.

## Decision

Expose `ktradelink.engine.BrokerEngine` as an opt-in owner of one existing
`BrokerClient` per broker, with one required environment per engine. Build
sessions lazily with explicit credentials. Do not share token caches or
switch environments. Enforce pacing, a finite per-read deadline and the
existing DB, KIS and Meritz gates. Keep network enablement per broker.
Close all clients on exit and reject inherited state before acquiring a lock.

Keep the four typed reads and the established broker planners, decoders
and transport. Gate paper selection again against the independent
[paper matrix](../brokers/paper-readiness-2026-12-19.md). The operator
check admits one ticker or one book for a fixed KRX symbol. It verifies
the pinned method, auth path, request and origin before and after prompting.
Only the selected paper broker is contacted after separate approval.

## Shutdown during a read

Every registered credential provider observes the same engine shutdown flag.
Set it once before waiting for any individual client to clear its local state.
A preselected batch still returns one result
per broker. A later read blocked by shutdown reports a closed session and
`NOT_SENT`. A prepared request still subject to the transport's binding check
cannot use a retired provider. A write already admitted may finish.

Detach the client list before cleanup so a nested close cannot wait on the
same client. Attempt cleanup for every registered client even when one raises. Keep the
engine closed and propagate the failure. A later `close()` can finish the
interrupted cleanup without reopening a session or repeating a read.

## Multi-broker read semantics

A batch selects an explicit tuple of brokers for one KRX symbol. Validate
the complete selection before the first write. Read sequentially in caller
order, once per selected broker, and retain typed quotes or redacted SDK
diagnostics separately. A failure does not add a new destination. A batch
can return mixed outcomes and never promises simultaneous market times.
Budgets accumulate across brokers. There is no global quota coordination,
automatic retry, account query, order path, fill model or local portfolio.

The parent native contract 6 and market-data types stay unchanged. Broker
market-data candidates remain unverified until authorized gateway checks.
See the [SDK guide](../usage/broker-engine.ko.md) and
[operator procedure](../usage/paper-smoke.md).
