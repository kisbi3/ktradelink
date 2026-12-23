# Kiwoom paper reads · 2026-12-22 KST

First authorized reads against a broker gateway, and the first KRX orders a day later, recorded for
[#17](https://github.com/kisbi3/ktradelink/issues/17#issuecomment-7938898813).
One paper account, instrument 005930 in the first table, `venue="KRX"`, regular session, origin
`https://mockapi.kiwoom.com`, SDK `6088cf82621b983ee1eee877ecf407010922db32`
with native contract 7 on Windows. Prices, account details, keys and raw
responses were not recorded.

| Read | Observed | Independent comparison |
| --- | --- | --- |
| Token | A paper key was accepted | None |
| ka10001 `fetch_ticker` | Two responses decoded | Open, high and low equal the same-day ka11081 bar. Not compared with the broker's screen |
| ka10004 `fetch_order_book` | Ten ordered levels on each side, not crossed | None |
| ka11081 `fetch_ohlcv`, adjusted, 2026-12-10 through 2026-12-22 | Nine bars, one per weekday | The maintainer found the closed 2026-12-21 open, high, low, close and volume equal to the broker's KRX daily chart |

## Refused token request

A live-environment key sent to the paper token route was refused. The operator
tool printed only the sanitized status `http=200 native=2[8030]`. That means
HTTP 200, a `return_code` of 2 and `[8030:` as the first marker in
`return_msg`. The tool prints a JSON integer and a numeric string alike and
ignores other fields, so the JSON type and the full envelope are unverified.
The [publisher catalog](auth-failures-2026-12-19.md) defines 8030 as a
live/paper mismatch.

The SDK now maps an integer 2 with that marker to `broker_environment_mismatch`,
in addition to the existing direct 8030 and 8031 codes. This is a conservative
rule tested offline, not a description of the response. A string `"2"`, a
non-empty token field or an unknown field still fails closed. If the gateway
sends one of those, the error stays `token_response_invalid_or_unverified`.

## Wider reads, 15:09 and 15:19 KST

Same account, origin and SDK commit. The operator script also recorded sign
characters, JSON type names and, for 252670 daily rows, dates and volumes.
Prices are omitted here.

| Instruments | Result |
| --- | --- |
| 000660, 247540, 196170, 069500, 252670, 000087 | Ticker and ten-level book decoded for all six |
| 247540, 000087 daily from 2026-12-14 | Seven bars each. The 2026-12-22 open, high and low equal the ticker |
| 005930 daily from 2026-09-01 to 2026-12-22 | 77 bars. Every date required by the [closure table](krx-regular-closures-2026-12-12.md) was present |
| 001527, 999999 | HTTP 200 and `return_code` 0 with empty prices. Ticker gave `quote_symbol_unverified`. The 001527 book gave `sel_fpr_bid: InvalidPrice` |
| 252670 daily | Rejected as `trde_qty: SaturatedVolume` |

- Ticker and book prices carried `+` and `-` signs. ka11081 signs were not recorded.
  `return_code` was a JSON integer on these quote responses.
- The 252670 page had 600 rows. 108 held exactly 4294967295, the newest on
  2026-09-11. The rows for 2026-12-17, 18, 21 and 22 held larger, uncapped volumes,
  and the ticker volume on 2026-12-22 was uncapped too. This suggests that the
  gateway stopped capping new rows after 2026-09-11, but older rows keep the marker.
- A request for 2026-12-21 and 22 alone was still rejected because of those older rows.
  [ADR 0033](../decisions/0033-kiwoom-volume-saturation.md) was then revised to return volumes as
  received. The last section records a read with that change.
- The maintainer checked the broker's chart and agreed that the 2026-09-11 volume is truncated.
  The other 107 marker rows were not compared with another source.

## 252670 after the volume change, 16:21 KST

Same account and origin, SDK `be782352bc9e42e601b578982479d39b9c2a76a6` with a rebuilt
native module.

| Daily request | Result |
| --- | --- |
| 2026-12-21 and 22, rejected earlier | Two bars, both volumes above 4294967295 |
| 2026-09-07 through 2026-12-22 | 73 bars. Exactly 4294967295 on 2026-09-07 through 11, on no later date |

## Response shapes, 16:48 KST

Same account and origin, SDK `be782352bc9e42e601b578982479d39b9c2a76a6`. An operator script
sent seven market-data requests, once each. All returned HTTP 200, the requested API ID and
`return_code` 0. It recorded only counts, field names, codes and time labels.

| Request | Observation |
| --- | --- |
| ka10099 `mrkt_tp=0` | 2,503 rows, 814,380 bytes, no continuation. 382 codes contain letters. `marketCode` 8 (1,207 rows), 0 (909), 60 (353), 6 (22), 90 (8), 2 (2), 4 and 70 (1 each) |
| ka10099 `mrkt_tp=10` | 1,840 rows, 625,966 bytes, no continuation. 74 codes contain letters. All `marketCode` 10 |
| ka10001, ka10004 with `0000D0` | Accepted. The ticker echoed the code |
| ka10080 005930, 1 and 5 minutes | 900 rows, continuation indicated, symbol echoed, newest first |
| ka10080 with `base_dt` | Rows run backwards from that date |

- All listed codes were unique and had six characters. No name was empty. There is
  no ISIN field.
- The newest five-minute label at 16:48 was 16:45 and the first of the day was 09:00, so
  labels look like bar starts.
- Labels ran to 19:59 on a finished day. The five-minute volumes of 2026-12-21 added up
  to more than the regular daily volume. The venue of the late trades is unknown.
- 431 one-minute rows covered 469 minutes. Minutes can be missing.

## Account reads, 17:33 KST

Same account and origin, SDK `3ba82438e607bd1a610ccc63474c0b1b914b196d`, after the regular session.
Balance, holdings, open orders and fills were each read once and decoded. No balance field was
missing. The three lists were empty, so their row formats are untested. Amounts were not compared
with the broker's screen.

## Market-data coverage, 20:32 KST

Same account and origin, SDK `a9bf3c318594e8f4a09975c2d873aa31ad921bfa`, after the close. 19 reads,
each sent once. 18 succeeded and the unlisted code was refused as intended.

| Read | Observation |
| --- | --- |
| `load_markets` | KOSPI 2,503 rows, KOSDAQ 1,840. `security_type` was `None` for every KOSDAQ row |
| 247540, 069500, 005935 and an ETF whose code has a letter | Ticker, ten-level book and 15 daily bars from 2026-12-01 decoded for each |
| 005930 minutes for 2026-12-21 | 1- and 5-minute bars from 09:00 to 15:30 add up to the daily bar in open, high, low, close and volume. 60-minute bars match in prices, not in volume |
| 999999 | `quote_symbol_unverified` |

The 60-minute bar labeled 15:00 probably includes trades after the regular session. That is an
inference from the volumes.

## Live server, 22:01 and 22:04 KST

A live account of the maintainer, origin `https://api.kiwoom.com`, after the close. Each read was sent once per run.

| SDK | Reads | Result |
| --- | --- | --- |
| `5c8f3e98272631e3ccebf9751811200886e3d0a3` | 005930 ticker, order book, daily, 100 five-minute bars, KOSPI list | All accepted |
| `a7d031041c6d3a709a8b6d27affc860a1ebf2314` | The same, and balance, holdings, open orders, fills | All accepted. No balance field was missing |

- In both runs the ticker, order book, 16 daily bars, 100 five-minute bars and 2,503 listings were equal to those
  read from the paper server seconds later. This was one instrument after the close.
- Amounts, holdings and the number of rows are not recorded here, so the account lists prove only that the
  requests are accepted.
- Both runs used `open_broker` on Windows with key files. No order was enabled.

## KRX orders, 2026-12-23

Paper origin `https://mockapi.kiwoom.com`, SDK `85800dd73880539d7baf6c359a225265176e513c` on Windows,
005930, one share per order, regular session. Every order was sent once. Prices, amounts and order numbers
are not recorded here.

| Time (KST) | Orders | Result |
| --- | --- | --- |
| 09:43, 09:45 | Limit buy | Refused with `RC5006`: a paper account only for the short-selling course |
| 09:46 | Limit buy | Refused with `RC4091`: an account opened for US paper trading |
| 10:04 | Limit buy, amend, cancel, market buy, market sell | All accepted. Both market orders filled |
| 10:12 | Market buy, limit sell, amend, cancel, market sell | All accepted. Both market orders filled |

- **Refusals:** HTTP 200, `return_code` 20, `[2000]` and no order number. No order was left behind. Reads worked on
  both accounts, so only an order shows the problem.
- **Order numbers:** seven digits. An amendment gets a new number and names the first as its original. The first
  one leaves the open-order list.
- **Labels:** `+매수` and `-매도` with status `접수`, and `+매수정정` and `-매도정정` with status `확인` for an amended
  order. The SDK left `side` empty for the amended ones. It now reads them as buy and sell.
- **Fills:** one row per one-share order with status `체결`, nothing remaining, and commission and tax present.
- **Holdings:** the share appeared after the buy. While it was on sale, its sellable quantity was 0. It was gone
  after the sale.
- The operator script waited 1.5 s between requests. Faster use was not tried.
- Later SDK changes to the order code do not alter the bodies of these KRX requests.

## What this does not establish

- Capability states stay `documented_candidate`. One account and
  session do not verify a method in general.
- The volume match supports KRX-only daily data for that one bar. It does not
  establish the source of the ticker or the order book.
- The meaning of a price sign ([ADR 0031](../decisions/0031-kiwoom-quote-prices.md))
  was not tested against the day's direction. Whether other token failures use
  `return_code` 2 is unknown.
- Some last and close values fell halfway between two quoted price levels.
  A KRX midpoint execution would explain that, but it is not established.
- Rate limits, empty book levels on a listed instrument, continuation pages,
  halted instruments and out-of-session responses were not exercised.
- Partial fills, orders of several shares, changing part of an order and live orders were not tried.
- Redistribution rights are not covered.
