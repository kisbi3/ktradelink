# ADR 0033 — Kiwoom REST volume saturation

Proposed 2026-12-22 for [#17 F5](https://github.com/kisbi3/ktradelink/issues/17#issuecomment-7933395521).

## Evidence

The [Kiwoom plugin](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/normalize.py#L61-L78)
documents the unsigned 32-bit maximum as a saturation marker. Its note
includes observations for ka10081 and ka10032. Applying it to ka10001
and ka11081 is an inference. A true volume equal to the marker cannot be
distinguished from an overflow. A [paper read](../brokers/kiwoom-paper-reads-2026-12-22.md)
later found the marker in 108 older ka11081 rows of one instrument, while
recent rows and ka10001 carried larger volumes.

## Decision

After the existing type and integer validation, reserve exactly
`4294967295` in Kiwoom `trde_qty`. Keep zero and other valid values,
including larger values that fit the existing unsigned 64-bit contract.
This does not establish a general volume limit. Leave prices, book sizes,
other brokers and caller-constructed models alone.

- ka10001 has optional volume. Keep the ticker and return `volume=None`.
- ka10081 and ka11081 require volume. Reject the entire page with
  `trde_qty: SaturatedVolume` before filtering or truncating. A public
  ka11081 read raises `ResponseSchemaError` with `quote_rejected_by_decoder`.

Rebuild the native extension. Model types and binding signatures are
unchanged. The ticker and regular daily preflights probe the behavior of
the installed decoder before any token request. The private Python loader
also refuses a sentinel returned by an older contract-7 extension when
callers decode offline without running those preflights.
