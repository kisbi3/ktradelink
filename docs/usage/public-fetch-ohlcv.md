# Bounded daily candles with fetch_ohlcv

Kiwoom REST is the only `documented_candidate` for regular-session bars. Kiwoom and Meritz live offer
bars with later trades with the same call, `session="extended"`, described [below](#extended-bars). The live and
paper settings select distinct hosts. On paper, [one closed bar](../brokers/kiwoom-paper-reads-2026-12-22.md)
matched the broker's KRX chart. The live host has only been tested with mocked
HTTPS. Build the [native extension](rust-core-foundation.md) at contract 7
with the matching SDK. Earlier extension versions fail the native check.

## Try the interface offline

The example keeps networking disabled. November 1, 2026 is a Sunday.
A Sunday-only query needs no network. Adding Monday requires a broker
response, so the default network gate stops the second query.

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
    assert client.fetch_ohlcv(
        "005930", since=midnight_ms(1), until=midnight_ms(2), adjustment="adjusted",
    ) == ()
    try:
        client.fetch_ohlcv(
            "005930", "1d", since=midnight_ms(1), until=midnight_ms(4),
            adjustment="adjusted", venue="KRX", session="regular", limit=2,
        )
    except kt.NetworkDisabled as exc:
        assert exc.delivery is kt.DeliveryState.NOT_SENT
    else:
        raise AssertionError("Expected the default network gate")
```

## What the call means

- Kiwoom ka11081 requires volume and it is returned as received, including zero.
  Kiwoom can send `4294967295` when the true volume is larger
  ([ADR 0033](../decisions/0033-kiwoom-volume-saturation.md)). Rebuild the native
  extension, since an older build fails the preflight.

- Use six ASCII digits. Supply `since` and `until` as integer UTC milliseconds.
  The half-open range includes a bar when its Seoul midnight timestamp is
  at least `since` and strictly below `until`. An interval without a midnight
  or with only known closures returns `()` without fetching. Missing or
  reversed bounds raise `InvalidParameter`.
- The result is an immutable `tuple[Candle, ...]`, oldest first. `limit` caps
  the earliest rows. With the example bounds, even `limit=1` requests prices
  adjusted as of November 3 and returns only November 2. A later base date
  can change earlier prices. Raw, intraday and composite requests are blocked.
- Known KRX closures in 2020–2027 are skipped when counting required dates.
  Outside that range, even weekend labels still need a bar. A closing date
  at the end of the window stays the adjustment base. Changing `limit` or
  skipping closed dates never moves that base.
- One page must contain every required bar up to the cap. The SDK never
  assumes a missing weekday is a suspension or an unlisted period. It
  returns no partial data and never follows a continuation key.
- Invalid source data anywhere on the page raises `ResponseSchemaError`,
  including a mismatched API ID, a missing symbol echo, a duplicate date
  or a row on a known closure or after the requested base date. This also
  applies to older rows and those past the output cap.
- `timestamp` is a date label. `close` holds the provider's current bar price.
  `complete`, `source_timestamp` and `retrieved_at` remain `None`. Do not
  assume that the last returned bar is final. No holiday data is synthesized.
- [Client safety and errors](public-fetch-ticker.md) apply. A network-enabled
  call can issue one token request and one chart request. Nothing retries.
  Client [pacing](market-data-controls.md) is optional. No gateway, account or order
  authorization is implied by this guide.

## Worked windows

All bounds below are Seoul midnights. In each example `until` is exclusive.

| Since | Until | Limit | Required dates if the page is valid |
| --- | --- | --- | --- |
| Fri 2026-10-30 | Wed 2026-11-04 | 2 | Oct 30 and Nov 2. A missing Monday raises an error even if Tuesday appears. |
| Fri 2025-10-03 | Fri 2025-10-10 | None | None. The entire interval is closed. |
| Thu 2026-07-16 | Tue 2026-07-21 | None | Jul 16 and Jul 20. Jul 17 is a holiday in 2026. |
| Fri 2026-10-30 | Mon 2026-11-02 | None | Only Oct 30. The adjustment base remains Nov 1. |

## Extended bars

`fetch_ohlcv("005930", since=..., until=..., adjustment="adjusted", session="extended")` returns KRX
bars that include trades after the regular session. The call is the same at Kiwoom and Meritz, and
[almost every compared bar](../brokers/daily-sessions-2026-12-23.md) was equal. At Meritz the default
`session="regular"` raises `UnsupportedCapability`, so the two never mix silently. The interval,
closure, `limit` and coverage rules above apply, with these differences at Meritz:

- One call spans at most one year. A longer range raises `InvalidParameter`.
- The response names no symbol, so the SDK cannot check it.
- `limit` caps the result only. The request always covers the whole interval.

With `session="extended"`, `venue` selects the market at both brokers:

- `"KRX"` is the default.
- `"NXT"` has the bars of NXT. A share can lack days there or be absent, so **missing days are not an error**.
  For an absent share Kiwoom gives `()` and Meritz raises `BrokerRejected` with `IGW50002`.
- `"BROKER_COMPOSITE"` has both markets combined by the broker, with a `scope_description`.

With `session="regular"`, any market but KRX raises `UnsupportedCapability`.
See [ADR 0052](../decisions/0052-one-extended-daily-bar.md).

## Reading page errors

| Exception | Reason | Meaning |
| --- | --- | --- |
| `IncompleteMarketData` | `daily_more_pages_indicated` | The page lacks a required label and has a valid continuation hint. A later page may or may not contain the missing bar. |
| `IncompleteMarketData` | `daily_coverage_unproven` | A required label is missing and the response gives no usable indication of more data. |
| `ResponseSchemaError` | `daily_continuation_invalid` | Continuation headers conflict or the key fails validation. |
| `ResponseSchemaError` | `daily_bar_on_closure` | A row contradicts a scheduled closure. Check the schedule and source before using it. |

The [closure evidence](../brokers/krx-regular-closures-2026-12-12.md)
lists the dates and limitations. Developers can exercise synthetic
multi-page scripts with `python -m pytest -q tests/test_daily_replay.py`
after installing the native extension. Only the private fixture runner
combines pages. The public method always sends at most one chart request.

See [ADR 0022](../decisions/0022-bounded-regular-daily.md) and the
[route evidence](../brokers/daily-regular-ohlcv-2026-12-12.md).
