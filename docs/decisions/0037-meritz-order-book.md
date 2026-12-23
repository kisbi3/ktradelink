# ADR 0037 — Meritz live order book

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17). Extends
[ADR 0021](0021-public-fetch-order-book.md) and [ADR 0026](0026-six-broker-tickers.md).
[Evidence](../brokers/meritz-reads-2026-12-22.md).
[ADR 0038](0038-meritz-daily-and-account-reads.md) adds daily bars and account reads.
[ADR 0039](0039-meritz-empty-book-ranks.md) updates the empty-rank rule.

## Decision

- Enable `fetch_order_book` for Meritz, live only, as a `documented_candidate`. It uses the
  existing gates: `allow_network`, `accept_unverified` and an explicit device value.
- Send one GET for KRX. No fallback to NXT or the combined market, no retry.
- Keep the existing native decoder. It needs all ten ranks and a matching symbol echo.
- For the ticker and the order book, accept an `rsp_cd` that contains a NUL byte. The
  publisher documents this damage next to valid data. The symbol echo then decides.
  An empty list with such a code is refused ([ADR 0052](0052-one-extended-daily-bar.md)).
  The native contract stays 7. The first-use probe refuses a build without this rule.
- Allow the device header on ticker and order book plans only.
- Accept `rsp_sub_msg` in the error envelope and treat `EGW00201` as throttling.
- Put the short `rsp_cd` in `detail`, also for HTTP 400, 401 and 403. Without it a first connection cannot be diagnosed.
  The messages are still discarded, because they could repeat request data.
- Take only the token and its lifetime from the token answer, as the publisher's client does.
  A refusal names the field.
- Send `accept: */*` and `user-agent: python-http-client/3` with every Meritz request. Without
  them the server answered HTTP 200 with a block page. Report such a page as
  `broker_answered_with_web_page` and never retry it. A caller can set its own program name
  with `Credentials(..., meritz_client_name="my-app/1.0")`. Only the default was checked live.
- Refuse a token that comes with an `rsp_cd` other than `0000` or a `code` other than `0`,
  `200` or `0000`. The damaged-code rule above does not apply to tokens.

## Not included

Accounts, orders, candles and WebSocket. Meritz has no paper environment, so any of these
would first run against a real account and needs its own decision.

## Unverified

One [live ticker and one order book](../brokers/meritz-reads-2026-12-22.md#first-live-quotes) were
read after this decision. Whether both headers are needed, the device check, the venue of the returned book and the
behavior outside trading hours are unknown.
