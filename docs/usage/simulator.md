# Offline ticker simulator

For user-supplied market snapshots and the read-only local SDK, see
[6개사 로컬 시세 재생](six-brokers.ko.md). This CLI focuses on fault injection.

Run these commands from an [installed checkout](README.md#2-installation--offline-verification).
The complete matrix needs the matching native extension. No key, account,
MAC address, server, clock service or network permission is required.

```bash
python tools/simulate_quotes.py --scenario all
python tools/simulate_quotes.py --broker kis --template paper --scenario quote-timeout --json
python tools/simulate_quotes.py --broker meritz --scenario reuse
```

Each broker gets an isolated in-memory lease cache and a virtual millisecond
clock. The simulator uses the [offline session](offline-auth-transport.md)
and existing Rust decoders. It does not exercise OAuth, TLS, public gateway
clients or real deadlines. The CLI additionally denies socket operations.
The default `live` template selects documented request shapes for all six
brokers. Even the Meritz example is entirely synthetic. The `paper` template
is limited to KIS and Kiwoom. Unsupported combinations remain blocked.

## Reading the result

A pass means the observed outcome and attempt counts matched the script.
For example, `quote-timeout` spends 3,000 virtual milliseconds on issuance
and 2,000 on the quote. The latter reaches the shared 5,000 ms budget and
reports `may_have_been_sent` in the simulated quote stage. No data is returned.
`elapsed_ms` totals simulated work and excludes the gaps between explicit reads.
`--json` emits one JSON Lines record per scenario with no quote data or payload.
Exit codes are 0 for expected results, 1 for unexpected results (including
a required native decoder missing), 2 for blocked-only runs or invalid options.

| Scenario | Expected observation |
| --- | --- |
| `reuse` (default) | Three reads. The second reuses the first lease, the third follows expiry. |
| `auth-denied`, `auth-disconnect`, `auth-timeout` | No quote attempt or cached lease. |
| `quote-timeout`, `disconnect` | Ambiguous delivery, one quote attempt. |
| `malformed` | The decoder rejects malformed JSON. |
| `mismatch` | The scripted response belongs to another request. The transport rejects it before decoding. |
| `unauthorized` | The second read returns HTTP 401 and revokes the lease. A third, explicitly scripted read issues a new one. |
| `throttled`, `unavailable` | HTTP 429 or 503, without a retry. |

These HTTP failures and lease durations are test inputs, not observed broker
policies. No step automatically retries. A script can explicitly request
another read. The mismatch case tests plan binding, not a broker's ability to
echo a symbol. The [ticker ledger](../brokers/six-broker-ticker-decoders.md)
and [identity checks](../brokers/ticker-identity-2026-12-19.md) cover the
publisher fields behind the fixtures. The library does not infer exchange
provenance, time or redistribution rights from a successful simulation.

## Custom developer script

The private module allows synthetic steps with an explicit gap and auth and
quote durations. An auth fault requires a cold lease. No raw response injection
or credentials are accepted.

```python
from ktradelink._simulator import Fault, QuoteSimulator, Step

sim = QuoteSimulator("kiwoom", environment="paper", timeout_ms=100, lifetime_ms=200)
assert sim.read(Step(auth_ms=80, quote_ms=20)).outcome == "simulated_timeout"
assert sim.read(Step(Fault.THROTTLED)).auth_attempts == 0
assert sim.read(Step(advance_ms=200)).auth_attempts == 1
```
