# ADR 0033 — Kiwoom REST volume at the 32-bit maximum

Proposed 2026-12-22 for [#17 F5](https://github.com/kisbi3/ktradelink/issues/17#issuecomment-7933395521).
Revised the same day at the maintainer's direction: return the volume as received.

## Evidence

The [Kiwoom plugin](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/normalize.py#L61-L78)
documents the unsigned 32-bit maximum, `4294967295`, as a sign of truncation.
Its note includes observations for ka10081 and ka10032. A true volume equal
to that number cannot be distinguished from an overflow. A
[paper read](../brokers/kiwoom-paper-reads-2026-12-22.md) found it in 108 older
ka11081 rows of one instrument, while recent rows and ka10001 carried larger volumes.

## Decision

Return every valid `trde_qty` unchanged, including `4294967295`, for ka10001,
ka10081 and ka11081. The SDK does not drop, replace, estimate or flag it.
Whether to trust the number is the caller's choice. The
[user guide](../usage/guide.ko.md#10-데이터를-쓸-때-알아둘-점) describes the known case.

The first version returned `volume=None` for ka10001 and rejected a whole
daily page containing the number. That also withheld valid prices and
unaffected recent bars, because older rows arrive in the same page.

Malformed, negative or missing required volumes still fail as before. Rebuild
the native extension. The ticker and regular daily preflights refuse an older
contract-7 build before any token request. Private offline decoding has no
such check, so an older build keeps its previous behavior there.
