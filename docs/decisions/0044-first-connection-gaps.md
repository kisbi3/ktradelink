# ADR 0044 — First connection to KIS, LS, DB and Toss

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The first real requests to Kiwoom and
Meritz failed on details no document had settled. The maintainer asked for the other four to be checked for the same
problems before a key exists. **Nothing here has met one of their servers.**

## What had gone wrong, and where else it could

| First real answer | Same risk found in the code for |
| --- | --- |
| Meritz sent a web page to a client without a name | KIS, LS, DB, Toss sent no name either |
| Meritz's token had other fields and types than documented | LS, DB, Toss refused any difference |
| Kiwoom and Meritz refusals gave no cause | All four gave none for an HTTP error |
| Kiwoom and Meritz sent empty book ranks | KIS and DB, and the LS decoder, refused them |

## Decision

- **Name.** KIS, LS, DB and Toss requests carry the same `accept: */*` and `user-agent: python-http-client/3` as
  Meritz. KIS's client sends both headers, and DB's SDK uses a library that names itself. Kiwoom answered without them, so
  its requests stay as verified. Only Meritz lets the caller choose the name.
- **Token.** LS, DB, Toss and Meritz are read by one rule: a usable `access_token`, a bearer type if one is named,
  and one lifetime. `expires_in` may be an integer or a digit string, and LS and DB may call it `expire_in`. Other
  fields are ignored. An error field, a `rsp_cd` or `code` that is not a success, and two different
  lifetimes still refuse the token. This replaces the exact shapes in [ADR 0010](0010-ls-t1102-candidate.md)
  and [ADR 0015](0015-db-toss-candidate-wire.md). Their expiry, re-issue and acknowledgement rules are unchanged.
- **Cause.** `detail` names the token field that failed, for every broker. For KIS, LS, DB and Toss the body of an HTTP
  error is now read once, bounded, for a published code. The code can appear in `detail`, a message never does.

| Broker | Code | Result |
| --- | --- | --- |
| DB | `IGW00102` to `IGW00105` | `broker_credentials_rejected` |
| DB | `IGW00121`, `IGW00122`, `IGW00123` on a quote | Token rejected or expired, and dropped |
| DB | `IGW00201` | `broker_rate_limit_exceeded` |
| DB | `IGW00303`, `IGW40342` | `broker_ip_mismatch`, `broker_permission_denied` |
| DB | Other `IGW40xxx`, except with HTTP 403 or 429 | `broker_request_rejected` |
| KIS | `EGW00201`, `EGW00123`, `MCA00124` | As for HTTP 200 in [ADR 0017](0017-broker-body-error-mapping.md) |
| Toss | `invalid_client`, `access_denied` | `broker_credentials_rejected`, `broker_ip_mismatch` |
| Toss | `expired-token`, `invalid-token`, `token-revoked`, `rate-limit-exceeded`, `stock-not-found` | By name |

  HTTP 429 stays a rate limit and HTTP 403 a denied access, whatever general request code comes with them.
  A code that rejects the token still drops it under HTTP 429, so the caller's next call gets a new one.
  LS publishes no code for a throttle or a rejected token, so its codes are shown and never interpreted. HTTP 401 on a
  quote always drops the token. **Nothing is retried.**
- **Web page.** An HTTP 200 answer that starts with `<` is `broker_answered_with_web_page` at every broker. The exception is an
  order: a page does not prove that it was refused, so an order keeps its schema error.
- **Empty ranks.** A trailing run of zero price and zero size adds no levels at any fixed-depth broker. Either side
  can be empty. A gap, or a zero price with a size, is still refused. For KIS, LS and DB this is an inference from the
  two brokers seen. Rebuild the native extension: an older build stops with `native_decoder_unavailable`.
- **Toss asks.** Its schema puts the lowest ask first, its own examples the highest. A side that falls as a whole is
  turned around. Any other disorder is refused.

## Checked and left alone

- KIS and Kiwoom token shapes. Kiwoom's is verified, KIS's matches its samples.
- Number formats of the domestic quotes, which differ by broker and are published with examples.
- DB re-issues a token for 24 hours and cannot be told apart by its answer, so the acknowledgement stays.
