# ADR 0042 — US equity quotes from Kiwoom and Meritz

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked
for US stocks, first on Kiwoom, which has a paper server, and then on Meritz.

## Evidence

- [Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json)
  for usa20100 (ticker), usa20101 (ten-level book) and usa06012 (daily chart), read 2026-12-22.
- [Paper reads of 2026-12-22](../brokers/kiwoom-us-reads-2026-12-22.md), which corrected the first version.
- [Meritz specification and live reads of 2026-12-22](../brokers/meritz-us-reads-2026-12-22.md).
- [US symbols and exchanges at six brokers](../brokers/us-symbol-names-2026-12-22.md).

## Decision

- **Same methods, one more word.** `fetch_ticker`, `fetch_order_book` and `fetch_ohlcv` take
  `venue="US"`, or a named `"NASDAQ"`, `"NYSE"` or `"AMEX"`. A named exchange is sent as given with one
  request, and no other exchange is tried after a refusal. Kiwoom's ticker and book must echo the exchange.
- **Dollars stay dollars.** `Ticker`, `OrderBook` and `Candle` have a `currency` property derived from
  the venue. A ticker that names another currency is rejected. FX conversion is requested off.
- **`venue="US"` asks the broker which exchange lists the symbol**, because brokers disagree. SPY is
  `NYSE` on Kiwoom and `AMEX` on Meritz. The result's `venue` is that broker's exchange.
  - Kiwoom answers with usa10098, one request for all exchanges. Meritz publishes no such lookup, so the
    ticker is asked on NASDAQ, NYSE and AMEX in turn until one names the symbol: three requests at most.
  - The answer is kept for 24 hours in that client only. A symbol found nowhere raises `InvalidSymbol`
    (`us_symbol_not_found`) and is not kept.
  - These are different questions, not retries. A refusal, a limit or a transport failure stops the call.
    So does a Kiwoom lookup that announces another page, because that page could name another exchange.
  - The requests of one such call wait for the local pace, within the deadline. Separate calls are still refused
    with `local_rate_limit`.
- **One spelling with `venue="US"`:** `BRK.B` for a class share, `ABR-D` for a preferred share and `AAC.UN` for
  a unit, as in Meritz's list. Kiwoom is asked for the given spelling first, because it uses `BH.A` itself.
  Only if it has no such code is its own form tried: `BRKb`, or `ALL_pb` for `ALL-B`. The result keeps the caller's spelling.
- **With a named exchange nothing is translated or looked up.** The symbol is sent as given, with case.
- **Daily bars are labeled with New York midnight** and `session="extended"`, the only value accepted.
  Before the open, the unfinished current bar contains trades made so far, and nothing says whether closed bars
  use the official close.
- **Prices are returned as sent.** The rule that low ≤ open, close ≤ high does not apply to US
  bars, because the current bar breaks it before the open. Korean bars keep the rule.
- **Kiwoom:** `strt_dt` is published as a start date. The paper server used it as the newest day and went back
  about 100 bars. The SDK sends the last requested day and rejects a page with a later bar.
- One page per call. If it does not reach the start of the interval and more pages exist, the call
  raises `IncompleteMarketData`. **Missing days inside the page are not detected**, because the
  SDK has no US trading calendar.
- usa06012 does not echo a symbol. Only the request and the response's `api-id` bind the bars to it.
- US reads are spaced 1.2 s apart in two groups, ticker with book and charts. The interval follows
  [Kiwoom's own plugin](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/kw_market.py#L31-L34)
  and the HTTP 429 answers at 0.5 s.

- **Meritz, blank answers:** a wrong exchange or symbol gets a success code. A ticker must echo the
  symbol, a ticker and a book must have a last price above zero, and an answer without daily bars raises
  `IncompleteMarketData`. The book and the bars name no symbol, so only the request binds them.
- **Meritz, daily range:** the live server moved the oldest requested day to a second page when the
  range included today. The SDK asks from 14 days earlier and returns only the requested interval.
- Meritz US reads use the existing Meritz quote pace.

## Not included

US balances, orders, minute bars, listings, streaming and pagination. The other four brokers follow in
[ADR 0043](0043-us-quotes-four-brokers.md). `capabilities()`
lists one venue per method, so it does not show the US venues. Kiwoom's live server was not tested.
