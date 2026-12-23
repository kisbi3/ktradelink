# Experimental `fetch_ticker` (KIS, Kiwoom, LS, DB, Toss, Meritz)

> **Experimental and unverified.** `fetch_ticker` is built from publisher
> documentation and examples and tested against mocked HTTPS. Kiwoom paper has
> answered [a few reads](../brokers/kiwoom-paper-reads-2026-12-22.md). No live gateway and no other
> broker has been tried. Its capability state is
> `documented_candidate`, not `supported`. Merging it authorised no live run.
> Use your own app key, on your own machine, at your own risk.

Design and limits: [ADR 0013](../decisions/0013-public-fetch-ticker-surface.md).

[Current response checks](../brokers/ticker-identity-2026-12-19.md)
require matching KIS and Kiwoom ticker codes. Missing or conflicting
codes give `quote_symbol_unverified`. Missing Kiwoom API IDs and mismatched
TR echoes give `quote_api_id_mismatch`. Use native contract 7.

For Kiwoom ka10001, [ADR 0031](../decisions/0031-kiwoom-quote-prices.md) takes the magnitude of
`cur_prc`, `open_pric`, `high_pric` and `low_pric`. One leading `+` or `-` is
optional. A zero last price or malformed price raises `ResponseSchemaError`
with `quote_rejected_by_decoder`. Zero open, high or low becomes `None`,
including `-0`. Signed volume remains invalid.

Volume is returned as received. Kiwoom can send `4294967295` when the true
volume is larger ([ADR 0033](../decisions/0033-kiwoom-volume-saturation.md)).
Rebuild the native module, since an older build fails the preflight.

## Offline: nothing is sent

```python
import ktradelink

creds = ktradelink.Credentials("SYNTHETIC_KEY", "SYNTHETIC_SECRET")
client = ktradelink.connect("ls", environment="live", credentials=creds)

print(client.capabilities)
try:
    client.fetch_ticker("005930")
except ktradelink.NetworkDisabled as error:
    print(error.reason, error.delivery)  # network_not_enabled DeliveryState.NOT_SENT
```

`connect()` never sends anything. Without `allow_network=True`,
`fetch_ticker` checks its arguments and stops before building any request.

## Opting in

```python
client = ktradelink.connect(
    "ls",                       # example broker
    environment="live",         # required; "paper" only where documented
    credentials=creds,          # connect() never reads files or the environment
    allow_network=True,         # explicit network opt-in
    accept_unverified=True,     # acknowledges "documented_candidate"
)
with client:
    ticker = client.fetch_ticker("005930")  # venue="KRX", params=None
    print(ticker.symbol, ticker.last, ticker.volume)
```

- KIS and Kiwoom offer live and paper configurations. LS, DB, Toss and Meritz
  offer live configurations only. Filter capability rows by
  `method == "fetch_ticker"` and environment.
- [Meritz](../brokers/meritz-ticker-2026-12-19.md) needs explicit
  `Credentials(..., meritz_mac_address=...)` for network opt-in. The device
  identifier is sent in the quote header. No device discovery or paper route.
  An optional `meritz_client_name="my-app/1.0"` sets the user agent. The default
  is `python-http-client/3`, the only value checked with a live token request.
- DB network opt-in requires both `db_production_key_acknowledged=True`
  and `db_no_prior_token_acknowledged=True`. Only set these if the app key
  is for production and there is no unexpired prior token. See
  [ADR 0018](../decisions/0018-public-fetch-ticker-db-toss.md).
- **KIS needs `kis_expiry_timezone`.** KIS returns a token expiry without a
  time zone, and the publisher sample does not say which one. Pass a
  `datetime.timezone` you have confirmed yourself, for example
  `kis_expiry_timezone=timezone(timedelta(hours=9))` if you have established
  that KIS uses KST. The library will not guess.
- **Symbol and venue:** six ASCII characters in `[0-9A-Z]` (ADR 0016),
  `venue="KRX"` unless named below. Lowercase, whitespace and native forms such as
  `A005930` or `005930_NX` raise `InvalidSymbol`; nothing is folded or
  stripped. A symbol with a letter (e.g. `0000D0`) is accepted for every broker but
  LS, which raises `UnsupportedCapability` because its documents do not
  show such codes. Whether KIS's quote route accepts one is not verified.
  Kiwoom and Meritz also take `venue="NXT"` and `"BROKER_COMPOSITE"`, both markets
  combined by the broker ([ADR 0054](../decisions/0054-quotes-of-each-market.md)). Elsewhere
  they are unsupported. There is no fallback to KRX.
