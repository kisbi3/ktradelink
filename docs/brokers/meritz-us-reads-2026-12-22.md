# Meritz US quotes on the live server · 2026-12-22

Authorized market-data reads for [ADR 0042](../decisions/0042-us-quotes.md). Origin
`https://openapi.imeritz.com:9443`, Windows, before and just after the New York open. Prices, keys, the device address
and raw responses were not recorded. There was no account read and no order.

## Publisher evidence

[Meritz Open API portal](https://openapi.imeritz.com/) specification export, `generatedAt` 2026-12-22 17:59:01,
SHA-256 `e973a21b287178a8d35aa2e45294a72c0575869050b45668edbf7f32ba32b6df`.

| Method | API | Path |
| --- | --- | --- |
| `fetch_ticker` | ohhts_6000_001r | `GET /market/v1/overseas/prices` |
| `fetch_order_book` | ohhts_6000_002r | `GET /market/v1/overseas/orderbook` |
| `fetch_ohlcv` | ohhts_6001_003r | `GET /market/v1/overseas/candles/days` |

`mrkt_div_code` is `OV`. `mrkt_cls_code` is `OQ` for NASDAQ, `NY` for NYSE and `AX` for AMEX.
`dely_rltm_cls_code=0` asks for real-time prices, and `mod_stpr_cls_code=0` for split-adjusted bars.

## Runs

| Time (KST) | SDK commit | Meritz quote requests | Result |
| --- | --- | ---: | --- |
| 22:50 | `c9a2da4d70e8561bdcc422f6d44588a8aa22a3c2` | 16 | Ticker and book decoded. No daily bars |
| 22:53 | the same, with a local diagnostic | 10 | Shape of the answers |
| 22:55 | `c8dc0629147f836df19978011a0f5db364e00df3` | 16 | Corrected version. All as expected |
| 23:24 | `f4ecfae27fe6d0da9ddb41e7c99600571eea726c` | not counted | `venue="US"`, see [Kiwoom's record](kiwoom-us-reads-2026-12-22.md) |
| 23:33 | `c8dc0629147f836df19978011a0f5db364e00df3` | 16 | Three minutes after the open. All as expected |

## What the server did

- **First day on a second page.** When the range included the current day, the answer lacked the oldest
  requested trading day and said `tr_cont` 1. Three ranges behaved this way. Two ranges in the past were
  complete with `tr_cont` 0. The specification says a range returns all its bars.
- **Wrong exchange or symbol.** The server answered with a success code: a ticker with a blank symbol and
  zero prices, a book of zeros, and no daily bars. A weekend range also had no bars.
- **Exchange and symbol names differ from Kiwoom.** SPY was served as AMEX and refused as NYSE.
  Berkshire Hathaway class B was served as `BRK.B`, not as `BRKb` or `BRK/B`.
- **Before the open**, ticker and current daily bar had their own open, high and low, different from
  Kiwoom's. They appear to include trades before the open.
- **After the open**, the current daily bar's open, high and low equaled Kiwoom's for NVDA and KO. Close and
  volume differed, as the two were read seconds apart.

## Checks on the corrected version

- Ticker for NVDA, KO, SPY and `BRK.B`, and a ten-level book for NVDA and KO.
- NVDA from 2026-10-23 (42 bars) and KO from 2026-08-24 (85 bars) had the same dates as
  Kiwoom's paper server. **Open, high, low, close and volume were equal on all 41 and 84 closed days.**
  Only the current day differed.
- KO over 800 days returned 550 bars in one answer.
- NVDA requested as NYSE failed in all three methods.

## Not checked

Later parts of the regular session, prices around a split, and whether closed bars use the official close.
