# Private credential and HTTPS foundation (not a live broker client)

This is an **implementation candidate for Issue #17**. Python can hold explicitly
supplied credentials and bearer tokens, construct evidence-scoped
KIS/Kiwoom/LS/DB/Toss example requests and implement a TLS-verified HTTPS send. **Nothing here is a
functional or verified public `fetch_ticker` API**. No actual service is
contacted by importing the package or running its CI. The experimental public
entry point that composes these pieces, still unverified against any gateway,
is described in [public-fetch-ticker.md](public-fetch-ticker.md) (ADR 0013).

The safe default is a **disabled** transport. This example is fully offline and
uses intentionally synthetic values that will never authenticate anywhere:

```python
from ktradelink._credential_runtime import (
    CredentialIdentity, CredentialPair, InMemoryCredentialProvider, InMemoryTokenCache,
)
from ktradelink._https_transport import (
    HttpsTransport, TransportError, TransportFailure, build_token_request,
)

identity = CredentialIdentity("kis", "live", "demo")  # Non-secret alias.
provider = InMemoryCredentialProvider()
provider.put(identity, CredentialPair("SYNTHETIC_KEY", "SYNTHETIC_SECRET"))
request = build_token_request(identity, provider)  # Only creates an in-memory request.

try:
    HttpsTransport().send(request)  # Network disabled unless separately enabled.
except TransportError as exc:
    assert exc.kind is TransportFailure.NOT_ENABLED
```

Do not paste actual credentials into source code, test files or ChatGPT/Claude
review materials. The credential provider does not search local storage or
read environment variables. A real caller would be responsible for secure
secret acquisition outside this repository. The in-memory token cache expects
explicit expiry and credentials; it never refreshes automatically. The private
KIS/Kiwoom/LS/DB/Toss token parser can read a synthetic publisher-example response and
save an explicitly scoped, expiring lease, but it does not contact a broker.
Token type must be explicit, and Kiwoom's return_code must be integer zero.
LS returns a relative lifetime in one of its two documented forms: the
example's `expires_in` JSON integer or the field table's `expire_in` decimal
string (mixed or duplicate forms fail). `scope` must be `oob`. The lease
expires that many seconds after the transport's own clock reading taken just
before the request write; the `now_ms` you pass only rejects an expiry that
has already passed (ADR 0011).
Only a response that `HttpsTransport.send` itself received can be saved
(`TokenFailure.UNATTESTED` otherwise), and a token from an earlier send never
replaces one from a later send (`TokenFailure.SUPERSEDED`). Offline tests reach
this path through a mocked HTTPS connection (`receive_token_response` in
`tests/conftest.py`).
DB and Toss (ADR 0015) also return a relative `expires_in`,
anchored the same way. [ADR 0044](../decisions/0044-first-connection-gaps.md) says which
differences from the documented token answers are accepted. Two DB facts are invisible in its
response: whether the app key is a production or demo key (they share one
origin), and whether the token was re-issued with its original, earlier
expiry. A DB lease is therefore saved only with
`db_production_key_acknowledged=True` and `db_no_prior_token_acknowledged=True`
(`TokenFailure.UNACKNOWLEDGED` otherwise), and a token this process already
received from an earlier send fails `TokenFailure.REISSUED`. Toss keeps one
valid token per client: in one process, Toss token sends are single-flight per
client id, and only the lease from the latest send that started writing can be
used for a Toss quote (`TOKEN_UNAVAILABLE` otherwise, also for a lease put in
by hand). Another process using the same DB app key or Toss client is not
visible.
KIS's sample expiry has no timezone information: `save_example_token_response`
requires an explicit `kis_expiry_timezone=datetime.timezone(...)` for a valid
KIS response. Do not guess this for production. Synthetic test offsets are not
publisher evidence. Missing timezone context fails without caching a token.

Wire headers and body cannot override the canonical builder's request. A
prepared request is rechecked against current credentials and, for quotes,
the exact current token immediately before connect and HTTP write. Rotation,
revocation or expiration requires rebuilding it; there is no automatic refresh.
The send-time clock is always the real UTC epoch in milliseconds. It is read
before connecting and again after the TLS handshake, so expiry during a slow
handshake is still detected. `HttpsTransport` takes no clock argument, at
construction or per call, so a network-enabled sender cannot be handed a
frozen or rolled-back time. Offline tests patch the module-private
`_wall_clock_ms` instead; that is test scaffolding, not an API. An invalid
clock reading fails with `INVALID_REQUEST` before anything is written.
Within one process, the provider and cache are lock-protected, and at most one
token send per provider and credential identity (for Toss: per client id) is
in flight. A second one
fails with `TOKEN_IN_FLIGHT` before connecting. Nothing coordinates across
processes: two processes sharing an app key can still invalidate each
other's tokens.

For a first opt-in contact with LS, use `tools/live_smoke_ls.py`
([guide](live-smoke-ls.md), ADR 0012). It enables `collect_diagnostics=True`,
which puts a redacted gateway status code and message into
`TransportError.diagnostic` for HTTP error responses. That setting is off by
default.

A production real HTTPS client would need a **separate reviewed authorization**
and explicit opt-in. Even then, six broker token request/response candidates
are currently encoded from publisher evidence; their real/paper acceptance is
unverified. LS (ADR 0010) uses a form token body and the t1102 quote. DB and
Toss (ADR 0015) use form token bodies and their PRICE / prices quotes. Meritz
requires [explicit device input](../brokers/meritz-ticker-2026-12-19.md) for its ticker. KIS
quote planner still uses older lowercase query keys while newer sample shows
uppercase; no gateway acceptance has been demonstrated. Responses are raw and
untrusted; the transport alone cannot establish exchange or time provenance.

### Failure semantics

The HTTPS transport uses a bounded **socket-operation** timeout, certificate
and hostname validation, no redirect following, no ambient proxy and no
automatic retry. This is not a total elapsed-time or DNS deadline: slow progress
can exceed the configured interval overall. Absolute cancellation remains a
production integration gate. TLS contexts do not enable SSLKEYLOGFILE logging.
Its delivery state differentiates `NOT_SENT`, `UNKNOWN` and `RESPONSE_RECEIVED`. A write error
or missing HTTP status could mean the server has already seen the request;
**never automatically replay a non-idempotent operation**. HTTP 401/403/429,
5xx, other statuses and oversized response bodies have static error kinds, not
error strings containing network messages, headers or payload bytes.

Note that `network_enabled=True` exists in the private code as an explicit
runtime opt-in. Its existence is **not** permission for automated CI, this
assistant or contributors to contact real broker systems. It should never be
used in tests with real brokerage origins. The internal request/response objects
contain sensitive data in memory by necessity; their `repr` is redacted but
callers must never dump their `__dict__`, fields, tracebacks with locals, or
memory. Python's memory model cannot erase already-created immutable strings.

See [ADR 0009](../decisions/0009-opt-in-credential-https-foundation.md),
[ADR 0015](../decisions/0015-db-toss-candidate-wire.md) (DB and Toss),
[dated evidence ledger](../brokers/live-auth-transport-gates-2026-11-05.md),
[ADR 0008](../decisions/0008-offline-auth-transport-contracts.md), and
[Issue #17](https://github.com/kisbi3/ktradelink/issues/17).
