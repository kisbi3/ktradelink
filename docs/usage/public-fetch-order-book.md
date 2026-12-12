# Experimental KRX order books

`BrokerClient.fetch_order_book(symbol, *, venue="KRX", limit=None, params=None)`
returns a `ktradelink.models.OrderBook`. Only KIS and Kiwoom REST have
`documented_candidate` routes, each for live and paper configurations.
Testing used mocked HTTPS and synthetic prices. No gateway is verified.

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

- `book.bids[0]` is the highest bid and `book.asks[0]` the lowest ask.
  Each `OrderBookLevel` has a `Decimal` price and an integer share quantity.
  A zero quantity at a positive price is preserved.
- `limit=None` returns ten ranks per side. An exact integer from 1 through
  10 caps each side locally. Invalid limits, including booleans, raise
  `InvalidParameter` before sending. `params` must be empty or omitted.
- All ten ranks must validate even for `limit=1`. Missing levels, a
  zero-price placeholder and signed Kiwoom prices raise `ResponseSchemaError`.
  The publisher has not explained the signs. Real signed responses and thin
  books may therefore fail.
- The symbol follows ADR 0016. KIS accepts six ASCII uppercase letters or
  digits in the planner. Kiwoom requires six ASCII digits. Only `KRX` can
  be requested. The returned symbol and venue come from the request.
  Neither response independently confirms them. Both `timestamp` and
  `retrieved_at` remain `None`.
- LS, DB and Toss clients raise `UnsupportedCapability` before sending.
  Meritz is unavailable at `connect()`. No automatic fallback or retry occurs.

[Design and status](../decisions/0021-public-fetch-order-book.md) ·
[Publisher evidence](../brokers/order-book-evidence-2026-11-05.md)
