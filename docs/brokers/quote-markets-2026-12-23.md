# Price and order book by market, 2026-12-23

One run at 23:23 KST, after KRX and NXT had closed, with `fetch_ticker` and `fetch_order_book` at `337343d`: Kiwoom's paper server and Meritz's
live server, market data only. 005930, 005935, 069500, 0000D0 and 247540, each for KRX, NXT and both combined. Prices are not recorded.

| Read | Market | Answered by both | Equal |
| --- | --- | ---: | --- |
| Ticker | KRX | 5 | every price. The volume of 005930, 005935 and 069500 was lower at Meritz |
| Ticker | NXT | 2 | 2, with the volume |
| Ticker | combined | 5 | 5, with the volume |
| Book | KRX | 5 | 3. Meritz's books of the ETFs 069500 and 0000D0 were empty |
| Book | NXT | 2 | 2, all ten ranks |
| Book | combined | 5 | 1, see below |

- **Meritz's combined book had the sizes of KRX alone.** The next section looks at what was sent. 005935 is not on NXT, and its combined book was equal.
- **The ETFs:** Kiwoom still gave ten ranks per side, Meritz none, for KRX and for both combined. The price of both was equal.
- **The lower KRX volume at Meritz** was [seen in daily bars before](daily-sessions-2026-12-23.md). The combined volume was equal again.
- **Not on NXT:** 005935, 069500 and 0000D0. Kiwoom answered with `return_code` 0 and blank fields, Meritz with `0000`, a blank `shrn_iscd` and zeros.
  All twelve answers were refused with `ResponseSchemaError`.
- Kiwoom's price repeated the code with its suffix. Meritz's answers repeated the plain code.

## What the brokers sent for a combined book

A second run at 23:31 KST compared the fields as sent, for 005930, 000660, 247540 and 069500.

| Field of the combined answer, first three shares | Kiwoom | Meritz |
| --- | --- | --- |
| Size of each of the 60 ranks | KRX plus NXT | **KRX alone** |
| Total size per side | KRX plus NXT | **KRX alone** |
| Total size after hours | KRX plus NXT | KRX plus NXT |
| Last price, open, high and low | not in the answer | of both markets, as in the ticker |

- So one answer of Meritz mixes both: its prices and after-hours totals are combined, its ranks and totals are not. The specification describes
  `TJ` as KRX and NXT combined and does not mention this. The rank prices were the same in all three markets, so they do not tell more.
- **The empty ETF book:** for 069500 Meritz's totals were zero, and its change of the totals was exactly minus the totals that Kiwoom still showed.
  Kiwoom's book was marked 16:00:00. So Meritz sent the book after it had been cleared, and Kiwoom the last one before.
- **While both markets were open the ranks were combined**, as [read the next morning](market-hours-2026-12-24.md).

## Not checked

The minutes before a market opens, and Kiwoom's live server.
