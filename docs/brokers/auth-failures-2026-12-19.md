# Token failures before a market-data request

Reviewed 2026-12-19 KST for #17. Offline policy and synthetic tests only.
No token, account, quote or order request was sent to a broker.
The wrapped Kiwoom row below was added after an authorized
[paper read on 2026-12-22](kiwoom-paper-reads-2026-12-22.md).

## Evidence and limits

- The [Kiwoom publisher catalog W1](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/c7a3d25449ed4b4238bef378780c41103c67b9e9/kiwoom/_data/kiwoom_api_spec.json#L107018-L107203)
  was rechecked against Git blob `15ee3a916d266a0e4c0a4f77e286e4ec9017ca84`.
  The catalog states the meanings of these codes across Kiwoom REST.
  It does not establish which HTTP status, field type or envelope a
  particular token endpoint actually returns.
- [KIS FAQ K20](https://apiportal.koreainvestment.com/api/forums/10000000-0000-0011-0000-000000000002/posts/7579a5e3-f157-4437-88e1-6f6a067eb6e2)
  associates `MCA00124` with paper credentials on the production origin.
  The [2026-11-05 evidence ledger](paper-environment-evidence-2026-11-05.md)
  pins the 2025-08-11 FAQ under K20, SHA-256 prefix `6911dcec7df7baec`.
  The portal did not return that document on recheck. K20 does not prove a
  token-endpoint envelope or establish that this is the only possible cause.

## Conditional failure handling

This section covers an attested HTTP 200 with an unambiguous failure body.
[ADR 0044](../decisions/0044-first-connection-gaps.md) later added DB and Toss
codes, HTTP errors, and a short code or field name in `detail`.
The public error has `stage="token"` and `delivery=RESPONSE_RECEIVED`.
No response message is copied to the error or diagnostic. The SDK neither
retries nor switches environments. The caller must check their environment,
application registration and credentials before deciding how to proceed.

| Broker | Required root fields | Public exception | Static reason |
| --- | --- | --- | --- |
| KIS | `rt_cd="1"`, `msg_cd="MCA00124"` | AuthenticationError | broker_environment_mismatch |
| Kiwoom | `return_code` 8030 or 8031 | AuthenticationError | broker_environment_mismatch |
| Kiwoom | Integer `return_code` 2 and `[8030:` as the first marker in `return_msg` | AuthenticationError | broker_environment_mismatch |
| Kiwoom | 8001, 8002 or 8020 | AuthenticationError | broker_credentials_rejected |
| Kiwoom | 8040 or 8050 | AuthenticationError | broker_device_authentication_failed |
| Kiwoom | 8010 | PermissionDenied | broker_ip_mismatch |
| Kiwoom | 1700, 1701 or 1702 | RateLimitExceeded | broker_rate_limit_exceeded |
| Kiwoom | 8104 | UnsupportedCapability | broker_paper_route_unsupported |

Kiwoom codes must be JSON integers. Only the broker's optional message
field (`return_msg` or `msg1`) may accompany those fields. Text is searched
only for the wrapped Kiwoom row, using the [ADR 0017 marker](../decisions/0017-broker-body-error-mapping.md).
That row also tolerates `token`, `token_type` and `expires_dt` when each is an
empty string or null. This is a conservative SDK rule tested offline. The
paper read did not establish the JSON type or field set. [ADR 0035](../decisions/0035-kiwoom-paper-orders.md) extended the rule to `return_code` 2 or 3
and the codes in this table. Any other wrapped code stays a schema error. A malformed failure, mixed success and error, or unknown failure
remains a schema error. KIS gateway status fields on a token success are
rejected. ADR 0017 quote mappings are unchanged, including Kiwoom 8031 invalidating the matching rejected quote lease.

For all candidate token parsers the library requires 1–8192 printable ASCII
characters without spaces before storing a bearer token. This is a local
header-safety restriction. LS codes are shown but never interpreted.

Run `python -m pytest -q tests/test_auth_failures.py tests/test_body_error_mapping.py`
with the local package on the import path.

## Process ownership

The [Toss OpenAPI schema](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json)
rechecked 2026-12-19 reports version 1.2.32, SHA-256 prefix `c5575957e7e6c898`.
A new token invalidates the previous token for the same client. A fork can
copy the parent's cached bearer and its locks while leaving the two token
registries unable to see each other's later requests.

All public clients bind to their creating process. An inherited client
fails with `ClientClosed("client_inherited_from_another_process")` before a
network operation or listing cache lookup. Closing in the child detaches
its copies of the credentials, token cache and market cache without
acquiring inherited client locks. No PID is included in diagnostics.

Use a single token owner per Toss client ID. Independent clients on separate
processes or machines, other SDKs and concurrent forks during a send remain
outside this check. There is no shared lock, token store or revocation
request. DB's prior-token acknowledgement still needs independent evidence
across processes. The simulated process-change tests do not establish that
forking a multithreaded Python application is safe.
