# ADR 0054 — Price and order book of KRX, NXT or both

Proposed 2026-12-23 for [#17](https://github.com/kisbi3/ktradelink/issues/17). Extends the `venue` choice of
[ADR 0052](0052-one-extended-daily-bar.md) and [ADR 0053](0053-trade-lists.md) to `fetch_ticker` and `fetch_order_book` at Kiwoom and Meritz.

## Evidence

- [Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json),
  ka10001 and ka10004, read 2026-12-23: `stk_cd` is the code for KRX, with `_NX` for NXT and `_AL` for both.
- [Meritz Open API specification](https://openapi.imeritz.com/api-spec/download/json), `/market/v1/prices` and `/market/v1/orderbook`, read 2026-12-23:
  `mrkt_div_code` is `J`, `NJ` or `TJ`.
- [Reads of both servers on 2026-12-23](../brokers/quote-markets-2026-12-23.md).

## Decision

- **`venue` is `"KRX"` (default), `"NXT"` or `"BROKER_COMPOSITE"`**, both markets combined by the broker. Only the code suffix or the market
  parameter of the request changes. There is no fallback to KRX.
- **The answer has the same fields in every market**, so the native decoder reads it as before. It accepts KRX only and compares the code as it was
  sent. Python then puts the requested market and the plain code on the result. The native contract stays 7.
- **Kiwoom's price must repeat the code with its suffix.** An answer for another market is refused. Meritz repeats only the plain code, and Kiwoom's
  book no code. There only the request binds the market. If Meritz names a market anyway (`mrkt_div_code`), it must be the requested one.
- **A share that is not on NXT is an error**, `ResponseSchemaError`, like an unknown code. Both brokers send a success code and blank values, and a
  ticker without a price has no meaning.
- **A combined value is returned as received.** Its `scope_description` is `KRX and NXT combined by the broker`. The library does not add the
  markets itself.
- **Meritz's combined book has its own `scope_description`:** both markets are combined, but after both had closed the sizes were those of KRX
  alone. A program can read this without the guide. The first version called the inclusion of NXT unverified, until
  [market hours were read](../brokers/market-hours-2026-12-24.md).
- The other brokers and `session="regular"` do not change. [ADR 0055](0055-real-time-market-choice.md) extends `stream`.

## Not established

- When Meritz's combined book turns into that of KRX alone. It included NXT at 09:33 and did not at 23:31. The specification mentions no change.
- Any of these reads before the first trade of a day.
