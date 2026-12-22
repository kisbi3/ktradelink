# Kiwoom US quotes on the paper server · 2026-12-22

Authorized market-data reads for [ADR 0042](../decisions/0042-us-quotes.md). One paper account,
origin `https://mockapi.kiwoom.com`, Windows, before and just after the New York open. Prices, account details, keys
and raw responses were not recorded. There was no order. The account reads came later and have their own section.

| Time (KST) | SDK commit | Requests | Purpose |
| --- | --- | ---: | --- |
| 22:40 | `41e1355a2e59fc12b1787fe4eda28482b39e22f4` | 12 | First version. Two answers decoded |
| 22:42 | the same, with a local diagnostic | 9 | Shape of the answers |
| 22:44 | `ef7db131b995ac838ece7defd46c5ca63799028d` | 13 | Corrected version. All as expected |
| 23:12 | the same, with a local script | 6 | `usa10098`, the exchange of a symbol |
| 23:24 | `f4ecfae27fe6d0da9ddb41e7c99600571eea726c` | see below | `venue="US"` |
| 23:33 | `c8dc0629147f836df19978011a0f5db364e00df3` | 13 | Three minutes after the open |

## What the server did

- **Base date.** For four values of `strt_dt` the newest bar was that day, or the last trading day
  before it. The page then went back 100 bars. The specification calls the field a start date.
- **Page key.** `next-key` had 34 characters and contained spaces and a dot.
- **Exchange codes.** SPY was refused as AMEX with `return_code` 7 and marker 1903, and was served as
  NYSE. NVDA requested as NYSE and a made-up symbol got the same refusal.
- **Symbols.** The NYSE listing had 5,572 codes, including `BRKb`, `ALL_pb`, `ABR-D` and `AAC.UN`.
- **Rate.** Requests to one US route 0.5 s apart were partly answered with HTTP 429. At 1.3 s none of the 13
  were. Two listing requests failed with 429 even at 1.5 s, and that API is not used.
- **Before the open**, ticker open, high and low were blank. The current daily bar had one value for
  all three, equal to the previous close, and a close outside them.
- **After the open**, ticker open, high and low were filled. The current daily bar had its own open, high and
  low with the close between them, and all three equaled Meritz's bar for NVDA and KO.

## Checks with `venue="US"`

At 23:24 KST the ticker and daily bars of NVDA, SPY, `BRK.B`, `BH.A`, `ALL-B`, `TFIN-`, `ABR-D` and `AAC.UN`
decoded here and on Meritz's live server, with the same code. All 15 closed days compared for each symbol were
equal in open, high, low, close and volume. SPY was NYSE here and AMEX at Meritz. A made-up symbol raised
`us_symbol_not_found` at both.

## Checks on the corrected version

- Ticker and ten-level book decoded for NVDA, KO, SPY and BRKb.
- For NVDA, KO and SPY the ticker's previous close equaled the daily close of 2026-12-21.
- NVDA from 2026-10-23 and KO from 2026-08-24, both through 2026-12-22, returned 42 and 85 bars. That is
  the number of weekdays without Labor Day and Thanksgiving.
- All closed days in those two ranges equaled [Meritz's bars](meritz-us-reads-2026-12-22.md).
- KO over 400 days stopped with `daily_more_pages_indicated`, as designed. The 23:33 run gave the same results.

## Account reads

On 2026-12-23 from 01:11 to 01:18 KST, during the New York session, at `c8076b8f86bfee3d71f93f99e07c3b427f72a33d`, with
order sending off. One paper account.

- ust21070, ust21050 and ust21510 were answered and decoded.
- ust21110 was answered with `return_code` 0 and an empty `result_list`, so there was no USD row. The SDK now names this
  `result_list: NoDollarRow` instead of a missing field. It is not reported as zero.
- One of the token or balance requests got no answer within 5 s. The same read succeeded a minute later.

## Not checked

The live server, an AMEX symbol, whether closed bars use the official
close, and adjusted prices around a split.
