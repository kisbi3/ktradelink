"""Kiwoom ka11081. One adjusted regular-session page, no inferred holidays.

The legacy offline candle plans have no wire authority here (ADR 0022).
"""

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ktradelink._request_plan import (
    AuthRequirements,
    QuotePlanUnavailable,
    _checked_symbol,
    _origin,
    authentication_requirements,
)
from ktradelink.errors import DeliveryState, IncompleteMarketData, ResponseSchemaError
from ktradelink.models import Candle

API_ID = "ka11081"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class RegularDailyPlan:
    """Immutable public request values. Only last_day travels as base_dt."""

    broker: str
    environment: str
    symbol: str
    venue: str
    since_ms: int
    until_ms: int
    limit: int | None
    first_day: date
    last_day: date
    method: str
    origin: str
    path: str
    query: tuple[tuple[str, str], ...]
    public_headers: tuple[tuple[str, str], ...]
    json_body: str
    auth: AuthRequirements


def plan_regular_daily(
    broker: str, symbol: str, *, venue: str, environment: str,
    since_ms: int | None, until_ms: int | None, limit: int | None,
) -> RegularDailyPlan | None:
    """Return None only for a valid half-open interval containing no KST midnight."""
    if (type(broker) is not str or broker != "kiwoom" or type(venue) is not str
            or venue != "KRX" or type(environment) is not str):
        raise QuotePlanUnavailable("Regular daily route unavailable")
    origin = _origin(broker, environment)
    _checked_symbol(broker, symbol)
    if (type(since_ms) is not int or type(until_ms) is not int or not 0 <= since_ms < until_ms
            or (limit is not None and (type(limit) is not int or limit < 1))):
        raise QuotePlanUnavailable("Invalid daily interval or limit")
    try:
        seoul = ZoneInfo("Asia/Seoul")
        start = (_EPOCH + timedelta(milliseconds=since_ms)).astimezone(seoul)
        last = (_EPOCH + timedelta(milliseconds=until_ms - 1)).astimezone(seoul).date()
        first = start.date()
        if start.time() != time.min:
            if first == last:
                return None
            first += timedelta(days=1)
    except (OverflowError, ValueError, KeyError):
        raise QuotePlanUnavailable("Unrepresentable daily interval") from None

    return RegularDailyPlan(
        broker=broker, symbol=symbol, environment=environment, venue=venue,
        since_ms=since_ms, until_ms=until_ms, limit=limit, first_day=first, last_day=last,
        method="POST", origin=origin, path="/api/dostk/chart", query=(),
        public_headers=(
            ("content-type", "application/json;charset=UTF-8"), ("api-id", API_ID),
            ("cont-yn", "N"), ("next-key", ""),
        ),
        json_body=json.dumps({
            "stk_cd": symbol, "base_dt": last.strftime("%Y%m%d"), "upd_stkpc_tp": "1",
        }, separators=(",", ":")),
        auth=authentication_requirements(broker, environment=environment),
    )


def select_daily(
    plan: RegularDailyPlan, page: tuple[Candle, ...],
) -> tuple[Candle, ...]:
    """Check the whole decoded page before proving the requested prefix.

    No calendar expansion. At most a page of dates is inspected, even for
    very wide ranges. A missing date cannot be presumed a holiday.
    """
    received = DeliveryState.RESPONSE_RECEIVED
    previous = -1
    offset = 0
    if type(page) is not tuple:
        raise ResponseSchemaError("daily_page_invalid", delivery=received, stage="quote")
    for bar in page:
        if (type(bar) is not Candle or bar.broker != plan.broker or bar.venue != plan.venue
                or bar.symbol != plan.symbol or bar.adjustment != "adjusted"
                or bar.session != "regular" or bar.timeframe != "1d" or bar.volume is None
                or bar.low <= 0 or bar.info or bar.scope_description is not None
                or bar.complete is not None or bar.retrieved_at is not None
                or bar.source_timestamp is not None):
            raise ResponseSchemaError("daily_provenance_mismatch", delivery=received, stage="quote")
        if not previous < bar.timestamp < plan.until_ms:
            raise ResponseSchemaError("daily_page_dates_invalid", delivery=received, stage="quote")
        previous = bar.timestamp
        if bar.timestamp < plan.since_ms:
            offset += 1

    required = (plan.last_day - plan.first_day).days + 1
    if plan.limit is not None:
        required = min(required, plan.limit)
    bars = page[offset:offset + required]
    if len(bars) != required or any(
        bar.session_date != (plan.first_day + timedelta(days=index)).isoformat()
        for index, bar in enumerate(bars)
    ):
        raise IncompleteMarketData("daily_coverage_unproven", delivery=received, stage="quote")
    return bars
