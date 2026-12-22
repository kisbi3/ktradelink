"""Kiwoom US equity quotes: usa20100, usa20101 and usa06012 (ADR 0042).

The caller names the exchange. It is sent as given and must come back
unchanged. Prices are US dollars and are never converted.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ktradelink._account import _need_text, _number, _rows, _whole
from ktradelink._daily_history import DailyContinuation, daily_bounds
from ktradelink._request_plan import QuotePlanUnavailable, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.errors import DeliveryState, IncompleteMarketData, ResponseSchemaError
from ktradelink.models import Candle, OrderBook, OrderBookLevel, Ticker
from ktradelink.models._validation import US_VENUES
from ktradelink.models.candle import _session_anchor

BOOK_DEPTH = 10
_EXCHANGES = {"NASDAQ": "ND", "NYSE": "NY", "AMEX": "NA"}
_ROUTES = {
    "fetch_ticker": ("usa20100", "/api/us/mrkcond"),
    "fetch_order_book": ("usa20101", "/api/us/mrkcond"),
    "fetch_ohlcv": ("usa06012", "/api/us/chart"),
}
# Library bound, not a publisher rule. Kiwoom's own codes include BRKb, ABR-D,
# AAC.UN and ALL_pb, so case matters and is never changed.
_SYMBOL = re.compile(r"[A-Z][A-Za-z0-9._/-]{0,11}")
_DATE = re.compile("[0-9]{8}")
assert set(_EXCHANGES) == US_VENUES


def is_us_symbol(symbol: object) -> bool:
    return type(symbol) is str and _SYMBOL.fullmatch(symbol) is not None


@dataclass(frozen=True, slots=True)
class UsPlan:
    broker: str
    environment: str
    quote_method: str
    symbol: str
    venue: str
    limit: int | None
    since_ms: int | None
    until_ms: int | None
    first_day: date | None
    last_day: date | None
    origin: str
    path: str
    public_headers: tuple[tuple[str, str], ...]
    json_body: str
    method: str = "POST"
    query: tuple[tuple[str, str], ...] = ()


def plan_us(
    broker: str, environment: str, quote_method: str, symbol: str, venue: str, *,
    limit: int | None = None, since_ms: int | None = None, until_ms: int | None = None,
) -> UsPlan | None:
    """Return None when a valid daily interval contains no New York midnight."""
    if (broker != "kiwoom" or quote_method not in _ROUTES or venue not in _EXCHANGES
            or not is_us_symbol(symbol)):
        raise QuotePlanUnavailable("US equity route unavailable")
    api_id, path = _ROUTES[quote_method]
    body = {"stex_tp": _EXCHANGES[venue], "stk_cd": symbol}
    first = last = None
    if quote_method == "fetch_ohlcv":
        bounds = daily_bounds(since_ms, until_ms, limit, zone="America/New_York")
        if bounds is None:
            return None
        first, last = bounds
        # Published as a start date, but the paper server answers with this day
        # as the newest bar and goes back from it.
        body |= {"strt_dt": last.strftime("%Y%m%d"), "upd_stkpc_tp": "1", "exrt_appl_tp": "0"}
    elif since_ms is not None or until_ms is not None:
        raise QuotePlanUnavailable("Only daily bars take an interval")
    elif limit is not None and (quote_method != "fetch_order_book" or type(limit) is not int
                                or not 1 <= limit <= BOOK_DEPTH):
        raise QuotePlanUnavailable("Invalid US book limit")
    return UsPlan(
        broker, environment, quote_method, symbol, venue, limit, since_ms, until_ms, first, last,
        _origin(broker, environment), path,
        (("content-type", "application/json;charset=UTF-8"), ("api-id", api_id),
         ("cont-yn", "N"), ("next-key", "")),
        json.dumps(body, separators=(",", ":")),
    )


def _price(row: dict, field: str) -> Decimal:
    price = _number(row, field, price=True)
    if price is None:
        raise ValueError(f"{field}: MissingField")
    return price


def _ticker(plan: UsPlan, root: dict) -> Ticker:
    if _need_text(root, "curr_unit") != "USD":
        raise ValueError("curr_unit: UnexpectedCurrency")
    return Ticker(
        plan.symbol, plan.venue, plan.broker, _price(root, "cur_prc"),
        open=_number(root, "open_pric", price=True), high=_number(root, "high_pric", price=True),
        low=_number(root, "low_pric", price=True),
        previous_close=_number(root, "base_close_pric", price=True),
        volume=_whole(root, "acc_trde_qty"),
    )


def _side(plan: UsPlan, root: dict, side: str) -> tuple[OrderBookLevel, ...]:
    levels: list[OrderBookLevel] = []
    ended = False
    for rank in range(1, BOOK_DEPTH + 1):
        field = f"{side}_{rank}bid"
        price, quantity = _number(root, field, price=True), _whole(root, f"{field}_req")
        if not price and not quantity:
            ended = True  # Unused ranks are empty or zero, and only at the end.
            continue
        if ended or not price or quantity is None:
            raise ValueError(f"{field}: IncompleteLevel")
        levels.append(OrderBookLevel(price, quantity))
    return tuple(levels)


def _book(plan: UsPlan, root: dict) -> OrderBook:
    if "sel_1bid" not in root or "buy_1bid" not in root:
        raise ValueError("sel_1bid: MissingField")
    book = OrderBook(plan.symbol, plan.venue, plan.broker,
                     bids=_side(plan, root, "buy"), asks=_side(plan, root, "sel"))
    if plan.limit is None:
        return book
    return OrderBook(plan.symbol, plan.venue, plan.broker,
                     bids=book.bids[:plan.limit], asks=book.asks[:plan.limit])


def _bar(plan: UsPlan, row: dict) -> Candle:
    text = _need_text(row, "dt")
    label = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    try:
        anchor = _session_anchor(label, plan.venue) if _DATE.fullmatch(text) else None
    except ValueError:
        anchor = None
    if anchor is None:
        raise ValueError("dt: InvalidTimestamp")
    return Candle(
        plan.symbol, plan.venue, plan.broker, "1d", anchor, label,
        open=_price(row, "open_pric"), high=_price(row, "high_pric"),
        low=_price(row, "low_pric"), close=_price(row, "cur_prc"),
        volume=_whole(row, "acc_trde_qty"), adjustment="adjusted", session="extended",
    )


def decode_us(plan: UsPlan, text: str) -> Ticker | OrderBook | tuple[Candle, ...]:
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    if plan.quote_method == "fetch_ohlcv":
        bars = sorted((_bar(plan, row) for row in _rows(root, "result_list")),
                      key=lambda bar: bar.timestamp)
        if any(a.timestamp == b.timestamp for a, b in zip(bars, bars[1:], strict=False)):
            raise ValueError("dt: DuplicateDate")
        return tuple(bars)
    if _need_text(root, "stex_tp") != _EXCHANGES[plan.venue]:
        raise ValueError("stex_tp: ExchangeMismatch")
    return _ticker(plan, root) if plan.quote_method == "fetch_ticker" else _book(plan, root)


def select_us_daily(
    plan: UsPlan, page: tuple[Candle, ...], continuation: DailyContinuation,
) -> tuple[Candle, ...]:
    """Bars inside the interval. There is no US calendar to prove each day.

    One page holds about 100 bars, ending on the requested day.
    """
    received = DeliveryState.RESPONSE_RECEIVED
    if continuation is DailyContinuation.INVALID:
        raise ResponseSchemaError("daily_continuation_invalid", delivery=received, stage="quote")
    assert plan.since_ms is not None and plan.until_ms is not None
    if page and page[-1].timestamp >= plan.until_ms:
        raise ResponseSchemaError("daily_page_dates_invalid", delivery=received, stage="quote")
    # An older page can only be ruled out once this one reaches past the start.
    if continuation is DailyContinuation.MORE and (
            not page or page[0].timestamp > plan.since_ms):
        raise IncompleteMarketData("daily_more_pages_indicated", delivery=received, stage="quote")
    bars = tuple(bar for bar in page if bar.timestamp >= plan.since_ms)
    return bars if plan.limit is None else bars[:plan.limit]
