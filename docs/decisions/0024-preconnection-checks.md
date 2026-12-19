# ADR 0024 — Offline preflight, bounded reads and listing identity

Proposed 2026-12-19 KST for #17 and #2, based on #52. Independent review
and maintainer approval are pending. No expanded gateway access.

## Request policy

Keep pacing opt-in. Prefer the archived KIS portal notice over shorter
example sleeps. Record the per-TR Kiwoom observations independently in the
[rate ledger](../brokers/market-data-controls-2026-12-19.md). The optional
`deadline_ms` starts once per public read. Independent socket timeouts
alone cannot bound DNS, a trickling response or two successive requests.

A timed send owns one daemon worker. Before write admission the caller
can close admission under the same lock, even if the worker is blocked in
DNS or TLS. After admission, report an unknown outcome until headers arrive.
Interrupt the socket on expiry where possible. A late worker cannot cache
a token or trigger a second request. In-flight protection survives until
the worker exits. A stuck OS resolver can consume one of 32 process slots.
The cap limits retained resources and fails fast without a waiting queue.
Keep ordinary calls synchronous when no budget is supplied. Local decoding
cannot be interrupted. See [timing and errors](../usage/market-data-controls.md).

## Diagnostics and verification

Use an allowlist for `diagnose`. Exclude arbitrary exception names,
messages, detail strings, raw headers, bodies and upstream values. Exercise
the public ticker path in a standalone synthetic process with socket access
denied and no real-key input. JSON Lines records describe only these checks.
There is no public serialization method on market-data models. Neither
synthetic success nor a documented route is a gateway verification.

## Listing identity and calendar

Use the [master evidence](../brokers/symbol-master-evidence-2026-11-05.md#10-implementation-gates-for-load_markets)
to keep broker, environment, board, symbol and optional venue distinct.
`Listing` can carry the exact `Market` where available. Its absence avoids
inventing ISIN, name or security type. `find` retains every source in
input order. `lookup` requires an exact source key, including the unknown
venue case. Duplicate keys are rejected, even with identical metadata.
Callers own the snapshot's provenance and freshness. This introduces no
new loading route, order eligibility test or redistribution grant.

Extend ADR 0022's exclusion window through 2027 using the
[dated calendar sources](../brokers/krx-regular-closures-2026-12-12.md#extension-for-2027--2026-12-19-kst).
The calendar remains independent of individual securities and source
completeness. No missing session is filled or inferred outside the snapshot.
