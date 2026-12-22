"""US equity quotes from Kiwoom and Meritz (ADR 0042).

Kiwoom: usa20100, usa20101 and usa06012. Meritz: ohhts_6000_001r,
ohhts_6000_002r and ohhts_6001_003r, asked for real-time prices.

The caller names the exchange, or ``venue="US"`` finds it first: Kiwoom answers
usa10098, and Meritz is asked for the ticker on each exchange in turn. Prices
are US dollars and are never converted.
"""

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from ktradelink._account import (
    _meritz_number,
    _meritz_whole,
    _need_text,
    _number,
    _rows,
    _whole,
)
from ktradelink._daily_history import DailyContinuation, daily_bounds
from ktradelink._request_plan import QuotePlanUnavailable, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.errors import DeliveryState, IncompleteMarketData, ResponseSchemaError
from ktradelink.models import Candle, OrderBook, OrderBookLevel, Ticker
from ktradelink.models._validation import US_VENUES
from ktradelink.models.candle import _session_anchor

BOOK_DEPTH = 10
_EXCHANGES = {
    "kiwoom": {"NASDAQ": "ND", "NYSE": "NY", "AMEX": "NA"},
    "meritz": {"NASDAQ": "OQ", "NYSE": "NY", "AMEX": "AX"},
}
US_BROKERS = tuple(_EXCHANGES)
ANY_US = "US"
FIND_VENUE = "find_us_venue"
_MERITZ_LEAD_DAYS = 14  # Longer than a holiday week, so an earlier bar always exists.
_MERITZ_ROUTES = {
    "fetch_ticker": "/market/v1/overseas/prices",
    "fetch_order_book": "/market/v1/overseas/orderbook",
    "fetch_ohlcv": "/market/v1/overseas/candles/days",
    FIND_VENUE: "/market/v1/overseas/prices",
}
_ROUTES = {
    "fetch_ticker": ("usa20100", "/api/us/mrkcond"),
    "fetch_order_book": ("usa20101", "/api/us/mrkcond"),
    "fetch_ohlcv": ("usa06012", "/api/us/chart"),
    FIND_VENUE: ("usa10098", "/api/us/stkinfo"),
}
_TICKER_FIELDS = {  # last, open, high, low, previous close, volume, currency
    "kiwoom": ("cur_prc", "open_pric", "high_pric", "low_pric", "base_close_pric", "acc_trde_qty",
               "curr_unit"),
    "meritz": ("prpr", "oprc", "hprc", "lprc", "prdy_clpr", "acml_vol", "crnc_code"),
}
_BAR_FIELDS = {  # rows, date, open, high, low, close, volume
    "kiwoom": ("result_list", "dt", "open_pric", "high_pric", "low_pric", "cur_prc", "acc_trde_qty"),
    "meritz": ("data", "date", "oprc", "hprc", "lprc", "prpr", "acml_vol"),
}
_BOOK_FIELDS = {  # ask price, ask size, bid price, bid size
    "kiwoom": ("sel_{}bid", "sel_{}bid_req", "buy_{}bid", "buy_{}bid_req"),
    "meritz": ("askp{}", "askp_rsqn{}", "bidp{}", "bidp_rsqn{}"),
}
# Library bound, not a publisher rule. Kiwoom's own codes include BRKb, ABR-D,
# AAC.UN and ALL_pb, so case matters and is never changed.
_SYMBOL = re.compile(r"[A-Z][A-Za-z0-9._/-]{0,11}")
_SERIES = re.compile("([A-Z]+)(?:[.]([A-Z])|-([A-Z]?))")
_DATE = re.compile("[0-9]{8}")
assert all(set(codes) == US_VENUES for codes in _EXCHANGES.values())


def is_us_symbol(symbol: object) -> bool:
    return type(symbol) is str and _SYMBOL.fullmatch(symbol) is not None


def us_lookups(broker: str, symbol: str) -> tuple[tuple[str, str], ...]:
    """Symbol and exchange pairs to ask about, in order. The first match is used.

    Kiwoom answers for all exchanges at once. It writes ``BRK.B`` as ``BRKb`` and
    ``ALL-B`` as ``ALL_pb``, but keeps some codes such as ``BH.A`` and ``ABR-D``,
    so the given spelling always goes first.
    Meritz has no such lookup and is asked on each exchange.
    """
    if broker != "kiwoom":
        return tuple((symbol, venue) for venue in ("NASDAQ", "NYSE", "AMEX"))
    found = _SERIES.fullmatch(symbol)
    if found is None:
        return ((symbol, ANY_US),)
    root, share, preferred = found.groups()
    other = root + (f"_p{preferred.lower()}" if share is None else share.lower())
    return ((symbol, ANY_US), (other, ANY_US))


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
    json_body: str | None
    method: str = "POST"
    query: tuple[tuple[str, str], ...] = ()


