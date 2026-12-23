# Experimental order books

`BrokerClient.fetch_order_book(symbol, *, venue="KRX", limit=None, params=None)`
returns a `ktradelink.models.OrderBook`. KIS and Kiwoom REST have KRX
routes for live and paper configurations. DB KRX, Meritz KRX and Toss composite
routes are live candidates only. DB requires both existing acknowledgements.
Testing used mocked HTTPS and synthetic prices. One
[Kiwoom paper book](../brokers/kiwoom-paper-reads-2026-12-22.md) was decoded but not
compared with the broker's screen. No other gateway has been tried.

## Check availability without sending anything

```python
import ktradelink as kt

with kt.connect(
    "kiwoom", environment="paper",
    credentials=kt.Credentials("SYNTHETIC_KEY", "SYNTHETIC_SECRET"),
) as client:
    row = next(c for c in client.capabilities if c.method == "fetch_order_book")
    print(row.environment, row.state)  # paper documented_candidate
    try:
        client.fetch_order_book("005930", limit=3)
    except kt.NetworkDisabled as error:
        assert error.delivery is kt.DeliveryState.NOT_SENT
```

For a working example with a synthetic book, use the
[offline decoder guide](offline-order-book-decoders.md).
The public method shares [the client's opt-in, token and error rules](public-fetch-ticker.md).
KIS also requires an explicitly confirmed expiry timezone. A successful
ticker request cannot substitute for the native book decoder check.

## Reading a book

- For nonempty sides, `book.bids[0]` is the highest bid and `book.asks[0]` the lowest ask.
  Each `OrderBookLevel` has a `Decimal` price and an integer share quantity.
  A zero quantity at a positive price is preserved.
- `limit=None` returns every populated rank. KIS and Kiwoom send ten pairs per side,
  DB requires five. Toss depth varies. Cap each side locally with an integer
  from 1 through 10 (DB through 5). Invalid limits, including booleans, raise
  `InvalidParameter` before sending. `params` must be empty or omitted.
- Kiwoom ka10004 accepts one optional leading sign on prices at all ten
  ranks per side and returns each magnitude ([ADR 0031](../decisions/0031-kiwoom-quote-prices.md)).
  Sizes remain unsigned. A trailing run of zero price and zero size is
  omitted independently on each side ([ADR 0032](../decisions/0032-kiwoom-book-tails.md)).
  Either or both sides can be empty. Missing fields, gaps, zero prices with
  positive size and malformed values raise `ResponseSchemaError` even beyond `limit=1`.
- The symbol follows ADR 0016. KIS accepts six ASCII uppercase letters or
  digits in the planner, as do Kiwoom, DB, Toss and Meritz.
  KRX is the default. Symbol and scope are request context.
- Kiwoom and Meritz also take `venue="NXT"` and `"BROKER_COMPOSITE"`, both markets
  combined by the broker ([ADR 0054](../decisions/0054-quotes-of-each-market.md)).
- Toss requires `venue="BROKER_COMPOSITE"`. Its KRX + NXT book can be
  crossed or one-sided. The optional timestamp is the last update.
  Other public routes leave it unset. No retrieval time is inferred.
- [Meritz](../brokers/meritz-reads-2026-12-22.md) needs the explicit device value and a
  response that echoes the symbol. A trailing run of zero price and zero size is omitted
  on each side, so either side can be empty ([ADR 0039](../decisions/0039-meritz-empty-book-ranks.md)).
- LS clients raise `UnsupportedCapability` before sending a book request. No automatic fallback or retry occurs.

[Scope and evidence](../brokers/market-data-controls-2026-12-19.md) ·
[Design and status](../decisions/0021-public-fetch-order-book.md) ·
[Publisher evidence](../brokers/order-book-evidence-2026-11-05.md)
