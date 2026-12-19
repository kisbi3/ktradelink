# ADR 0028 — Local session checks, explicit listings and shared pacing

Proposed 2026-12-19 KST for #58. Extends [ADR 0027](0027-broker-engine.md).
Maintainer decision pending.

## Motivation

Repeated reads built the entire public capability catalogue just to check
one combination. Separate engines could also each pass their private rate
checks for the same gateway. Operators needed local information about token
reuse and error handling without printing credentials or issuing requests.

## Decision

Compute one capability through the same function that builds the public
table. Keep origin, environment, method and client checks per read. Do not
memoize a gateway decision. Preserve the independent paper route check.

A session status reads local configuration and checks both clocks and
credential generation against the existing token margin. It neither evicts
nor renews a lease. A listing requires an exact environment and explicit
venue before using the existing typed ticker path. Do not infer the venue
from a board. Recovery hints are fixed actions, never broker text or retries.

Allow a parent to provide a single SharedRequestBudget to participating
synchronous or asynchronous engines and paced clients on one host. Share only the final
write-admission clocks and locks per broker, environment and operation group.
Use a nonblocking reservation. The budget can conservatively throttle
unrelated keys. Separate processes without that budget remain independent.
A worker lost while holding a lock may leave its group blocked. Stop the
group and wait out the applicable limits before replacing its budget.
Default clients allocate no multiprocessing resources.

### Overlapping token requests

An interval can expire while another engine is still receiving a token.
For a shared budget, retain the existing token group lock from final write
admission after TLS through response handling and connection cleanup. This
lock covers one broker and environment, including unrelated client keys in
that group. Other groups remain independent. The process-wide token registry
lock is never held across I/O.

Check the slot without waiting before connecting and again before writing.
If either check refuses a token send, report `local_rate_limit` at stage
`token` with `not_sent`. A refusal cannot extend an earlier interval.
The worker releases an admitted slot even on failure. A caller timeout or
cancelled await cannot release it while that worker is still using it.
The interval runs from admission, with no second interval added at release.

This bounds overlapping transport operations. The token cache is updated
separately. There is no coordination of previously issued leases, DB
reissues or [Toss token replacement](0015-db-toss-candidate-wire.md) across
processes. An exchange that may have reached a gateway still needs operator
verification. Releasing a slot never schedules a retry.

### Credential checks around write admission

For paced requests, recheck credentials and the exact quote lease after TLS
before spending a local or shared interval. Repeat the check after reserving
the interval. A concurrent close, revocation, replacement or expiry can occur
during admission. A failed final check stops that HTTP write with `NOT_SENT`
and leaves the interval charged. The shared token slot stays held through
connection cleanup. The SDK schedules no retry.

Sample [token send time](0011-token-send-anchor-and-ordering.md) after
reservation. Validate before retiring any previous Toss token or admitting
a timed write. With pacing disabled, keep one post-TLS check. The final
check is a point-in-time observation. Provider and cache locks do not span
socket I/O, and closing a client cannot recall a write already admitted.

### Process ownership after fork

Create a client or engine in each process. An inherited client reports
`closed` immediately. Its credential store, cache and transport refuse use
before acquiring a copied lock. A child that creates a new client can still
stall if it inherits a locked process-wide token registry or a depleted
worker pool. Where Python provides `os.register_at_fork`, the child replaces
these locks and worker slots and discards parent-only sends, Toss write
claims and token response attestations. The parent keeps its own state.

Preserve the [DB duplicate history](0015-db-toss-candidate-wire.md) and its
pruning cutoff as a snapshot. Continue the send sequence so a duplicate in
the child cannot match the parent's original send number. Only the lock
protecting that history is replaced. The explicitly shared pacing budget
remains shared.

Processes do not share token values or cache invalidation. Even with a
shared budget, keep one issuer per credential set and
prefer starting fresh workers before opening sessions. Forking during an
active read or handing an in-flight operation to a child is unsupported.
The SDK does not select a multiprocessing start method.

## Alternatives and consequences

A global token service or a disk cache would expand the credential trust
boundary. Neither is introduced. Retain one client per broker and environment
for reuse. Cross-process accounting is opt-in and does not establish broker
quota compliance. See [wire evidence](../brokers/prepaper-wire-2026-12-19.md)
and the [offline measurements](../usage/prepaper.ko.md).
