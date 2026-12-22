"""Meritz daily bars, ohhts_1002_003r with ``J`` (ADR 0038).

The publisher says ``J`` includes trades after the regular session, so these
bars are labeled ``extended`` and never pass for regular ones.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ktradelink._account import _meritz_number, _meritz_whole, _need_text, _rows
from ktradelink._daily_history import DailyContinuation, daily_bounds
from ktradelink._krx_calendar import required_dates
from ktradelink._request_plan import QuotePlanUnavailable, _checked_symbol, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.models import Candle
from ktradelink.models.candle import _session_anchor

_DATE = re.compile("[0-9]{8}")


@dataclass(frozen=True, slots=True)
class ExtendedDailyPlan:
    broker: str
    environment: str
    symbol: str
    since_ms: int
    until_ms: int
    limit: int | None
    first_day: date
    last_day: date
    origin: str
    query: tuple[tuple[str, str], ...]
    venue: str = "KRX"
    session: str = "extended"
    method: str = "GET"
    path: str = "/market/v1/candles/days"
    public_headers: tuple[tuple[str, str], ...] = ()
    json_body: None = None


def plan_extended_daily(
    broker: str, symbol: str, *, venue: str, environment: str,
    since_ms: int | None, until_ms: int | None, limit: int | None,
) -> ExtendedDailyPlan | None:
    """Return None when a valid interval contains no label requiring a bar."""
    if (broker, environment, venue) != ("meritz", "live", "KRX"):
        raise QuotePlanUnavailable("Extended daily route unavailable")
    code = _checked_symbol(broker, symbol)
    bounds = daily_bounds(since_ms, until_ms, limit)
    if bounds is None:
        return None
    first, last = bounds
    if (last - first).days > 365:
        raise QuotePlanUnavailable("Meritz accepts at most one year")
    assert since_ms is not None and until_ms is not None
    if next(required_dates(first, last, 1), None) is None:
        return None
    return ExtendedDailyPlan(
        broker, environment, code, since_ms, until_ms, limit, first, last,
        _origin(broker, environment),
        (("mrkt_div_code", "J"), ("iscd", code), ("mod_stpr_cls_code", "0"),
         ("from", first.strftime("%Y%m%d")), ("to", last.strftime("%Y%m%d"))),
    )


def _price(row: dict, field: str) -> Decimal:
    price = _meritz_number(row, field)
    if price is None:
        raise ValueError(f"{field}: MissingField")
    return price


def _bar(plan: ExtendedDailyPlan, row: dict) -> Candle:
    text = _need_text(row, "date")
    label = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    try:
        if not _DATE.fullmatch(text):
            raise ValueError
        anchor: int | None = _session_anchor(label)
    except ValueError:
        anchor = None
    if anchor is None:
        raise ValueError("date: InvalidTimestamp")
    volume = _meritz_whole(row, "acml_vol")
    if volume is None:
        raise ValueError("acml_vol: MissingField")
    return Candle(
        plan.symbol, plan.venue, plan.broker, "1d", anchor, label,
        open=_price(row, "oprc"), high=_price(row, "hprc"), low=_price(row, "lprc"),
        close=_price(row, "stck_clpr"), volume=volume,
        adjustment="adjusted", session=plan.session,
    )


def decode_extended_daily(plan: ExtendedDailyPlan, text: str) -> tuple[Candle, ...]:
    """One page, oldest first. The publisher sends the newest day first."""
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    return tuple(sorted((_bar(plan, row) for row in _rows(root, "data")),
                        key=lambda bar: bar.timestamp))


def extended_continuation(text: str) -> DailyContinuation:
    """Only explains missing days. The calendar check decides about coverage."""
    root = parse_wire_json(text)
    more = type(root) is dict and root.get("tr_cont") == "1"
    return DailyContinuation.MORE if more else DailyContinuation.NONE
