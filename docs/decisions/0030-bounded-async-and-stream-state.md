# ADR 0030 — Async reads and local subscription state

Proposed 2026-12-19 KST for #58, based on [ADR 0027](0027-broker-engine.md).
Pending independent review and maintainer approval.

## Reuse the existing clients

A dedicated bounded executor keeps blocking SDK work off one asyncio loop.
Each admitted operation retains its slot until the worker finishes, even
when its caller stops awaiting it. Refuse overflow without enqueuing.
Never retry an ambiguous operation. The batch API remains an ordered
selection with one deadline per broker. Async shutdown stops admission,
closes clients and waits for outstanding work. No shared executor, token
persistence or extra broker route. See the [async guide](../usage/async-engine.ko.md).

## Separate subscription intent from availability

Track market topics, session identity and externally confirmed changes
without opening a socket. Reconnect requires an explicit transition within
the finite schedule. Mark gaps and invalidate stale acknowledgements.
A local topic cannot establish publisher support, an entitlement or an
endpoint. See the [streaming guide](../usage/streaming.ko.md) for the
unresolved Kiwoom documentation conflict and other limitations.
