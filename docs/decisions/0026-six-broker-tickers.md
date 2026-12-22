# ADR 0026 — Six ticker candidates and explicit local replay

Proposed 2026-12-19 KST for #17, relative to [ADR 0025](0025-six-broker-readiness.md).
Maintainer decision pending. No broker traffic authorized.

## Complete the ticker interface

Enable the sixth experimental ticker configuration for Meritz only when
the operator explicitly opts into an unverified production read and supplies
the device header through `Credentials`. [Publisher evidence and restrictions](../brokers/meritz-ticker-2026-12-19.md)
cover status codes, expiry, error parsing, symbol binding and rate policy.
Missing device input blocks network opt-in before token issuance. Supplying
it to any other broker fails. The SDK never reads device identifiers
(changed for two explicit calls by [ADR 0040](0040-declared-broker.md)).
No other method or gateway gains an authorization path. Native contract
6 and existing frozen market-data types remain unchanged.

## Local replay is selected separately

Use `ktradelink.simulation.connect` for all six brokers. The module is
independent of `ktradelink.connect`, which continues to reject a simulation
environment. Broker capability rows retain only live and paper meanings.
See the [paper matrix](../brokers/paper-readiness-2026-12-19.md) for DB key
routing, unresolved LS evidence and unavailable Toss and Meritz paths.

The default local example decodes one synthetic ticker through the native
module. Explicit typed frames bypass wire parsing and work without the
extension. A frame is an entire snapshot. Reads stay on one frame until
the caller advances. Missing instruments, markets or required daily dates
cannot reveal another frame or trigger network IO. Preserve price scale,
venue, adjustment, timestamps and missing values. Add a reserved simulation
marker to copies of price objects. Market records have no metadata mapping,
so callers must retain their client context. Frames have no external clock,
fill model, portfolio or order path. There is no claim that a replayed
method exists on a given remote gateway.
