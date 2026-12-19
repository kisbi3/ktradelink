# Listings and client pacing

All routes here are experimental and verified only against synthetic fixtures.
Build the SDK and [matching native extension](rust-core-foundation.md) together.
No network access is enabled by this example.

```python
import ktradelink as kt

with kt.connect(
    "toss", environment="live",
    credentials=kt.Credentials("SYNTHETIC_KEY", "SYNTHETIC_SECRET"),
    rate_limit=True,
) as client:
    assert not client.network_enabled
    assert any(c.method == "load_markets" and c.state == "documented_candidate"
               for c in client.capabilities)
    try:
        client.load_markets(market="KOSPI")
    except kt.NetworkDisabled as exc:
        assert exc.delivery is kt.DeliveryState.NOT_SENT
```

## Active listings

For a separately authorized client with the [usual network gates](public-fetch-ticker.md),
`client.load_markets(market="KOSDAQ")` returns an immutable tuple of
`ktradelink.models.Market`. Choose KOSPI or KOSDAQ explicitly. The result
describes the broker's ACTIVE listing universe for that board. Each row has
`broker`, `market`, `symbol`, `name`, `security_type`, `is_common_share` and
`isin`. A listing does not guarantee execution eligibility or venue.

A cache hit costs no token or data request. A miss uses one data request and
at most one token request. Snapshots expire after 24 elapsed hours or on
close. Pass `reload=True` to request a fresh snapshot. Refresh errors propagate
without overwriting the previous cache. Another cache miss while a load is
running raises `TransportError("market_list_in_flight")`. No pagination,
background refresh, shared cache or disk storage.

## Timing and errors

Set `rate_limit=True` at connect time to opt into the
[per-client intervals](../brokers/market-data-controls-2026-12-19.md).
The default is off. A local refusal raises `RateLimitExceeded` with
`reason="local_rate_limit"`, `delivery=DeliveryState.NOT_SENT` and a token
or quote stage. A quote refusal can follow a successful token issue. Remote
HTTP 429 errors have a different reason and delivery. Nothing sleeps or
retries. Multiple clients with the same key do not share a limiter.

Token reuse checks both clocks even when pacing is disabled. A token with
60 seconds or less remaining cannot be reused. A delayed rejection of an old
token cannot remove a newer one. No secrets are read implicitly or persisted.

## Source-only daily rows

Internal tests can pass a single authorized synthetic JSON page to
`ktradelink._source_days.decode_source_days`. Pass integer HTTP status 200,
a six-character domestic symbol and the exact request context below.
These rows carry a date and the source adjustment flag. There is no
session inference, cursor following or guarantee of complete history.

| Broker | Venue | Literal selector | Scope |
| --- | --- | --- | --- |
| kis | KRX | "0" or "1" | FHKST03010100 D J, adjustment mapping unresolved |
| toss | BROKER_COMPOSITE | "true" or "false" | Integrated Korean daily data |
| meritz | KRX | "0" or "1" | J includes the after-market |

The public [regular daily method](public-fetch-ohlcv.md) remains Kiwoom only.
