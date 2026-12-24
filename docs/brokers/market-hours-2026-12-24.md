# Korean quotes of each market in market hours · 2026-12-24

Authorized market-data reads for [ADR 0054](../decisions/0054-quotes-of-each-market.md) and [ADR 0055](../decisions/0055-real-time-market-choice.md),
from one Windows machine at `76ddd7e64d602a82d8f863a71cac19652a610081`: Kiwoom's paper server and Meritz's live server, while KRX and NXT were both
open. No account was read and no order sent. Prices are not recorded.

| Time (KST) | Purpose |
| --- | --- |
| 09:30:52 to 09:32:30 | `broker.stream()` at both brokers at the same time, 40 seconds per market, 6 shares |
| 09:32:59 to 09:34:07 | Order book of each market, 3 rounds with 4 shares, then the price |
| 09:39:05 to 09:40:04 | `broker.stream()` for NXT, 40 seconds, 5 shares |
| 09:40:04 to 09:41:45 | Trade lists, five-minute bars and single-trade bars of each market |
| 09:43:15 to 09:43:36 | Two shares without NXT trades that day |
| 11:17:20 to 11:18:00, 11:21:08 to 11:21:44 | Search for a real-time book of NXT at Meritz, at `73b5372e027b158a49b8592a0e18f16ad9470e6c` |

## Real-time trades and books

Trades are paired by share, second, price and volume. Only a combination that each broker sent exactly once counts as a pair.

| | KRX | NXT | Combined |
| --- | ---: | ---: | ---: |
| Trades at Kiwoom / at Meritz | 751 / 542 | 452 / 487 | 1,158 / 734 |
| Pairs | 278 | 241 | 339 |
| Pairs with the same cumulative volume | 271 | 238 | 326 |
| Pairs with the same market in `executed_on` | 278 | 241 | 337 |
| Books at Kiwoom / at Meritz | 991 / 550 | 796 / not published | 943 / not published |

- **All three feeds work at both brokers.** In the combined one every trade named its market. Kiwoom's `9081` and Meritz's `exch_code` agreed in all but two pairs,
  one in each direction. These can be two different trades that look alike.
- Every book had ten levels on both sides. Nothing was unreadable, and no connection was lost.
- Meritz sent fewer trades in the KRX and the combined feed, and slightly more in the NXT feed. The reason is unknown.
- **The first NXT attempt at 09:31 did not connect.** The check before the subscription refused 035720 at Kiwoom, which had no NXT trades that day.

### Side of a Meritz trade

| Feed | Pairs | Kiwoom buy and Meritz `2` | Kiwoom sell and Meritz `1` | As documented |
| --- | ---: | ---: | ---: | ---: |
| KRX | 278 | 153 | 124 | 1 |
| NXT | 241 | 94 | 145 | 2 |
| Combined | 339 | 189 | 150 | 0 |

In 855 of 858 pairs the code is the other way round than documented in regular hours too, as it was [in the after-market](real-time-quotes-2026-12-23.md#side-of-a-meritz-trade).
The library's `side` follows these values since [ADR 0055](../decisions/0055-real-time-market-choice.md).

## Order book

The three markets were read one after the other, 1.2 seconds apart, so the sizes move in between. Compared are the summed sizes at the prices that all
three books show, for 005930, 000660, 247540 and 034020.

| Sizes of the combined book | Kiwoom, 22 sides | Meritz, 24 sides |
| --- | --- | --- |
| Against KRX alone | 1.29 to 2.17 times | 1.17 to 2.17 times |
| Against KRX plus NXT | 0.90 to 1.08 times | 0.92 to 1.08 times |

- **Meritz's combined book includes NXT while the markets are open.** After both had closed it [had the sizes of KRX alone](quote-markets-2026-12-23.md).
- One NXT read at Kiwoom was held back by the library's own spacing, so one round of 005930 is missing there.

## Price

For the same four shares and three markets, open, high, low and volume were equal at both brokers in all 12 reads, and the last price in 11. The twelfth was
read while it was trading. The lower KRX volume at Meritz that [was seen after hours](quote-markets-2026-12-23.md) did not show at 09:34.

## Trade lists and bars

Each broker was read in turn, so Kiwoom's lists are about 35 seconds newer. The lists of 005930, 000660 and 069500 changed completely in that time.

- **035720 traded more slowly:** 36 of Meritz's 40 KRX trades were in Kiwoom's list, all with the same cumulative volume, and 37 of 40 in the combined list.
- **US, before the open:** all 40 trades of KO and all 40 of BRK.B were in both lists by price and volume. NVDA had none in common.
- **The market of a trade** was named in every row of both brokers. 035720 and 069500 gave empty NXT lists at both.
- **Five-minute bars:** highs and lows were equal in 36 to 40 of the 39 or 40 shared bars per market, opens, closes and volumes in fewer. A known reason is
  [the second at which a bar ends](minute-and-tick-reads-2026-12-23.md).

## Shares without NXT trades that day

| NXT read | 035720, Kiwoom | 035720, Meritz | 069500, Kiwoom | 069500, Meritz |
| --- | --- | --- | --- | --- |
| Price | refused, blank | **every price, with a volume of zero** | refused, blank | refused, blank |
| Order book | refused, blank | empty | refused, blank | refused, blank |
| Five-minute bars | none | 40 | none | none |

- 069500 is not on NXT. 035720 had bars there at Meritz and no trade that day, so its price is probably that of an earlier day. The dates were not checked.
- **So a price from Meritz does not show that a share trades on NXT today.** A stream of such a share would open there and stay silent.
- One read of 069500 at Kiwoom lost its answer (`response_headers_unavailable`) and worked two minutes later.

## Search for a real-time book of NXT at Meritz

The [specification](https://openapi.imeritz.com/api-spec/download/json) generated on 2026-12-24 11:14:26 has 14 real-time channels. Order books of Korean shares are
`ohhts_stck_aspr` (KRX) and `ohhts_ovtp_aspr` (after-hours single price) only. The maintainer asked to try likely variations. A local script sent them one at a time for 247540.

| Registration | Answer |
| --- | --- |
| `ohhts_stck_aspr`, as documented | `00000`, then books. 20 of 20 levels equal to the KRX book, 0 to the NXT book |
| `ohhts_nxt_aspr` and `ohhts_unt_aspr`, named like the trade feeds | refused with `WSC00106`, `허용 되지 않는 tr_cd 입니다.` |
| `ohhts_stck_aspr` for `247540_NX` and `247540_AL` | `00000`, and no book within about five seconds |
| `ohhts_stck_aspr` with the extra field `mrkt_div_code` `NJ` or `TJ` | no answer, the server closed the connection with 1000 |

- The publisher explains `WSC00106` as [a subscription that is not open on that server](https://github.com/meritz-securities/open-api/blob/a93c6409db73ea97ad15f7b7186f36c9f32ecd89/docs/errors.md).
- **The refusal had only `rsp_cd` and `rsp_msg`**, without the `header` of other answers.
- A success code does not show that a feed exists. Meritz also confirms shares that do not exist.
