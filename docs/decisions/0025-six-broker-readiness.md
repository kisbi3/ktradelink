# ADR 0025 — Six-broker checks before a paper read

Proposed 2026-12-19 KST for #17, building on [ADR 0024](0024-preconnection-checks.md).
Maintainer decision pending. Public method availability is unchanged.

## Validate the result before exposing it

Use native contract 6 for the [ticker rules](../brokers/ticker-identity-2026-12-19.md).
The private Rust decoder checks the KIS short code when present. Meritz needs
both status and symbol. Existing contract 5 wheels must be rebuilt. Public
KIS and Kiwoom ticker success requires the symbol, even if a broker omits it
on some responses. Check Kiwoom API IDs on ticker and book, plus any KIS
TR echo. A verified TR alone cannot establish instrument, venue or time.
DB's single-price result still relies on request identity. Keep a distinct
diagnostic for signed zero. The SDK never strips a sign to accept a price.

## Isolate authorization and delivery

Classify [documented token failures](../brokers/auth-failures-2026-12-19.md)
only for the correct broker and an unambiguous failure shape. Reject unsafe
bearer values and reuse of a client inherited across fork. Independent
processes still require operator coordination. When a caller interrupts
a timed quote after a known 401, revoke only the rejected lease on that
caller's thread. Preserve the interruption. Do not issue another request.

## Separate local evidence and a future operator run

The [paper matrix](../brokers/paper-readiness-2026-12-19.md) permits only
KIS and Kiwoom candidates with distinct paper origins. DB examples carry
input fields only. LS paper routing remains unverified. Toss and Meritz
have no enabled paper route. Never substitute a production origin.

The [paper check](../usage/paper-smoke.md) defaults to a local decoder and
route check. After separate authorization, the interactive path allows a
single paper ticker read on a fixed KRX symbol, with at most one token
request. It accepts no live option or command-line secrets. A new attempt
requires a new operator decision. CI only runs offline checks.

The [simulator](../usage/simulator.md) isolates each virtual broker and
exercises failure handling using the offline session. Its templates confer
no trading permissions. The [benchmark](../usage/benchmarks.md) measures
local overhead only. Neither validates a gateway, a fill or account access.
