# ADR 0043 — US quotes from KIS, LS, DB and Toss

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked for
the remaining four brokers in the same form as [ADR 0042](0042-us-quotes.md). **No key was available, so nothing
here has met a server.** Fields and sources are in the [evidence record](../brokers/us-quotes-four-brokers-2026-12-22.md).

## Decision

- **Same calls.** `fetch_ticker`, `fetch_order_book` and `fetch_ohlcv` take `venue="US"` or a named exchange, as in
  ADR 0042. Dollars, New York days, `session="extended"`, the 24-hour memory and the pace rules are the same.
- **What the documents settle is offered.** The one gap is the KIS book on the paper environment: only live
  samples exist, so it raises `UnsupportedCapability` (`venue_not_supported`).
- **Absent fields stay `None`.** Nothing is filled from another request.

| | Ticker | Book | Daily bars |
| --- | --- | --- | --- |
| KIS live | All prices | Rank 1 is documented by name, up to 10 are read if sent | One page, adjusted |
| KIS paper | No open, high or low | Not offered | One page, adjusted |
| LS live | No previous close | 10 ranks | Up to 500 bars, adjusted |
| DB live | No previous close. `Sdpr` is a base price | 5 ranks | Adjusted |
| Toss live | Last price only | As many ranks as sent | Up to 200 bars, adjusted |

### Finding the exchange

- **Toss** takes no exchange in a quote. Its stock lookup names the market, so it is asked first, also for a named
  exchange. A different market raises `us_symbol_not_found`. `US_ETC` becomes the venue `"US"`.
- **KIS and DB** are asked for the price on NASDAQ, NYSE and AMEX in turn.
- **LS** has two codes, `82` for NASDAQ and `81` for "뉴욕/아멕스". `venue="US"` tries both. A symbol under `81`
  gets the venue `"US"`: the lookup has an exchange field, but the values for these two are not published. LS repeats
  the symbol it was asked for, so only a price there counts as a listing. A named NYSE or AMEX keeps the caller's label.
- **`"US"` as a result** is new in `Ticker`, `OrderBook` and `Candle`: a US exchange the broker did not name.
- No document says how a wrong exchange is answered. A missing block or a blank or zero price means "not here" and
  leads to the next exchange. So do DB's published codes `1887` and `3053` for an unknown stock number, sent with
  HTTP 200. **Everything else ends the search at once**: any other refusal, a limit, a denied access, a web page, a
  token problem, a transport failure, and a price that is negative or not a number. Nothing is remembered then.
- KIS or LS may turn out to refuse a wrong exchange. `venue="US"` then stops at NASDAQ with that refusal, whose code
  `detail` shows, and a named exchange still works. The code can be added once it has been seen.

### Spelling

- **KIS** writes a class share with a slash. With `venue="US"`, `BRK.B` is sent as `BRK/B`. A dash is refused, because
  `AGM-A` would become `AGM/A`, which is a different share. A named exchange sends the symbol as given.
- **LS, DB and Toss** show plain US tickers only. Toss's symbol pattern also allows a dot and a dash, without an
  example of which it uses. Any other symbol raises `InvalidSymbol`
  (`us_symbol_spelling_unverified`) before anything is sent, also with a named exchange.

### Checks on the answer

- KIS must return a real-time key that is `D` or `R`, the exchange and the symbol, and nothing else. A suffix is not
  enough: `DNYSNASA` is `NASA` on NYSE and also ends like `A` on NASDAQ. LS must echo both. The Toss ticker
  must echo the symbol. **DB echoes nothing**, and a Toss book or bar names no symbol, so only the request binds them.
- A named currency must be `USD`. DB and the KIS paper ticker name none.
- **Daily bars must reach back to the first requested day.** Fourteen more days are requested. A page that starts
  later raises `IncompleteMarketData`: `daily_coverage_unproven` at KIS, LS and DB, whose answers do not prove that
  nothing is older. At Toss `nextBefore: null` is that proof. A newly listed share therefore needs a later `since`.
- A DB page with the header `cont_yn: Y` raises `daily_more_pages_indicated`. DB does not say which end is cut.
- Missing days inside a page are not detected, as in ADR 0042.

## Not included

Pagination, minute bars, listings, balances, orders and streaming. The first request with a real key should
check the wrong-exchange answer, the spelling, the KIS book depth and which sessions the daily bars contain.
