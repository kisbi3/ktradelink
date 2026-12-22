# ADR 0042 — Kiwoom US equity quotes

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked
for US stocks. Kiwoom is first because it has a paper server to check against.

## Evidence

- [Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json)
  for usa20100 (ticker), usa20101 (ten-level book) and usa06012 (daily chart), read 2026-12-22.
- [Paper reads of 2026-12-22](../brokers/kiwoom-us-reads-2026-12-22.md), which corrected the first version.

## Decision

- **Same methods, one more word.** `fetch_ticker`, `fetch_order_book` and `fetch_ohlcv` take
  `venue="NASDAQ"`, `"NYSE"` or `"AMEX"`. The caller names the exchange. It is sent as given and the
  ticker and book must echo it. No other exchange is tried after a refusal.
- **Dollars stay dollars.** `Ticker`, `OrderBook` and `Candle` have a `currency` property derived from
  the venue. A ticker whose `curr_unit` is not `USD` is rejected. FX conversion is requested off.
- **Symbols are Kiwoom's own, with their case**, for example `BRKb`. The SDK bounds length and
  characters and never rewrites a symbol.
- **Daily bars are labeled with New York midnight** and `session="extended"`, the only value accepted.
  The unfinished current bar contains trades before the open, and nothing says whether closed bars
  use the official close.
- **Prices are returned as sent.** The rule that low ≤ open, close ≤ high does not apply to US
  bars, because the current bar breaks it before the open. Korean bars keep the rule.
- `strt_dt` is published as a start date. The paper server used it as the newest day and went back
  about 100 bars. The SDK sends the last requested day and rejects a page with a later bar.
- One page per call. If it does not reach the start of the interval and more pages exist, the call
  raises `IncompleteMarketData`. **Missing days inside the page are not detected**, because the
  SDK has no US trading calendar.
- usa06012 does not echo a symbol. Only the request and the response's `api-id` bind the bars to it.
- US reads are spaced 1.2 s apart in two groups, ticker with book and charts. The interval follows
  [Kiwoom's own plugin](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/kw_market.py#L31-L34)
  and the HTTP 429 answers at 0.5 s.

## Not included

US balances, orders, minute bars, listings, streaming, other brokers and pagination. `capabilities()`
lists one venue per method, so it does not show the US venues. The live server was not tested.
