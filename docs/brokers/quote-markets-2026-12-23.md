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

- **Meritz's combined book had the sizes of KRX alone.** For 005930 and 247540 the prices of all ten ranks were equal at both brokers. Kiwoom's best sizes were
  the sum of its KRX and NXT sizes. Meritz's best sizes were its KRX sizes. 005935 is not on NXT, and its combined book was equal. Whether this
  also holds while the markets are open was not checked.
- **The ETFs:** Kiwoom still gave ten ranks per side, Meritz none, for KRX and for both combined. The price of both was equal.
- **The lower KRX volume at Meritz** was [seen in daily bars before](daily-sessions-2026-12-23.md). The combined volume was equal again.
- **Not on NXT:** 005935, 069500 and 0000D0. Kiwoom answered with `return_code` 0 and blank fields, Meritz with `0000`, a blank `shrn_iscd` and zeros.
  All twelve answers were refused with `ResponseSchemaError`.
- Kiwoom's price repeated the code with its suffix. Meritz's answers repeated the plain code.

## Not checked

An open market, the minutes before a market opens, and Kiwoom's live server.
