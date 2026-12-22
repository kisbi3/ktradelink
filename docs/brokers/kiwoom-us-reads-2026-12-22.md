# Kiwoom US quotes, account reads and orders on the paper server · 2026-12-22

Authorized market-data reads for [ADR 0042](../decisions/0042-us-quotes.md). One paper account,
origin `https://mockapi.kiwoom.com`, Windows, before and just after the New York open. Prices, account details, keys
and raw responses were not recorded. The account reads and orders came later and have their own sections.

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

## Orders

On 2026-12-23 from 01:31 to 01:42 KST, during the New York session, for [ADR 0045](../decisions/0045-kiwoom-us-paper-orders.md).
A paper account applied for US stocks, separate from the KRX one. Symbol KO, one share per order. No live order.
The first three runs used `5689a6afd8316cdd88ce7ad5f4a64a7294abca38`, the sell `83f0d4735467e03cefdb08dfd3d4e0d681344f01`.

| Step | Result |
| --- | --- |
| Limit buy 10% below the bid, twice | Accepted. The open order had the sent side, quantity and price |
| Amendment to a lower price, twice | Accepted with a new nine-digit number. The old number left the open orders, and the new row had the new price and the old number as its original |
| Cancellation, three requests | Two accepted, and nothing was open afterwards. One had no answer, see below |
| Limit buy 1% above the ask | Accepted and filled |
| Position after the buy | Failed at `5689a6a`, decoded at `83f0d47` |
| Limit sell 1% below the bid | Accepted and filled. No position and no open order remained |

- **An unknown outcome.** One cancellation got no response headers within 5 s. The SDK raised `OrderOutcomeUnknown` and sent
  nothing more. The order was still open more than a minute later, and a new cancellation then worked. The six order
  requests after it, timed under a 20 s limit, were answered in 0.1 or 0.2 s.
- **Numbers below one dollar.** `pl_amt` came as `-.9900` in a masked reading, where 9 stands for any digit but zero, so without a zero before the
  point. The SDK refused that and could not read any position. It is accepted since `83f0d47`.
- **Labels.** `ord_stat` was `접수`, `정정완료` or `체결완료`. `slby_tp_nm` was `매수`, `매도`, or `매수정정` after an amendment,
  while `slby_tp` still said buy.
- **`ord_time`** began with `0` in all seven rows. That fits Korean time (01h) and not New York time (11h).
- **ust21510** also listed the orders without a fill, with a `cntr_qty` of zero, as the specification suggests.

## Not checked

A refused order, a partial fill, an order outside the regular session. The live server, an AMEX symbol, whether closed bars use the official
close, and adjusted prices around a split.
