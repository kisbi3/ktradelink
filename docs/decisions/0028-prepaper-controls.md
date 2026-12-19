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
synchronous engines or paced clients on one host. Share only the final
write-admission clocks and locks per broker, environment and operation group.
Use a nonblocking reservation. The budget can conservatively throttle
unrelated keys. Separate processes without that budget remain independent.
A worker lost while holding a lock may leave its group blocked. Stop the
group and wait out the applicable limits before replacing its budget.
Default clients allocate no multiprocessing resources.

## Alternatives and consequences

A global token service or a disk cache would expand the credential trust
boundary. Neither is introduced. Retain one client per broker and environment
for reuse. Cross-process accounting is opt-in and does not establish broker
quota compliance. See [wire evidence](../brokers/prepaper-wire-2026-12-19.md)
and the [offline measurements](../usage/prepaper.ko.md).
