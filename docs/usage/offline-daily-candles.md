# Offline daily candles

The private planner and decoder accept one caller-supplied page of synthetic
JSON. The result is an oldest-first tuple of `ktradelink.models.Candle`.
No HTTP, authentication, continuation or public `fetch_ohlcv` is involved.
Rebuild the optional native extension at the same revision to pick up
the date and summary checks. The native function signatures are unchanged.

## Run a synthetic example

In an active virtual environment at the repository root, install the Python
package and build the optional native extension.

```bash
python -m pip install -e ".[dev]" "maturin==1.16.0"
python -m maturin develop --locked --release --manifest-path bindings/python/Cargo.toml
python -m pytest -q bindings/python/tests/test_candle_plan_bridge.py
```

```python
import json
from decimal import Decimal
from ktradelink._candle_plan import (
    decode_offline_daily_candle_response,
    plan_daily_candle_request,
)

plan = plan_daily_candle_request(
    "ls", "005930", environment="live", adjustment="raw",
    since="2026-10-28", until="2026-10-29", limit=1,
)
data = {
    "rsp_cd": "00000",
    "t8451OutBlock": {"shcode": "005930"},
    "t8451OutBlock1": [{
        "date": "20261028", "open": "100", "high": "105", "low": "98",
        "close": "101.50", "jdiff_vol": 0,
    }],
}
bar, = decode_offline_daily_candle_response(plan, http_status=200, json_text=json.dumps(data))
assert bar.close.as_tuple() == Decimal("101.50").as_tuple()
assert bar.volume == 0 and bar.complete is None
assert bar.timestamp == 1_793_113_200_000  # 2026-10-27 15:00 UTC
```

## Single-page constraints

| Candidate | Configuration | Date labels | Adjustment | Limit |
| --- | --- | --- | --- | --- |
| Kiwoom REST `ka10081` | live or paper | `until` only | adjusted | unavailable |
| LS `t8451` | live | `since` and `until` | raw or adjusted | 1–500, default 500 |
| DB `CHARTDAY` | live | `since` and `until` | raw or adjusted | unavailable |

All plans require `1d`, `regular` and KRX context. KIS, Toss and Meritz
remain blocked under [ADR 0019](../decisions/0019-offline-daily-candle-plans.md).
The environment is a request label. The actual session, exchange, adjustment
and response origin remain unverified.

The SDK permits session dates equal to the supplied boundary dates. Any row
strictly before `since` or after `until`, any excess LS rows or any
mismatch with the requested provenance rejects the whole page with
`OfflineResponseRejected`. No rows are dropped to make a response fit.
These are checks on the private request template's calendar labels.
They establish neither gateway inclusivity nor the future public history
query semantics. An empty tuple or a short page gives no completeness
guarantee.

The [native decoder](../decisions/0020-rust-daily-candle-decoders.md)
sorts by date and rejects duplicate dates and invalid OHLC data. A supplied
LS summary must be an object and its `shcode`, if present, must match.
Seoul midnight on `1970-01-02` is the earliest nonnegative session anchor.
The SDK preserves zero volume and leaves absent DB volume as `None`.
For Kiwoom ka10081, a [saturated volume](../decisions/0033-kiwoom-volume-saturation.md)
of `4294967295` rejects the whole page as `trde_qty: SaturatedVolume`.

[Publisher evidence and recheck](../brokers/candle-evidence-2026-11-05.md)
· [Value model](value-models.md)
