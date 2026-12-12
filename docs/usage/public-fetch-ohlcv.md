# Bounded daily candles with fetch_ohlcv

Kiwoom REST is the only `documented_candidate` for this method. The live and
paper settings select distinct hosts. Both have only been tested with mocked
HTTPS. Build the [native extension](rust-core-foundation.md) at contract 4
with the matching SDK. Earlier extension versions fail the native check.

## Try the interface offline

The example keeps networking disabled. The dates are consecutive Seoul
midnight labels for November 2 and 3, 2026. November 4 is excluded.

```python
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import ktradelink as kt


def midnight_ms(day):
    local = datetime(2026, 11, day, tzinfo=ZoneInfo("Asia/Seoul"))
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return (local.astimezone(UTC) - epoch) // timedelta(milliseconds=1)


with kt.connect(
    "kiwoom", environment="paper",
    credentials=kt.Credentials("SYNTHETIC_KEY", "SYNTHETIC_SECRET"),
) as client:
    cap = next(c for c in client.capabilities if c.method == "fetch_ohlcv")
    assert cap.state == "documented_candidate"
    try:
        bars = client.fetch_ohlcv(
            "005930", "1d", since=midnight_ms(2), until=midnight_ms(4),
            adjustment="adjusted", venue="KRX", session="regular", limit=2,
        )
    except kt.NetworkDisabled as exc:
        assert exc.delivery is kt.DeliveryState.NOT_SENT
    else:
        raise AssertionError("Expected the default network gate")
```

## What the call means

- Use six ASCII digits. Supply `since` and `until` as integer UTC milliseconds.
  The half-open range includes a bar when its Seoul midnight timestamp is
  at least `since` and strictly below `until`. An interval without a midnight
  returns `()` without fetching. Missing or reversed bounds raise `InvalidParameter`.
- The result is an immutable `tuple[Candle, ...]`, oldest first. `limit` caps
  the earliest rows. With the example bounds, even `limit=1` requests prices
  adjusted as of November 3 and returns only November 2. A later base date
  can change earlier prices. Raw, intraday and composite requests are blocked.
- The single page must establish every calendar label needed for the output.
  A Friday-to-Monday query including both dates normally has weekend gaps.
  Expect `IncompleteMarketData` in that case. An empty page has the same
  outcome. There is no automatic follow-up call or partial return.
- Invalid source data anywhere on the page raises `ResponseSchemaError`,
  including a mismatched API ID, a missing symbol echo, a duplicate date
  or a row after the requested base date. No malformed row is trimmed away.
- `timestamp` is a date label. `close` holds the provider's current bar price.
  `complete`, `source_timestamp` and `retrieved_at` remain `None`. Do not
  assume that the last returned bar is final. No holiday data is synthesized.
- [Client safety and errors](public-fetch-ticker.md) apply. A network-enabled
  call can issue one token request and one chart request. Nothing retries.
  Requests across calls are not rate scheduled. No gateway, account or order
  authorization is implied by this guide.

See [ADR 0022](../decisions/0022-bounded-regular-daily.md) and the
[route evidence](../brokers/daily-regular-ohlcv-2026-12-12.md).
