# ADR 0018: Experimental public `fetch_ticker` for DB and Toss

- Date: 2026-12-07 (Asia/Seoul)
- Status: **proposed for independent review; offline implementation**. Not
  live- or paper-verified. Merging this authorises no broker call,
  credential use, account access or order. Every capability stays
  `documented_candidate`.
- Related: Issue #17; builds on ADR 0013 (public `fetch_ticker`), ADR 0015
  (DB and Toss candidate token/quote wires), PR #35 (DB root `rsp_cd`
  required in native decoder), ADR 0016 (six-character uppercase
  alphanumeric symbols) and ADR 0017 (body error mapping). Meritz stays
  blocked.

## Context

ADR 0015 implemented the offline DB and Toss token/quote `WireRequest`
builders and token codecs, and PR #35 closed the blocking DB decoder gate
by requiring exact root `rsp_cd == "00000"`. Enabling DB and Toss on the
public `ktradelink.connect(...).fetch_ticker(symbol)` surface now requires:

1. Exposing DB's two ADR 0015 caller acknowledgements on `connect()`.
2. Enforcing a negative native-decoder preflight for DB so an older
   `CONTRACT_VERSION=2` native build that still accepted a missing `rsp_cd`
   is rejected before any network call (closing PR #35 review item L1).
3. Handling Toss's `result`/`error` JSON envelope (no `rt_cd`/`rsp_cd`
   field) and rejecting ambiguous responses where both `result` and `error`
   appear at the root.

## Decision

1. **Capabilities.** `db` (`live`) and `toss` (`live`) become
   `documented_candidate` for `fetch_ticker` on KRX. `db` (`paper`), `toss`
   (`paper`) and all of `meritz` remain `unsupported`. Nothing is
   `supported`.
2. **DB acknowledgements on `connect()`.** Two keyword-only boolean
   parameters are added to `ktradelink.connect()`:
   - `db_production_key_acknowledged: bool = False` — caller states that
     the DB app key is a production key (ADR 0015 gate 2: live and demo
     share one REST origin).
   - `db_no_prior_token_acknowledged: bool = False` — caller states that no
     unexpired token existed for this app key when connecting (ADR 0015
     gate 3: DB re-issues the same token with its original expiry).
   - Both must be exact `bool` (`InvalidParameter("flags_must_be_bool")`).
   - When `broker == "db"` and `allow_network=True`, both must be `True` or
     `connect()` raises `UnsupportedCapability("db_acknowledgements_required")`.
   - For any broker other than `"db"`, passing `True` for either flag raises
     `InvalidParameter("db_acknowledgements_only_for_db")`.
   - `BrokerClient._issue_token` forwards both flags to
     `save_example_token_response` for DB only. If DB returns a previously
     observed token digest in the same process, `TokenFailure.REISSUED`
     still fails closed as `ResponseSchemaError`.
3. **DB negative decoder preflight (PR #35 L1).** `_decoder_preflight("db")`
   verifies both:
   - positive decode: `{"rsp_cd":"00000","Out":{"Prpr":"72000"}}` yields a
     `Ticker` with `last == Decimal("72000")` and `volume is None`;
   - negative decode: `{"Out":{"Prpr":"72000"}}` (missing `rsp_cd`) is
     rejected by the installed native module. An older native build fails
     preflight with `UnsupportedCapability("native_decoder_unavailable")`
     before any token or quote request is sent.
4. **Toss envelope validation.** Toss OpenAPI 1.2.28 uses `{"result": [...]}`
   with no status code field, and states `result` and `error` never
   co-occur:
   - If `"error"` and `"result"` both appear at the root:
     `ResponseSchemaError("quote_ambiguous_result_and_error")`.
   - If `"error"` appears without `"result"`:
     `BrokerRejected("quote_status_not_success")`.
   - If `"result"` is missing or not a JSON array:
     `ResponseSchemaError("quote_status_missing")` /
     `ResponseSchemaError("quote_status_invalid")`.
   - `_decoder_preflight("toss")` checks `last == Decimal("72000")` and
     `volume is None`.
   - Toss's single-token-per-client rules in `_https_transport` (ADR 0015)
     remain active unchanged; `TokenFailure.SUPERSEDED` maps to
     `TransportError` (`stage="token"`, `delivery=RESPONSE_RECEIVED`).
5. **Symbols.** Under ADR 0016, both DB and Toss accept six-character
   uppercase ASCII `[0-9A-Z]` symbols verbatim (`005930`, `0000D0`,
   `0101N0`) and reject lowercase, prefixes, suffixes and non-ASCII.

## Not verified (stated limits)

- **Nothing here is live- or paper-verified.** All tests use mocked HTTPS
  and synthetic fixtures.
- DB HTTP 403/500 error bodies (`IGW00201`, `IGW0012x`) are still
  classified by HTTP status only (`PermissionDenied` / `BrokerUnavailable`)
  because `_https_transport` does not read non-200 bodies when diagnostics
  are off.
- Toss IP allow-listing, rate-limit headers (`X-RateLimit-*`) and
  cross-process token invalidation remain unverified at the gateway.
- Neither DB nor Toss fills `Ticker.volume`, `Ticker.timestamp` or
  `Ticker.retrieved_at`.
