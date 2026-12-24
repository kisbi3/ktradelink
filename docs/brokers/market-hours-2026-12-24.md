# Korean quotes of each market in market hours · 2026-12-24

Authorized market-data reads for [ADR 0054](../decisions/0054-quotes-of-each-market.md) and [ADR 0055](../decisions/0055-real-time-market-choice.md),
from one Windows machine at `76ddd7e64d602a82d8f863a71cac19652a610081`: Kiwoom's paper server and Meritz's live server, while KRX and NXT were both
open. No account was read and no order sent. Prices are not recorded.

| Time (KST) | Purpose |
| --- | --- |
| 09:30:52 to 09:32:30 | `broker.stream()` at both brokers at the same time, 40 seconds per market, 6 shares |
| 09:32:59 to 09:34:07 | Order book of each market, 3 rounds with 4 shares, then the price |

## Real-time trades and books

Trades are paired by share, second, price and volume. Only a combination that each broker sent exactly once counts as a pair.

| | KRX | Combined |
| --- | ---: | ---: |
| Trades at Kiwoom / at Meritz | 751 / 542 | 1,158 / 734 |
| Pairs | 278 | 339 |
| Pairs with the same cumulative volume | 271 | 326 |
| Pairs with the same market in `executed_on` | 278 | 337 |
| Books at Kiwoom / at Meritz | 991 / 550 | 943 / not published |

- **The combined feed works at both brokers**, and every trade named its market. Kiwoom's `9081` and Meritz's `exch_code` agreed in all but two pairs,
  one in each direction. These can be two different trades that look alike.
- Every book had ten levels on both sides. Nothing was unreadable, and no connection was lost.
- Meritz sent fewer trades. The reason is unknown.
- **NXT alone was not read.** The check before the subscription refused one of the six shares at Kiwoom, so nothing connected.

### Side of a Meritz trade

| Feed | Pairs | Kiwoom buy and Meritz `2` | Kiwoom sell and Meritz `1` | As documented |
| --- | ---: | ---: | ---: | ---: |
| KRX | 278 | 153 | 124 | 1 |
| Combined | 339 | 189 | 150 | 0 |

So the code is the other way round than documented in regular hours too, as it was [in the after-market](real-time-quotes-2026-12-23.md#side-of-a-meritz-trade).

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
