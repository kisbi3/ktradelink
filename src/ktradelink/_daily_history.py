"""Kiwoom ka11081. Adjusted regular-session history using known KRX closures.

The legacy offline candle plans have no wire authority here (ADR 0022).
"""

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import Enum
from typing import Protocol
from zoneinfo import ZoneInfo

from ktradelink._krx_calendar import known_closure, required_dates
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


class DailyContinuation(Enum):
    """Only a hint about the page boundary. Never evidence of complete coverage."""

    NONE = "none"
    MORE = "more"
    INVALID = "invalid"


def continuation_hint(flag: object, key: object, *, spaces: bool = False) -> DailyContinuation:
    """Reduce optional ka11081 headers to a state without retaining a key.

    The publisher bounds next-key at 50 characters. The SDK additionally
    rejects non-visible ASCII and commas (including joined duplicate headers).
    US chart keys contain spaces, which ``spaces`` allows.
    """
    if flag is None or (type(flag) is str and flag in ("", "N")):
        if key is None or (type(key) is str and not key):
            return DailyContinuation.NONE
    elif (type(flag) is str and flag == "Y" and type(key) is str and 1 <= len(key) <= 50
          and all("!" <= char <= "~" and char != "," or spaces and char == " " for char in key)):
        return DailyContinuation.MORE
    return DailyContinuation.INVALID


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


def daily_bounds(
    since_ms: int | None, until_ms: int | None, limit: int | None, *, zone: str = "Asia/Seoul",
) -> tuple[date, date] | None:
    """Inclusive local midnight labels in a half-open UTC millisecond interval."""
    if (type(since_ms) is not int or type(until_ms) is not int or not 0 <= since_ms < until_ms
            or (limit is not None and (type(limit) is not int or limit < 1))):
        raise QuotePlanUnavailable("Invalid daily interval or limit")
    try:
        local = ZoneInfo(zone)
        start = (_EPOCH + timedelta(milliseconds=since_ms)).astimezone(local)
        last = (_EPOCH + timedelta(milliseconds=until_ms - 1)).astimezone(local).date()
        first = start.date()
        if start.time() != time.min:
            if first == last:
                return None
            first += timedelta(days=1)
    except (OverflowError, ValueError, KeyError):
        raise QuotePlanUnavailable("Unrepresentable daily interval") from None
    return first, last


def plan_regular_daily(
    broker: str, symbol: str, *, venue: str, environment: str,
    since_ms: int | None, until_ms: int | None, limit: int | None,
) -> RegularDailyPlan | None:
    """Return None when a valid interval contains no label requiring a bar."""
    if (type(broker) is not str or broker != "kiwoom" or type(venue) is not str
            or venue != "KRX" or type(environment) is not str):
        raise QuotePlanUnavailable("Regular daily route unavailable")
    origin = _origin(broker, environment)
    _checked_symbol(broker, symbol)
    bounds = daily_bounds(since_ms, until_ms, limit)
    if bounds is None:
        return None
    first, last = bounds
    assert since_ms is not None and until_ms is not None

    # Skip a closure-only window before preflight or token acquisition.
    # An included trailing closure still sets the adjustment base date.
    if next(required_dates(first, last, 1), None) is None:
        return None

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


class _DailyRange(Protocol):
    """What the page check reads from a daily plan of either session."""

    @property
    def broker(self) -> str: ...
    @property
    def symbol(self) -> str: ...
    @property
    def venue(self) -> str: ...
    @property
    def since_ms(self) -> int: ...
    @property
    def until_ms(self) -> int: ...
    @property
    def limit(self) -> int | None: ...
    @property
    def first_day(self) -> date: ...
    @property
    def last_day(self) -> date: ...


def select_daily(
    plan: _DailyRange, page: tuple[Candle, ...], *,
    continuation: DailyContinuation = DailyContinuation.NONE, session: str = "regular",
    scope: str | None = None,
) -> tuple[Candle, ...]:
    """Check the whole decoded page before proving the requested prefix.

    Only documented closures can be skipped. Stop at the first missing
    required date, even for a request spanning thousands of years.

    On NXT a share can lack days or be absent, and no calendar tells. Missing
    days are then not an error, but a page that does not reach back far enough is.
    """
    received = DeliveryState.RESPONSE_RECEIVED
    if continuation is not DailyContinuation.NONE and continuation is not DailyContinuation.MORE:
        raise ResponseSchemaError("daily_continuation_invalid", delivery=received, stage="quote")
    previous = -1
    offset = 0
    if type(page) is not tuple:
        raise ResponseSchemaError("daily_page_invalid", delivery=received, stage="quote")
    for bar in page:
        if (type(bar) is not Candle or bar.broker != plan.broker or bar.venue != plan.venue
                or bar.symbol != plan.symbol or bar.adjustment != "adjusted"
                or bar.session != session or bar.timeframe != "1d" or bar.volume is None
                or bar.low <= 0 or bar.info or bar.scope_description != scope
                or bar.complete is not None or bar.retrieved_at is not None
                or bar.source_timestamp is not None):
            raise ResponseSchemaError("daily_provenance_mismatch", delivery=received, stage="quote")
        if not previous < bar.timestamp < plan.until_ms:
            raise ResponseSchemaError("daily_page_dates_invalid", delivery=received, stage="quote")
        if known_closure(date.fromisoformat(bar.session_date)):
            raise ResponseSchemaError("daily_bar_on_closure", delivery=received, stage="quote")
        previous = bar.timestamp
        if bar.timestamp < plan.since_ms:
            offset += 1

    if plan.venue == "NXT":
        # Closed days at the start need no bar, so the first other day is far enough.
        first = next(required_dates(plan.first_day, plan.last_day, 1), plan.first_day)
        reached = offset > 0 or (bool(page) and page[0].session_date <= first.isoformat())
        if continuation is DailyContinuation.MORE and not reached:
            raise IncompleteMarketData("daily_more_pages_indicated", delivery=received, stage="quote")
        return page[offset:][:plan.limit]

    stop = offset
    for day in required_dates(plan.first_day, plan.last_day, plan.limit):
        if stop == len(page) or page[stop].session_date != day.isoformat():
            reason = ("daily_more_pages_indicated" if continuation is DailyContinuation.MORE
                      else "daily_coverage_unproven")
            raise IncompleteMarketData(reason, delivery=received, stage="quote")
        stop += 1
    return page[offset:stop]