def plan_us(
    broker: str, environment: str, quote_method: str, symbol: str, venue: str, *,
    limit: int | None = None, since_ms: int | None = None, until_ms: int | None = None,
) -> UsPlan | None:
    """Return None when a valid daily interval contains no New York midnight."""
    if (broker not in _EXCHANGES or quote_method not in _ROUTES or not is_us_symbol(symbol)
            or venue not in ({ANY_US} if quote_method == FIND_VENUE and broker == "kiwoom"
                             else US_VENUES)):
        raise QuotePlanUnavailable("US equity route unavailable")
    first = last = None
    if quote_method == "fetch_ohlcv":
        bounds = daily_bounds(since_ms, until_ms, limit, zone="America/New_York")
        if bounds is None:
            return None
        first, last = bounds
    elif since_ms is not None or until_ms is not None:
        raise QuotePlanUnavailable("Only daily bars take an interval")
    elif limit is not None and (quote_method != "fetch_order_book" or type(limit) is not int
                                or not 1 <= limit <= BOOK_DEPTH):
        raise QuotePlanUnavailable("Invalid US book limit")
    common = (broker, environment, quote_method, symbol, venue, limit, since_ms, until_ms,
              first, last, _origin(broker, environment))
    if broker == "meritz":
        exchange = _EXCHANGES[broker][venue]
        query = [("mrkt_div_code", "OV"), ("mrkt_cls_code", exchange), ("iscd", symbol),
                 ("dely_rltm_cls_code", "0")]
        if first is not None and last is not None:
            # When the range includes today, the live server moves the oldest bar to a
            # second page. An earlier start keeps every requested day on this one.
            start = first - timedelta(days=_MERITZ_LEAD_DAYS)
            query += [("mod_stpr_cls_code", "0"), ("from", start.strftime("%Y%m%d")),
                      ("to", last.strftime("%Y%m%d"))]
        return UsPlan(*common, _MERITZ_ROUTES[quote_method], (), None, "GET", tuple(query))
    api_id, path = _ROUTES[quote_method]
    body = {"stk_cd": symbol}
    if quote_method != FIND_VENUE:
        body = {"stex_tp": _EXCHANGES[broker][venue]} | body
    if last is not None:
        # Published as a start date, but the paper server answers with this day
        # as the newest bar and goes back from it.
        body |= {"strt_dt": last.strftime("%Y%m%d"), "upd_stkpc_tp": "1", "exrt_appl_tp": "0"}
    return UsPlan(
        *common, path,
        (("content-type", "application/json;charset=UTF-8"), ("api-id", api_id),
         ("cont-yn", "N"), ("next-key", "")),
        json.dumps(body, separators=(",", ":")),
    )


def _amount(plan: UsPlan, row: dict, field: str) -> Decimal | None:
    """Kiwoom signs a price with its direction. Meritz does not."""
    if plan.broker == "meritz":
        return _meritz_number(row, field)
    return _number(row, field, price=True)


def _count(plan: UsPlan, row: dict, field: str) -> int | None:
    return _meritz_whole(row, field) if plan.broker == "meritz" else _whole(row, field)


def _price(plan: UsPlan, row: dict, field: str) -> Decimal:
    price = _amount(plan, row, field)
    if price is None:
        raise ValueError(f"{field}: MissingField")
    if not price and plan.broker == "meritz":
        # The publisher answers an unknown symbol with a success code and zeros.
        raise ValueError(f"{field}: ZeroPrice")
    return price


def _ticker(plan: UsPlan, root: dict) -> Ticker:
    last, start, high, low, previous, volume, currency = _TICKER_FIELDS[plan.broker]
    if _need_text(root, currency) != "USD":
        raise ValueError(f"{currency}: UnexpectedCurrency")
    return Ticker(
        plan.symbol, plan.venue, plan.broker, _price(plan, root, last),
        open=_amount(plan, root, start), high=_amount(plan, root, high),
        low=_amount(plan, root, low), previous_close=_amount(plan, root, previous),
        volume=_count(plan, root, volume),
    )


def _side(plan: UsPlan, root: dict, price_field: str, size_field: str) -> tuple[OrderBookLevel, ...]:
    levels: list[OrderBookLevel] = []
    ended = False
    for rank in range(1, BOOK_DEPTH + 1):
        field = price_field.format(rank)
        price, quantity = _amount(plan, root, field), _count(plan, root, size_field.format(rank))
        if not price and not quantity:
            ended = True  # Unused ranks are empty or zero, and only at the end.
            continue
        if ended or not price or quantity is None:
            raise ValueError(f"{field}: IncompleteLevel")
        levels.append(OrderBookLevel(price, quantity))
    return tuple(levels)


