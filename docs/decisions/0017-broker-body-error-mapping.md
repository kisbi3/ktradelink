# ADR 0017: Broker HTTP-200 body error and rate-limit mapping (KIS, Kiwoom, LS)

- Date: 2026-12-07 (Asia/Seoul)
- Status: **proposed for independent review; offline implementation**. Not
  live- or paper-verified. Merging this authorises no broker call,
  credential use, account access or order.
- Related: Issue #17. Supersedes ADR 0013 item 5 ("broker-native codes are
  not interpreted") and item 7 ("only a quote 401 drops the cached token")
  for the pinned KIS and Kiwoom HTTP-200 body codes listed below. Everything
  else in ADR 0005–0016 stays binding.
- Evidence:
  - [`docs/brokers/rate-limit-error-evidence-2026-11-05.md`](../brokers/rate-limit-error-evidence-2026-11-05.md)
    (§8, §9.2, §10 G-E1, G-E3, G-E5, G-E8, G-E16)
  - [`docs/brokers/paper-environment-evidence-2026-11-05.md`](../brokers/paper-environment-evidence-2026-11-05.md)
    (§10 G-P3, G-P4, G-P5)

## Context

ADR 0013 classified public `fetch_ticker` errors strictly by HTTP status
code (401, 403, 429, 5xx) and mapped every HTTP-200 response with a
non-success root status to `BrokerRejected("quote_status_not_success")`.
The 2026-11-05 rate-limit, error-code and paper-environment audits showed
that KIS and Kiwoom signal throttling, token rejection, environment
mismatch and paper-unsupported routes inside the JSON body rather than
through HTTP 429/401/403 alone:

- A KIS `EGW00201` or Kiwoom `1700`–`1702` throttle on HTTP 200 surfaced as
  `BrokerRejected` instead of `RateLimitExceeded`.
- A KIS `EGW00123` or Kiwoom `8005`/`8031`/`8103` token rejection on HTTP
  200 surfaced as `BrokerRejected` and left the rejected token in the
  client's cache until its expiry margin.
- Environment-mismatch codes (KIS `MCA00124`, Kiwoom `8030`) and Kiwoom's
  paper-unsupported code (`8104`) surfaced as generic `BrokerRejected`.

## Decision

1. **Pinned per-broker tables only (`src/ktradelink/_error_codes.py`).**
   First bind the response to the request and check any applicable transaction ID.
   Reject a conflicting symbol before allowing an error body to revoke a lease.
   When an HTTP-200 quote response fails the root status check in
   `_quote_status.status_failure`, the root JSON object is classified by
   `classify_quote_body_error(broker, root)` using that broker's own pinned
   table. Codes are **never** transferred across brokers (G-E1):

   | Broker | Field & exact type | Code | Public error (`stage="quote"`, `delivery=RESPONSE_RECEIVED`) | Drop cached token? |
   | --- | --- | --- | --- | --- |
   | KIS | `msg_cd` (`str`) | `"EGW00201"` | `RateLimitExceeded("broker_rate_limit_exceeded")` | No |
   | KIS | `msg_cd` (`str`) | `"EGW00123"` | `AuthenticationError("broker_token_expired")` | **Yes** |
   | KIS | `msg_cd` (`str`) | `"MCA00124"` | `AuthenticationError("broker_environment_mismatch")` | No |
   | Kiwoom | `return_code` (`int`, not `bool`) | `1700`, `1701`, `1702` | `RateLimitExceeded("broker_rate_limit_exceeded")` | No |
   | Kiwoom | `return_code` (`int`, not `bool`) | `8005`, `8031`, `8103` | `AuthenticationError("broker_token_rejected")` | **Yes** |
   | Kiwoom | `return_code` (`int`, not `bool`) | `8030` | `AuthenticationError("broker_environment_mismatch")` | No |
   | Kiwoom | `return_code` (`int`, not `bool`) | `8104` | `UnsupportedCapability("broker_paper_route_unsupported")` | No |
   | LS | `rsp_cd` (`str`) | *(none documented)* | `BrokerRejected("quote_status_not_success")` | No |

   A KIS success status with one of the three listed failure codes is
   internally inconsistent. Return `ResponseSchemaError("quote_status_conflict")`
   without a quote, cache eviction or automatic retry.

2. **Fail closed on everything else.** Missing, wrong-typed or unmapped
   codes fall back to `BrokerRejected("quote_status_not_success")` with
   `drop_token=False`. One narrow exception applies to Kiwoom quote responses
   ([#17 F4](https://github.com/kisbi3/ktradelink/issues/17#issuecomment-7933395521),
   2026-12-22). For integer `return_code=3` only, the first REST marker in
   a string `return_msg` must be exactly `[8005:` to select the existing
   8005 rejection. See the pinned [client](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/core/client.py#L84-L87)
   and [marker syntax](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/core/errors.py#L8-L26).
   Only ASCII digits in a three-to-five-digit bracketed code are considered.
   Bare numbers, WebSocket `CODE=`, other wrapped codes and other fields
   do not qualify. [ADR 0035](0035-kiwoom-paper-orders.md) later added wrapped 8031 and 8103, three
   `RC` codes and numeric refusal details for account and order requests. No upstream message is copied into any exception.
3. **In-body token drop with zero retries (G-E3, G-E5).** When a mapped
   body error has `drop_token=True` (KIS `EGW00123`, Kiwoom
   `8005` (including the wrapper above), `8031` or `8103`), `BrokerClient._decode` revokes that exact
   `request.bearer_lease` via `_drop_token` and raises `AuthenticationError`
   immediately. It **never** re-issues a token or retries the rejected
   quote inside the same call. Only a subsequent caller-initiated read
   can request a fresh token.
4. **Delivery semantics unchanged (G-E8).** Every HTTP-200 body error
   carries `delivery=DeliveryState.RESPONSE_RECEIVED` and `stage="quote"`.
   No public exception class implies that a non-idempotent resend is safe.
5. **Non-200 transport boundary unchanged.** `_https_transport.py` still
   discards non-200 response bodies when `collect_diagnostics=False`.
   Non-200 body classification for DB (`IGW00201` on 403/500) and Meritz
   (`EGW00200` on 500) is deferred until those brokers are enabled on the
   public path.

## Not verified (stated limits)

- **No quote mapping here is live- or paper-verified.** All tests use synthetic
  mocked-HTTPS responses. The Kiwoom token route has its own table in
  [token failures](../brokers/auth-failures-2026-12-19.md).
- Whether KIS returns `EGW00201`, `EGW00123` or `MCA00124` on HTTP 200 or
  on a non-200 status (403/500) in production/paper is not verified (G-E2).
  If a gateway returns them on a non-200 status, the existing HTTP-status
  mapping applies until non-200 body classification is added.
- Whether Kiwoom returns `return_code` as a string `"1700"` or wraps
  `8005` inside `return_code: 3` + `return_msg` on `ka10001` is unverified
  (G-E9); string status values still fail closed as `ResponseSchemaError`.
- LS has no documented REST throttle or token-invalid body code (G-E16).

## Consequences

- Callers of `fetch_ticker` on KIS and Kiwoom can distinguish documented
  rate-limit, token-expiry, environment-mismatch and paper-unsupported body
  errors without inspecting raw broker payloads.
- Existing `BrokerRejected` behaviour for unmapped codes and LS is
  unchanged.
- No new public exception classes are added to `ktradelink.__all__`.
