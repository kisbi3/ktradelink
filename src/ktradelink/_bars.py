"""Minute bars, tick bars and trade lists at Kiwoom and Meritz (ADR 0036, 0047, 0050, 0053).

Every method reads one page of the newest rows. Korean requests are planned here,
US requests in ``_us_equity``. Both use the same checks and decoders. Trades are
decoded in ``_trades``.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from ktradelink._account import (
    _meritz_number,
    _meritz_whole,
    _need_text,
    _number,
    _rows,
    _whole,
    kiwoom_chart_rows,
)
from ktradelink._candle_plan import _checked_iso_date
from ktradelink._krx_markets import KRX_MARKETS, sent_code
from ktradelink._request_plan import QuotePlanUnavailable, _checked_symbol, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.models import MinuteCandle, TickCandle

Unit = Literal["minute", "tick", "trade"]
UNITS: dict[str, Unit] = {
    "fetch_minute_ohlcv": "minute", "fetch_tick_ohlcv": "tick", "fetch_trades": "trade"}
# What each broker has, and the sizes of its bars. A trade has none.
SIZES: dict[tuple[str, Unit], tuple[int | None, ...]] = {
    ("kiwoom", "minute"): (1, 3, 5, 10, 15, 30, 45, 60),
    ("kiwoom", "tick"): (1, 3, 5, 10, 30),
    ("kiwoom", "trade"): (None,),
    ("meritz", "minute"): (1, 3, 5, 10, 15, 30, 60),  # 45 gave two bars with one label.
    ("meritz", "trade"): (None,),
}
# Rows per page. Meritz publishes 40. The Kiwoom sizes were observed, not documented.
MERITZ_PAGE = 40
_KIWOOM_BARS = {False: 900, True: 100}  # By whether the share is a US share.
_KIWOOM_TRADES = {False: 100, True: 50}
_KRX_ROUTES: dict[tuple[str, Unit], tuple[str, str]] = {  # path, request ID
    ("kiwoom", "minute"): ("/api/dostk/chart", "ka10080"),
    ("kiwoom", "tick"): ("/api/dostk/chart", "ka10079"),
    ("kiwoom", "trade"): ("/api/dostk/stkinfo", "ka10084"),
    ("meritz", "minute"): ("/market/v1/candles/minutes", ""),
    ("meritz", "trade"): ("/market/v1/trades/ticks", ""),
}
_KIWOOM_LISTS: dict[Unit, str] = {"minute": "stk_min_pole_chart_qry", "tick": "stk_tic_chart_qry"}
_KIWOOM_FIELDS = ("open_pric", "high_pric", "low_pric", "cur_prc", "trde_qty")
_STAMP = re.compile("[0-9]{14}")
_CLOCK = re.compile("[0-9]{6}")
_DAY = re.compile("[0-9]{8}")
_SEOUL = timezone(timedelta(hours=9))
_NEW_YORK = ZoneInfo("America/New_York")


@dataclass(frozen=True, slots=True)
class BarPlan:
    """One checked request for a Korean share."""

    broker: str
    environment: str
    unit: Unit
    symbol: str
    size: int | None
    until_date: str | None
    limit: int | None
    origin: str
    path: str
    public_headers: tuple[tuple[str, str], ...]
    json_body: str | None
    method: str = "POST"
    query: tuple[tuple[str, str], ...] = ()
    venue: str = "KRX"

    @property
    def sent_symbol(self) -> str:
        return sent_code(self.broker, self.symbol, self.venue)


def _page(broker: str, unit: Unit, us: bool) -> int:
    if broker == "meritz":
        return MERITZ_PAGE
    return (_KIWOOM_TRADES if unit == "trade" else _KIWOOM_BARS)[us]


def check_bars(broker: str, unit: Unit, size: object, until_date: str | None,
               limit: object, *, us: bool) -> str | None:
    """Return ``until_date`` as eight digits, or raise for an option that is not offered."""
    if type(size) not in (int, type(None)) or size not in SIZES.get((broker, unit), ()):
        raise QuotePlanUnavailable("bar size not enabled")
    if limit is not None and (type(limit) is not int or not 1 <= limit <= _page(broker, unit, us)):
        raise QuotePlanUnavailable("invalid bar limit")
    if until_date is None:
        return None
    if (broker, unit) != ("kiwoom", "minute"):
        raise QuotePlanUnavailable("no end date on this route")
    return _checked_iso_date("until_date", until_date)[1]


def plan_bars(
    broker: str, environment: str, unit: Unit, symbol: str, size: int | None, *,
    until_date: str | None = None, limit: int | None = None, venue: str = "KRX",
) -> BarPlan:
    if type(venue) is not str or venue not in KRX_MARKETS:
        raise QuotePlanUnavailable("Korean market unavailable")
    last = check_bars(broker, unit, size, until_date, limit, us=False)
    code = _checked_symbol(broker, symbol)
    path, api_id = _KRX_ROUTES[broker, unit]
    common = (broker, environment, unit, code, size, until_date, limit,
              _origin(broker, environment), path)
    if broker == "meritz":
        query = [("mrkt_div_code", KRX_MARKETS[venue]["meritz"]), ("iscd", code)]
        if size is not None:
            query.append(("hour_cls_code", str(size * 60)))
        return BarPlan(*common, (), None, "GET", tuple(query), venue)
    body = {"stk_cd": sent_code(broker, code, venue)}
    if size is None:
        body |= {"tdy_pred": "1", "tic_min": "0", "tm": ""}  # Today, single trades, the newest.
    else:
        body |= {"tic_scope": str(size), "upd_stkpc_tp": "1"}
    if last is not None:
        body["base_dt"] = last
    return BarPlan(
        *common,
        (("content-type", "application/json;charset=UTF-8"), ("api-id", api_id),
         ("cont-yn", "N"), ("next-key", "")),
        json.dumps(body, separators=(",", ":")), venue=venue,
    )


def _moment(row: dict, day: str | None, clock: str, zone: tzinfo) -> datetime:
    """The label as local time. ``day`` is a second field, when there is one."""
    text = _need_text(row, clock)
    if day is None:
        valid = _STAMP.fullmatch(text)
    else:
        date = _need_text(row, day)
        valid = _DAY.fullmatch(date) and _CLOCK.fullmatch(text)
        text = date + text
    found = None
    if valid:
        try:
            found = datetime.strptime(text, "%Y%m%d%H%M%S").replace(tzinfo=zone)
        except ValueError:
            pass
    # A clock change skips one hour of local time and repeats another. Neither names one instant.
    if found is None or found.utcoffset() != found.replace(fold=1).utcoffset():
        raise ValueError(f"{clock}: InvalidTimestamp")
    return found


def _clock(row: dict, field: str) -> str:
    text, valid = _need_text(row, field), False
    if _CLOCK.fullmatch(text):
        try:
            datetime.strptime(text, "%H%M%S")
            valid = True
        except ValueError:
            pass
    if not valid:
        raise ValueError(f"{field}: InvalidTimestamp")
    return f"{text[:2]}:{text[2:4]}:{text[4:]}"


def _local_clock(row: dict) -> str:
    """The New York time of a Meritz US trade. Seoul is 13 or 14 hours ahead of it."""
    local, korea = _clock(row, "hour"), _clock(row, "korea_hour")
    if local[2:] != korea[2:] or (int(korea[:2]) - int(local[:2])) % 24 not in (13, 14):
        raise ValueError("korea_hour: TimeMismatch")
    return local


def _ms(moment: datetime) -> int:
    return int(moment.timestamp()) * 1000


def _kiwoom_price(row: dict, field: str) -> Decimal:
    price = _number(row, field, price=True)  # Signed with its direction.
    if price is None:
        raise ValueError(f"{field}: MissingField")
    return price


def _meritz_price(row: dict, field: str) -> Decimal:
    price = _meritz_number(row, field)
    if price is None:
        raise ValueError(f"{field}: MissingField")
    if not price:
        raise ValueError(f"{field}: ZeroPrice")
    if price < 0:
        raise ValueError(f"{field}: NegativePrice")
    return price


def _meritz_volume(row: dict, field: str) -> int:
    volume = _meritz_whole(row, field)
    if volume is None:  # Required at Meritz, optional at Kiwoom.
        raise ValueError(f"{field}: MissingField")
    return volume


def _kiwoom_bar_rows(root: dict, unit: Unit, venue: str) -> list[dict]:
    if venue not in KRX_MARKETS:
        return _rows(root, "result_list")
    return kiwoom_chart_rows(root, _KIWOOM_LISTS[unit], venue, ("cntr_tm", *_KIWOOM_FIELDS))


def decode_bars(
    broker: str, symbol: str, venue: str, unit: Unit, size: int, root: dict, *,
    until_date: str | None = None, limit: int | None = None,
) -> tuple[MinuteCandle, ...] | tuple[TickCandle, ...]:
    """The bars of one page, oldest first. One invalid row refuses the page.

    Kiwoom labels a bar with its first trade or minute, in the exchange's time.
    Meritz labels a minute bar with its end in Korean time, so its length is
    taken off.
    """
    krx = venue in KRX_MARKETS
    if broker == "meritz":
        return _meritz(symbol, venue, size, root, krx, limit)
    zone: tzinfo = _SEOUL if krx else _NEW_YORK
    rows = [(_moment(row, None, "cntr_tm", zone), row)
            for row in reversed(_kiwoom_bar_rows(root, unit, venue))]
    rows.sort(key=lambda pair: pair[0])  # Bars with one label keep the order of the page.
    build = _builder(broker, symbol, venue, unit, size, "adjusted", _kiwoom_price, _whole,
                     _KIWOOM_FIELDS)
    # Every row is checked first. A bar from after the requested day is never returned.
    built = [(at, build(row, _ms(at), f"{at:%H:%M:%S}")) for at, row in rows]
    bars = [bar for at, bar in built if until_date is None or at.date().isoformat() <= until_date]
    return tuple(bars if limit is None else bars[-limit:])  # type: ignore[return-value]


def _meritz(symbol: str, venue: str, size: int, root: dict, krx: bool,
            limit: int | None) -> tuple[MinuteCandle, ...]:
    fields = ("oprc", "hprc", "lprc", "stck_prpr" if krx else "prpr", "cntg_vol")
    build = _builder("meritz", symbol, venue, "minute", size, "unspecified", _meritz_price,
                     _meritz_volume, fields)
    rows = _rows(root, "data")
    if not rows and venue != "NXT":
        # A wrong exchange or symbol gets a success code and no rows. So does a share that is
        # not on NXT, which is no error.
        raise ValueError("data: NoBars")
    # The KRX date is not in the specification. Without it a bar has no day and is refused.
    day, clock = ("date", "cntg_hour") if krx else ("korea_date", "korea_hour")
    length = timedelta(minutes=size)
    bars = [build(row, _ms(_moment(row, day, clock, _SEOUL)) - length // timedelta(milliseconds=1), "")
            for row in rows]
    bars.sort(key=lambda bar: bar.timestamp)
    if any(a.timestamp == b.timestamp for a, b in zip(bars, bars[1:], strict=False)):
        raise ValueError(f"{clock}: DuplicateDate")
    return tuple(bars[-(limit or MERITZ_PAGE):])  # type: ignore[arg-type]


def _builder(
    broker: str, symbol: str, venue: str, unit: Unit, size: int, adjustment: str,
    price: Callable[[dict, str], Decimal], count: Callable[[dict, str], int | None],
    fields: tuple[str, str, str, str, str],
) -> Callable[[dict, int, str], MinuteCandle | TickCandle]:
    start, high, low, close, volume = fields

    def build(row: dict, timestamp: int, clock: str) -> MinuteCandle | TickCandle:
        prices = (price(row, start), price(row, high), price(row, low), price(row, close))
        # Open and close stay as sent. Kiwoom has sent a US close outside high and low.
        if prices[1] < prices[2]:
            raise ValueError(f"{high}: BelowLow")
        amount = count(row, volume)
        if amount is not None and amount < 0:
            raise ValueError(f"{volume}: NegativeVolume")
        if unit == "tick":
            return TickCandle(symbol, venue, broker, size, timestamp, clock, *prices,
                              amount, adjustment)
        return MinuteCandle(symbol, venue, broker, size, timestamp, *prices,
                            amount, adjustment)

    return build


def decode_krx_bars(plan: BarPlan, text: str) -> tuple[MinuteCandle, ...] | tuple[TickCandle, ...]:
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    assert plan.size is not None
    # Kiwoom repeats the code it was asked for, or leaves it blank for a share that is not on NXT.
    if plan.broker == "kiwoom" and root.get("stk_cd") != plan.sent_symbol and (
            plan.venue != "NXT" or root.get("stk_cd") != ""
            or _kiwoom_bar_rows(root, plan.unit, plan.venue)):
        raise ValueError("stk_cd: SymbolMismatch")
    return decode_bars(plan.broker, plan.symbol, plan.venue, plan.unit, plan.size, root,
                       until_date=plan.until_date, limit=plan.limit)
