# Meritz read-only ticker candidate

Checked on 2026-12-19 KST for #17. This updates the transport block in the
[earlier research](live-auth-transport-gates-2026-11-05.md). Only synthetic
TLS, token and price responses have been exercised.

## Publisher evidence

The publisher repository is pinned to
[9195cdcf](https://github.com/meritz-securities/open-api/tree/9195cdcfbec8e27934f39a688c288837a40c9fe9).
The portal is authoritative. No immutable revision was visible on the
[usage page](https://openapi.imeritz.com/howto-use).

| Source | Observed contract |
| --- | --- |
| [README L155](https://github.com/meritz-securities/open-api/blob/9195cdcfbec8e27934f39a688c288837a40c9fe9/README.md#L155), blob `b8a79f182ccbfea05138da80281ad51db849295f` | Production accounts only. No paper account. |
| [OpenAPI 2026-12-07](https://github.com/meritz-securities/open-api/blob/9195cdcfbec8e27934f39a688c288837a40c9fe9/openapi.json), blob `f09edfce53c5893472bb594dcb5b482190a0141e` | Server `https://openapi.imeritz.com:9443`. Operations `oauth2_token` and `market_prices`. Quote `x-tps` 10. |
| [Reference client](https://github.com/meritz-securities/open-api/blob/9195cdcfbec8e27934f39a688c288837a40c9fe9/meritz/core/client.py), blob `21369db768bbc42986500d8e664446e9efbc6f44` | Lines 24–26 and 555–562 identify throttle, rejected token and business errors. Lines 238–277 and 355 show the token form and quote headers. |
| [Ticker portal evidence](ticker-identity-2026-12-19.md) | Quote status, echo and integer prices. A successful empty result must not be accepted as a quote for a known code. |

## Local acceptance rules

- Form POST to `/oauth2/token` with grant type `client_credentials`,
  `client_id`, `client_secret` and scope `login`. Require an attested HTTP 200
  with `access_token` and `expires_in`. A `token_type` other than bearer is refused.
  Other fields are ignored since the [first live answer](meritz-reads-2026-12-22.md#first-live-token-answers).
  The schema describes decimal digits in a string.
  Its example uses an integer. Accept both forms with a 1–604800 second local
  bound, rejecting signs, fractional values, padding and leading zeros. Count
  from the send clock. No assumed expiry. A broker could return extra fields
  or different reissue semantics, neither of which has been tested.
- GET `/market/v1/prices` uses only `mrkt_div_code=J` and the six-character
  `iscd`. Supply a Bearer header and an explicit `mac_address` header.
  Token and quote requests also carry `accept` and `user-agent`, see the
  [live finding](meritz-reads-2026-12-22.md#first-live-token-answers).
  Device input is twelve uppercase hexadecimal characters from the operator.
  KTradeLink never discovers it. The actual device identifier goes to Meritz
  when a quote is sent. It is absent from the URL, token form, repr and errors.
- Require HTTP 200, `rsp_cd` equal to `0000` (or
  [damaged by NUL bytes](meritz-reads-2026-12-22.md#damaged-success-code)) and `data.shrn_iscd` matching
  the requested symbol. The selector requests KRX but cannot prove venue.
  Time, entitlement, coverage and redistribution remain unverified.
- Recognize only bounded, unambiguous HTTP 500 error bodies with a root
  `rsp_cd` and optional strings `rsp_msg` and `rsp_sub_msg`. Discard both messages. Malformed,
  duplicate, truncated or mixed HTTP 500 responses remain server failures.
  Interpret a quote refusal on HTTP 200 using the same pinned codes.
  `EGW00121` and `EGW00123` invalidate only the rejected quote lease.
  `EGW00200` is classified as throttling. The
  [historical note on conflicting codes](rate-limit-error-evidence-2026-11-05.md)
  is still relevant. `EGW00201` is also throttling since the
  [2026-12-22 check](meritz-reads-2026-12-22.md). Do not infer a limit from text.
  No status causes automatic retry.
- Optional local pacing reserves 100 ms per quote and 1000 ms per token
  attempt for this client. The latter is local policy. Neither interval
  establishes an account quota or coordination across applications.

Reproduce with `python -m pytest -q tests/test_meritz_wire.py tests/test_meritz_client.py`.
