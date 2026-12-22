# ADR 0039 — Meritz empty order book ranks

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17). Updates the
empty-rank rule in [ADR 0037](0037-meritz-order-book.md), following
[ADR 0032](0032-kiwoom-book-tails.md).

## Evidence and limit

At 21:43 KST, after trading, [two listed ETFs](../brokers/meritz-reads-2026-12-22.md#wider-live-quotes)
returned all ten ranks on both sides as the integer 0, price and size alike, with zero total sizes.
Two shares returned ten populated ranks. A partly empty book, or one with a single empty side, has
not been seen. The publisher does not describe either.

## Decision

- Read all ten ranks per side. A trailing run of zero price and zero size adds no levels.
  Either side or both can be empty.
- Still refuse a zero price with a positive size, a populated rank after an empty one, and every
  missing, mistyped or malformed field, even beyond `limit`. The symbol echo is still required.
- Applying the rule to partly empty sides is an inference from the all-empty answers.
- The check before the token request now includes a one-sided short book and a deep gap. An
  extension built before this change stops there with `native_decoder_unavailable`. Rebuild it.
  The native contract stays 7.
- KIS, LS and DB kept refusing empty ranks here. [ADR 0044](0044-first-connection-gaps.md) changed that.
