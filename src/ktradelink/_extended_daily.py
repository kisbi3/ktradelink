"""Korean daily bars with the trades after the regular session (ADR 0052).

Kiwoom ka10081 and Meritz ohhts_1002_003r with ``exch_use_yn=N`` gave the same
bars. They are labeled ``extended`` and never pass for the regular session.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ktradelink._account import (
    _meritz_number,
    _meritz_whole,
    _need_text,
    _number,
    _rows,
    _whole,
    kiwoom_chart_rows,
)
from ktradelink._daily_history import DailyContinuation, daily_bounds
from ktradelink._krx_calendar import required_dates
from ktradelink._krx_markets import KRX_MARKETS, sent_code
from ktradelink._request_plan import QuotePlanUnavailable, _checked_symbol, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.models import Candle
from ktradelink.models.candle import _session_anchor

_DATE = re.compile("[0-9]{8}")
COMPOSITE_SCOPE = "KRX and NXT daily bars combined by the broker"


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
    method: str
    path: str
    query: tuple[tuple[str, str], ...]
    public_headers: tuple[tuple[str, str], ...]
    json_body: str | None
    venue: str
    session: str = "extended"

    @property
    def sent_symbol(self) -> str:
        return sent_code(self.broker, self.symbol, self.venue)

    @property
    def scope(self) -> str | None:
        return COMPOSITE_SCOPE if self.venue == "BROKER_COMPOSITE" else None


def plan_extended_daily(
    broker: str, symbol: str, *, venue: str, environment: str,
    since_ms: int | None, until_ms: int | None, limit: int | None,
) -> ExtendedDailyPlan | None:
    """Return None when a valid interval contains no label requiring a bar."""
    if (type(broker) is not str or broker not in ("kiwoom", "meritz") or type(venue) is not str
            or venue not in KRX_MARKETS or type(environment) is not str):
        raise QuotePlanUnavailable("Extended daily route unavailable")
    origin = _origin(broker, environment)
    code = _checked_symbol(broker, symbol)
    bounds = daily_bounds(since_ms, until_ms, limit)
    if bounds is None:
        return None
    first, last = bounds
    if broker == "meritz" and (last - first).days > 365:
        raise QuotePlanUnavailable("Meritz accepts at most one year")
    assert since_ms is not None and until_ms is not None
    if next(required_dates(first, last, 1), None) is None:
        return None
    start, end = first.strftime("%Y%m%d"), last.strftime("%Y%m%d")
    common = (broker, environment, code, since_ms, until_ms, limit, first, last, origin)
    if broker == "meritz":
        # Without exch_use_yn, prices are those of the regular session and the volume is not.
        return ExtendedDailyPlan(
            *common, "GET", "/market/v1/candles/days",
            (("mrkt_div_code", KRX_MARKETS[venue]["meritz"]), ("exch_use_yn", "N"), ("iscd", code),
             ("mod_stpr_cls_code", "0"), ("from", start), ("to", end)), (), None, venue)
    return ExtendedDailyPlan(
        *common, "POST", "/api/dostk/chart", (),
        (("content-type", "application/json;charset=UTF-8"), ("api-id", "ka10081"),
         ("cont-yn", "N"), ("next-key", "")),
        json.dumps({"stk_cd": sent_code(broker, code, venue), "base_dt": end, "upd_stkpc_tp": "1"},
                   separators=(",", ":")), venue)


def _price(broker: str, row: dict, field: str) -> Decimal:
    # Kiwoom may sign a price with its direction.
    price = _number(row, field, price=True) if broker == "kiwoom" else _meritz_number(row, field)
    if price is None:
        raise ValueError(f"{field}: MissingField")
    return price


# Rows, date, open, high, low, close and volume.
_FIELDS = {
    "kiwoom": ("stk_dt_pole_chart_qry", "dt", "open_pric", "high_pric", "low_pric", "cur_prc", "trde_qty"),
    "meritz": ("data", "date", "oprc", "hprc", "lprc", "stck_clpr", "acml_vol"),
}


def _bar(plan: ExtendedDailyPlan, row: dict) -> Candle:
    broker = plan.broker
    _, day, start, high, low, close, amount = _FIELDS[broker]
    text = _need_text(row, day)
    label = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    try:
        if not _DATE.fullmatch(text):
            raise ValueError
        anchor: int | None = _session_anchor(label)
    except ValueError:
        anchor = None
    if anchor is None:
        raise ValueError(f"{day}: InvalidTimestamp")
    volume = _whole(row, amount) if broker == "kiwoom" else _meritz_whole(row, amount)
    if volume is None:
        raise ValueError(f"{amount}: MissingField")
    return Candle(
        plan.symbol, plan.venue, plan.broker, "1d", anchor, label,
        open=_price(broker, row, start), high=_price(broker, row, high), low=_price(broker, row, low),
        close=_price(broker, row, close), volume=volume,
        adjustment="adjusted", session=plan.session, scope_description=plan.scope,
    )


def decode_extended_daily(plan: ExtendedDailyPlan, text: str) -> tuple[Candle, ...]:
    """One page, oldest first. Both publishers send the newest day first."""
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    # Kiwoom has no bar for a share that is not on NXT. Meritz refuses it.
    name, *expected = _FIELDS[plan.broker]
    rows = (kiwoom_chart_rows(root, name, plan.venue, tuple(expected)) if plan.broker == "kiwoom"
            else _rows(root, name))
    return tuple(sorted((_bar(plan, row) for row in rows),
                        key=lambda bar: bar.timestamp))


def extended_continuation(text: str) -> DailyContinuation:
    """Of a Meritz page. The publisher documents the texts ``1`` and ``0``, and always one of them.

    Without a flag an older page cannot be ruled out, so the page counts as unfinished.
    """
    root = parse_wire_json(text)
    flag = root.get("tr_cont") if type(root) is dict else False
    if flag in (None, "", "1"):
        return DailyContinuation.MORE
    return DailyContinuation.NONE if flag == "0" else DailyContinuation.INVALID
