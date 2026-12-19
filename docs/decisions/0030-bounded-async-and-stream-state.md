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

### Keep worker failures separate from waiter cancellation

Publish loop ownership only after pool construction. If construction fails,
close the engine and report `NOT_SENT`. A failure during submission still
reports `UNKNOWN` because a worker may already have taken the job. Register
the completion callback, shield the await and track the job before allowing
the worker into the SDK. Close clears completed jobs even if their callbacks
have yet to run.
On shutdown, a previously queued job that reaches a closed gate returns
`ClientClosed` with `NOT_SENT`. A job already inside the SDK can finish.
If client cleanup raises, still shut down the executor and drain admitted
jobs before propagating the error. A later `aclose()` on the owning loop
can finish the interrupted client cleanup.

Workers return results or static error fields. Create the public exception on
the loop to avoid copying worker tracebacks, messages or decoder details.
A synchronous read raising `asyncio.CancelledError` cannot establish that the
waiter requested cancellation. Treat it as an unexpected worker failure
with unknown delivery. Cancellation of the awaiting task still propagates
through `asyncio.shield` without freeing capacity early.

## Separate subscription intent from availability

Track market topics, session identity and externally confirmed changes
without opening a socket. Reconnect requires an explicit transition within
the finite schedule. Mark gaps and invalidate stale acknowledgements.

Current membership alone cannot identify an event queued before a local
unsubscribe. The caller may reselect the topic without changing confirmed
membership. Use `tag_event` at enqueue and `is_current_event` at dequeue.
Retain at most one tag per desired topic, shared across events. Drop that
tag on unsubscribe, even if a removal is later rejected. Invalidate all
tags on a new confirmation, disconnect or close. This preserves the existing
`is_current` membership check and requires no artificial acknowledgement.
Tags carry no payload and cannot prove upstream event order or freshness.

A local topic cannot establish publisher support, an entitlement or an
endpoint. See the [streaming guide](../usage/streaming.ko.md) for the
unresolved Kiwoom documentation conflict and other limitations.