- **`params`:** must be `None` or empty for now. Unknown options are errors.
- **Result:** the same `ktradelink.models.Ticker` the decoders produce.
  `timestamp` and `retrieved_at` are `None`. LS fills only `last` and
  `volume`. `venue` is the venue you requested; no response proves it.
- **Native decoder:** the optional `ktradelink-native` extension must be
  installed (see [live-smoke-ls.md](live-smoke-ls.md), step 1). Otherwise the
  call raises `UnsupportedCapability("native_decoder_unavailable")` before
  sending anything.

## What one call sends

At most **one token request** (only when no token with more than 60 s left is
cached) and **one quote request**. Nothing is retried, and no token is
refreshed in the background. Each client keeps its own token cache. Two
clients, or two processes, using the same app key can invalidate each
other's tokens, so create one client per key and reuse it. `close()` drops
the credentials and cached token from the client; a token already issued
stays valid at the broker until it expires.

A client is safe to share between threads. If one thread is requesting a
token, a second thread that also needs one fails immediately with
`TransportError` (`reason="token_request_in_flight"`, `NOT_SENT`) instead of
sending a second token request.

## Errors

Every error is a `ktradelink.KTradeLinkError` with static fields only:
`reason`, `stage` (`None`, `"token"` or `"quote"`) and `delivery`. Credentials,
tokens, headers, bodies and broker messages never appear in an error, and no
error chains the internal exception.

| Error | Meaning |
| --- | --- |
| `InvalidSymbol`, `InvalidVenue`, `InvalidParameter` | Bad argument; nothing sent |
| `UnsupportedCapability` | Broker, environment, venue or decoder not available |
| `NetworkDisabled` | Client created without `allow_network=True` |
| `ClientClosed` | `close()` was called |
| `AuthenticationError` / `PermissionDenied` | HTTP 401 / 403 |
| `RateLimitExceeded` / `BrokerUnavailable` | Local pacing or HTTP 429 / 5xx |
| `TransportError` | Connect, TLS, write, read, redirect or other HTTP failure |
| `BrokerRejected` | HTTP 200 with a non-success broker status |
| `ResponseSchemaError` | HTTP 200 with a missing status or a malformed body |

A Meritz HTTP 500 with a recognized failure envelope can identify a
token rejection, throttle or business error. An ambiguous HTTP 500 remains
a server failure. The matching quote lease is dropped on EGW00121 or EGW00123.
The short broker code is in `detail`, as `rsp_cd: IGW50024`, never the message.

Other HTTP classes use the generic HTTP meaning of the status. Under
[ADR 0017](../decisions/0017-broker-body-error-mapping.md) pinned KIS and
Kiwoom HTTP-200 body codes also map to `RateLimitExceeded`,
`AuthenticationError` and `UnsupportedCapability` (unmapped codes and LS stay
`BrokerRejected`). A quote 401 or a pinned in-body token rejection (KIS
`EGW00123`, Kiwoom `8005`, `8031`, `8103`) drops only the token used by that
request. Kiwoom integer `return_code=3` with `[8005:` as the first REST
marker in `return_msg` has the same effect as direct `8005`. This also
applies to order-book and daily reads. A later explicit read can request
a new token. There is no automatic retry.

**Check `delivery` before you call again.** `NOT_SENT` means nothing reached
the broker. `RESPONSE_RECEIVED` means the broker answered. `UNKNOWN` means the
request may have arrived: for a token request, a token may have been issued
that this client never saw. Quotes are read-only, but never build automatic
retry loops on top of this API. [Optional pacing](market-data-controls.md)
uses local intervals and cannot guarantee the broker’s changing quota.

## What is not verified

Except for the [Kiwoom paper reads](../brokers/kiwoom-paper-reads-2026-12-22.md),
everything about the real gateways: whether they accept these exact
requests, the KIS expiry time zone, the full set of status codes, rate
limits, agreement with Kiwoom's displayed prices, and KRX provenance.
See the [2026-11-05 ledger](../brokers/live-auth-transport-gates-2026-11-05.md).
Quote data is broker market data; its redistribution terms are not
established here.
