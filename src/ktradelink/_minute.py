"""Kiwoom minute bars, ka10080 (ADR 0036). One page of the newest bars."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from ktradelink._account import _number, _text, _whole
from ktradelink._candle_plan import _checked_iso_date
from ktradelink._request_plan import QuotePlanUnavailable, _checked_symbol, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.models import MinuteCandle

MINUTES = (1, 3, 5, 10, 15, 30, 45, 60)
MAX_LIMIT = 900  # Rows per page observed on 2026-12-22, not a documented size.
_TIME = re.compile("[0-9]{14}")
_SEOUL = timezone(timedelta(hours=9))


@dataclass(frozen=True, slots=True)
class MinutePlan:
    broker: str
    environment: str
    symbol: str
    minutes: int
    until_date: str | None
    limit: int | None
    origin: str
    public_headers: tuple[tuple[str, str], ...]
    json_body: str
    venue: str = "KRX"
    method: str = "POST"
    path: str = "/api/dostk/chart"
    query: tuple[tuple[str, str], ...] = ()


def plan_minutes(
    broker: str, environment: str, symbol: str, minutes: int, *,
    until_date: str | None = None, limit: int | None = None,
) -> MinutePlan:
    if broker != "kiwoom" or type(minutes) is not int or minutes not in MINUTES:
        raise QuotePlanUnavailable("minute interval not enabled")
    if limit is not None and (type(limit) is not int or not 1 <= limit <= MAX_LIMIT):
        raise QuotePlanUnavailable("invalid minute bar limit")
    code = _checked_symbol(broker, symbol)
    body = {"stk_cd": code, "tic_scope": str(minutes), "upd_stkpc_tp": "1"}
    if until_date is not None:
        body["base_dt"] = _checked_iso_date("until_date", until_date)[1]
    return MinutePlan(
        broker, environment, code, minutes, until_date, limit, _origin(broker, environment),
        (("content-type", "application/json;charset=UTF-8"), ("api-id", "ka10080"),
         ("cont-yn", "N"), ("next-key", "")),
        json.dumps(body, separators=(",", ":")),
    )


def _start_ms(row: dict) -> int:
    text = _text(row, "cntr_tm")
    if text is None:
        raise ValueError("cntr_tm: MissingField")
    try:
        if not _TIME.fullmatch(text):
            raise ValueError
        start = datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=_SEOUL)
    except ValueError:
        start = None
    if start is None:
        raise ValueError("cntr_tm: InvalidTimestamp")
    return int(start.timestamp()) * 1000


def _price(row: dict, field: str) -> Decimal:
    price = _number(row, field, price=True)
    if price is None:
        raise ValueError(f"{field}: MissingField")
    return price


def _bar(plan: MinutePlan, row: object) -> MinuteCandle:
    if type(row) is not dict:
        raise ValueError("stk_min_pole_chart_qry: InvalidRow")
    return MinuteCandle(
        plan.symbol, plan.venue, plan.broker, plan.minutes, _start_ms(row),
        open=_price(row, "open_pric"), high=_price(row, "high_pric"),
        low=_price(row, "low_pric"), close=_price(row, "cur_prc"),
        volume=_whole(row, "trde_qty"), adjustment="adjusted",
    )


def decode_minutes(plan: MinutePlan, text: str) -> tuple[MinuteCandle, ...]:
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    rows = root.get("stk_min_pole_chart_qry")
    if type(rows) is not list:
        raise ValueError("stk_min_pole_chart_qry: MissingField")
    bars = sorted((_bar(plan, row) for row in rows), key=lambda bar: bar.timestamp)
    if plan.until_date is not None:  # Never return a bar from after the requested day.
        day = datetime.strptime(plan.until_date, "%Y-%m-%d").replace(tzinfo=_SEOUL)
        end = (int(day.timestamp()) + 86_400) * 1000  # Korea has no daylight saving time.
        bars = [bar for bar in bars if bar.timestamp < end]
    return tuple(bars if plan.limit is None else bars[-plan.limit:])
