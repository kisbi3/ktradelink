# KIS and Kiwoom pre-connection decisions · 2026-12-19 KST

For #58, reviewed publisher material and exercised synthetic inputs only.
No credentials, token requests, broker data or accounts. These are
documentation-based candidates. Acceptance by either gateway is unverified.

## KIS ticker

Reviewed KIS open-trading-api at `f098dc73cd418042d74f3c09c8dc6b80ee50f6a0`.

- [Ticker example, lines 59–71](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_price/inquire_price.py#L59-L71),
  blob `bb6ab22df57b1a5d14fab861f6c1d29272872a84`. Both demo and real use
  FHKST01010100. The query sends `FID_COND_MRKT_DIV_CODE=J` for KRX and
  `FID_INPUT_ISCD` with the unchanged short code.
- [Request helper, lines 442–476](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/kis_auth.py#L442-L476),
  blob `0e722d6f3253033efe3cf2b99845397b2b329655`. It forwards query keys
  unchanged and sets `custtype=P` for regular customers and `tr_cont` to
  the empty continuation argument on this read. Partner routing is excluded.

The SDK and the independent operator check now agree with this example.
This supersedes the lowercase ticker keys and missing public headers
recorded in [the November ledger](live-auth-transport-gates-2026-11-05.md).
It does not show that lowercase keys actually fail or that the returned
quote came from KRX. The separate order-book request already uses the
uppercase selectors and its own TR. No automatic alternate request.

## KIS token lifetime

The [KIS token checker](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/auth/auth_token/chk_auth_token.py#L26-L49),
blob `52cda980ee866f250d06a5ab5227200b223dc1a8`, names the seconds and
absolute expiry fields. The [OAuth portal table](https://apiportal.koreainvestment.com/apiservice-apiservice%3F/tryitout/H0STCNT0)
describes `expires_in` as Number in seconds. It documents a 24-hour
validity period and possible return of the previous token within six
hours. No immutable portal revision was visible. See also the
[SDK reuse note](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/kis_auth.py#L220).

Neither field establishes the time zone of `access_token_token_expired`.
Require that date and the caller's confirmed fixed offset as before.
When `expires_in` is also present, cap reuse by the earlier of the
absolute expiry and the attested start of the token request write plus
the stated seconds. A replayed token can already be partway through its
life. The SDK conservatively accepts only positive JSON integers up to
86,400 for this cap. Malformed values fail before caching. The older
absolute-only example remains accepted. No lifetime or zone is inferred.
The relationship between the two fields on a reused token is unverified.
