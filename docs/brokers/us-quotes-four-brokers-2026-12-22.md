# US quotes at KIS, LS, DB and Toss · 2026-12-22

Publisher documents behind [ADR 0043](../decisions/0043-us-quotes-four-brokers.md). **No request was made to any of
these brokers.** Sources, versions and retrieval times are in the [symbol record](us-symbol-names-2026-12-22.md#sources).

## Requests

| Broker | Ticker | Book | Daily bars | Lookup |
| --- | --- | --- | --- | --- |
| KIS live | `HHDFS76200200` price-detail | `HHDFS76200100` inquire-asking-price | `HHDFS76240000` dailyprice | `HHDFS00000300` price |
| KIS paper | `HHDFS00000300` price | None published | `HHDFS76240000` dailyprice | `HHDFS00000300` price |
| LS | `g3101` | `g3106` | `g3204` | `g3104` |
| DB | `FSTKPRICE` | `FSTKHOGA` | `FSTKCHARTDAY` | `FSTKPRICE` |
| Toss | `/api/v1/prices` | `/api/v1/orderbook` | `/api/v1/candles` | `/api/v1/stocks` |

- **KIS:** GET under `/uapi/overseas-price/v1/quotations/`, `rt_cd` `0`. Samples:
  [`overseas_stock`](https://github.com/koreainvestment/open-trading-api/tree/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/overseas_stock).
  `GUBN=0` is daily and `MODP=1` adjusted. The price and daily samples name live and paper servers, the other two
  appear only among the live requests of the publisher's Postman files. A legacy C# sample looks for "조회할 자료가
  없습니다" next to a success code. Another sample notes that free US books come only from the Nasdaq Market Center,
  so a book asked for on NYSE is not that exchange's own, and that an open price can be corrected the next day.
- **LS:** POST to `/overseas-stock/market-data` and `/overseas-stock/chart`, `rsp_cd` `00000`. `gubun=2` is daily and
  `sujung=Y` adjusted. The published text for the largest `qrycnt` is cut off after "비압축:5". Its
  domestic charts say 500. The tables type prices as numbers while the examples send text, so both are read.
- **DB:** POST under `/api/v1/quote/overseas-stock/`, `rsp_cd` `00000`. `InputOrgAdjPrc=1` is adjusted. The published
  book example has ranks with a price and a size of zero, so such ranks are kept.
- **Toss:** GET, no status field. `adjusted=true`. A daily bar's timestamp is the trading day at local midnight.
  The schema puts the lowest ask first, but the US example lists 185.75 before 185.70. Both orders are read.

## Published limits and local pace

| Broker | Published | Local interval |
| --- | --- | --- |
| KIS | See the [pace record](market-data-controls-2026-12-19.md) | Same as other KIS reads |
| LS | 10 per second, chart 1 per second | 100 ms, chart 1,000 ms |
| DB | Price and book 2 per second, chart 4 per second | 500 ms together, chart 250 ms |
| Toss | `STOCK` 5, `MARKET_DATA` 15, `MARKET_DATA_CHART` 20 per second | 200, 67 and 50 ms |

## Not published

- How KIS, LS and DB answer a wrong exchange or an unknown symbol.
- LS, DB and Toss spellings of class shares, preferred shares and units.
- Whether the KIS book sends ranks 2 to 10. The REST sample names rank 1, the publisher's Postman title says ten.
- Which trades daily bars contain. The LS example's current day includes volume from before the open. The label
  `extended` is a caution, not a confirmed session.
- The page size of KIS daily bars.