def _book(plan: UsPlan, root: dict) -> OrderBook:
    ask, ask_size, bid, bid_size = _BOOK_FIELDS[plan.broker]
    if ask.format(1) not in root or bid.format(1) not in root:
        raise ValueError(f"{ask.format(1)}: MissingField")
    book = OrderBook(plan.symbol, plan.venue, plan.broker,
                     bids=_side(plan, root, bid, bid_size), asks=_side(plan, root, ask, ask_size))
    if plan.limit is None:
        return book
    return OrderBook(plan.symbol, plan.venue, plan.broker,
                     bids=book.bids[:plan.limit], asks=book.asks[:plan.limit])


def _bar(plan: UsPlan, row: dict) -> Candle:
    _, day, start, high, low, close, volume = _BAR_FIELDS[plan.broker]
    text = _need_text(row, day)
    label = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    try:
        anchor = _session_anchor(label, plan.venue) if _DATE.fullmatch(text) else None
    except ValueError:
        anchor = None
    if anchor is None:
        raise ValueError(f"{day}: InvalidTimestamp")
    return Candle(
        plan.symbol, plan.venue, plan.broker, "1d", anchor, label,
        open=_price(plan, row, start), high=_price(plan, row, high), low=_price(plan, row, low),
        close=_price(plan, row, close), volume=_count(plan, row, volume),
        adjustment="adjusted", session="extended",
    )


def _venue(plan: UsPlan, root: dict) -> str:
    """The exchange that lists the symbol, or "" when this answer names none."""
    if plan.broker == "meritz":
        data = root.get("data")
        if type(data) is not dict or "iscd" not in data:
            raise ValueError("data: MissingField")
        # A symbol that is not on this exchange gets a success code and blanks.
        if data["iscd"] == "" and not _amount(plan, data, "prpr"):
            return ""
        if data["iscd"] != plan.symbol:
            raise ValueError("iscd: SymbolMismatch")
        return plan.venue
    found = set()
    for row in _rows(root, "list"):
        if _need_text(row, "stk_cd") != plan.symbol:
            raise ValueError("stk_cd: SymbolMismatch")
        found.add(_need_text(row, "stex_tp"))
    names = [name for name, code in _EXCHANGES["kiwoom"].items() if code in found]
    if len(found) > 1 or len(names) != len(found):
        raise ValueError("stex_tp: UnclearExchange")
    return names[0] if names else ""


def decode_us(plan: UsPlan, text: str) -> Ticker | OrderBook | tuple[Candle, ...] | str:
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    if plan.quote_method == FIND_VENUE:
        return _venue(plan, root)
    if plan.quote_method == "fetch_ohlcv":
        rows, day, *_ = _BAR_FIELDS[plan.broker]
        bars = sorted((_bar(plan, row) for row in _rows(root, rows)), key=lambda bar: bar.timestamp)
        if any(a.timestamp == b.timestamp for a, b in zip(bars, bars[1:], strict=False)):
            raise ValueError(f"{day}: DuplicateDate")
        return tuple(bars)
    if plan.broker == "meritz":
        root = root.get("data")
        if type(root) is not dict:
            raise ValueError("data: MissingField")
        # The book names no symbol or exchange, and the ticker no exchange. A wrong
        # exchange gets a success code with blanks, so the last price must be there.
        if plan.quote_method == "fetch_ticker" and _need_text(root, "iscd") != plan.symbol:
            raise ValueError("iscd: SymbolMismatch")
        _price(plan, root, "prpr")
    elif _need_text(root, "stex_tp") != _EXCHANGES["kiwoom"][plan.venue]:
        raise ValueError("stex_tp: ExchangeMismatch")
    return _ticker(plan, root) if plan.quote_method == "fetch_ticker" else _book(plan, root)


def select_us_daily(
    plan: UsPlan, page: tuple[Candle, ...], continuation: DailyContinuation,
) -> tuple[Candle, ...]:
    """Bars inside the interval. There is no US calendar to prove each day.

    A Kiwoom page holds about 100 bars, ending on the requested day.
    """
    received = DeliveryState.RESPONSE_RECEIVED
    if continuation is DailyContinuation.INVALID:
        raise ResponseSchemaError("daily_continuation_invalid", delivery=received, stage="quote")
    assert plan.since_ms is not None and plan.until_ms is not None
    if page and page[-1].timestamp >= plan.until_ms:
        raise ResponseSchemaError("daily_page_dates_invalid", delivery=received, stage="quote")
    # Meritz answers a wrong exchange or symbol with a success code and no rows.
    if not page and plan.broker == "meritz":
        raise IncompleteMarketData("daily_coverage_unproven", delivery=received, stage="quote")
    # An older page can only be ruled out once this one reaches past the start.
    if continuation is DailyContinuation.MORE and (
            not page or page[0].timestamp > plan.since_ms):
        raise IncompleteMarketData("daily_more_pages_indicated", delivery=received, stage="quote")
    bars = tuple(bar for bar in page if bar.timestamp >= plan.since_ms)
    return bars if plan.limit is None else bars[:plan.limit]
