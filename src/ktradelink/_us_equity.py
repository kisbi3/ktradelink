"""US equity quotes from six brokers (ADR 0042, ADR 0043).

Kiwoom: usa20100, usa20101 and usa06012. Meritz: ohhts_6000_001r,
ohhts_6000_002r, ohhts_6001_003r and ohhts_eapi_005r (ADR 0047), asked for real-time prices. Requests and
answer blocks of the other four are in ``_us_sources``.

The caller names the exchange, or ``venue="US"`` finds it first: Kiwoom answers
usa10098, Toss its stock lookup, and the others are asked on each exchange in
turn. Prices are US dollars and are never converted.
"""

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from ktradelink import _us_sources
from ktradelink._account import (
    _meritz_number,
    _meritz_whole,
    _need_text,
    _number,
    _rows,
    _whole,
)
from ktradelink._daily_history import DailyContinuation, daily_bounds
from ktradelink._meritz_daily import extended_continuation
from ktradelink._request_plan import QuotePlanUnavailable, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.errors import DeliveryState, IncompleteMarketData, ResponseSchemaError
from ktradelink.models import Candle, MinuteCandle, OrderBook, OrderBookLevel, Ticker
from ktradelink.models._validation import US_VENUES
from ktradelink.models.candle import _session_anchor

BOOK_DEPTH = 10
_EXCHANGES = {
    "kiwoom": {"NASDAQ": "ND", "NYSE": "NY", "AMEX": "NA"},
    "meritz": {"NASDAQ": "OQ", "NYSE": "NY", "AMEX": "AX"},
    **_us_sources.EXCHANGES,
}
ANY_US = "US"
FIND_VENUE = "find_us_venue"
_MERITZ_LEAD_DAYS = 14  # Longer than a holiday week, so an earlier bar always exists.
_MERITZ_ROUTES = {
    "fetch_ticker": "/market/v1/overseas/prices",
    "fetch_order_book": "/market/v1/overseas/orderbook",
    "fetch_ohlcv": "/market/v1/overseas/candles/days",
    "fetch_minute_ohlcv": "/market/v1/overseas/candles/minutes",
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
    # None: not published. DB's Sdpr is a base price, not a proven previous close.
    "kis": ("last", "open", "high", "low", "base", "tvol", None),
    "ls": ("price", "open", "high", "low", None, "volume", "currency"),
    "db": ("Prpr", "Oprc", "Hprc", "Lprc", None, "AcmlVol", None),
    "toss": ("lastPrice", None, None, None, None, None, "currency"),
}
_BAR_FIELDS = {  # rows, date, open, high, low, close, volume
    "kiwoom": ("result_list", "dt", "open_pric", "high_pric", "low_pric", "cur_prc", "acc_trde_qty"),
    "meritz": ("data", "date", "oprc", "hprc", "lprc", "prpr", "acml_vol"),
    "kis": ("rows", "xymd", "open", "high", "low", "clos", "tvol"),
    "ls": ("rows", "date", "open", "high", "low", "close", "volume"),
    "db": ("rows", "Date", "Oprc", "Hprc", "Lprc", "Prpr", "AcmlVol"),
    "toss": ("rows", "timestamp", "openPrice", "highPrice", "lowPrice", "closePrice", "volume"),
}
_BOOK_FIELDS = {  # ask price, ask size, bid price, bid size
    "kiwoom": ("sel_{}bid", "sel_{}bid_req", "buy_{}bid", "buy_{}bid_req"),
    "meritz": ("askp{}", "askp_rsqn{}", "bidp{}", "bidp_rsqn{}"),
    # KIS documents rank 1 by name. Its stream names ten, so later ranks are read if sent.
    "kis": ("pask{}", "vask{}", "pbid{}", "vbid{}"),
    "ls": ("offerho{}", "offerrem{}", "bidho{}", "bidrem{}"),
    "db": ("Askp{}", "AskpRsqn{}", "Bidp{}", "BidpRsqn{}"),
}
# Library bound, not a publisher rule. Kiwoom's own codes include BRKb, ABR-D,
# AAC.UN and ALL_pb, so case matters and is never changed.
_SYMBOL = re.compile(r"[A-Z][A-Za-z0-9._/-]{0,11}")
_SERIES = re.compile("([A-Z]+)(?:[.]([A-Z])|-([A-Z]?))")
_PLAIN = re.compile("[A-Z]+")
_KIS_CLASS = re.compile("[A-Z]+[.][A-Z]+")
_DATE = re.compile("[0-9]{8}")
_HOUR = re.compile("[0-9]{6}")
_SEOUL = timezone(timedelta(hours=9))
US_MINUTES = (1, 3, 5, 10, 15, 30, 60)  # 45 gave two bars with one label.
MINUTE_PAGE = 40  # Published page size at Meritz.
assert all(set(codes) - {ANY_US} == US_VENUES for codes in _EXCHANGES.values())


def is_us_symbol(symbol: object) -> bool:
    return type(symbol) is str and _SYMBOL.fullmatch(symbol) is not None


def us_documented(broker: str, environment: str, quote_method: str) -> bool:
    if quote_method == "fetch_minute_ohlcv":
        return broker == "meritz"
    return _us_sources.documented(broker, environment, quote_method)


def us_spelling_known(broker: str, symbol: str, venue: str) -> bool:
    """Whether the broker's spelling of this symbol is published.

    LS, DB and Toss show plain tickers only. KIS writes ``BRK.B`` as ``BRK/B``,
    but also ``ABR-D`` as ``ABR/D``, so a dash could name another security.
    """
    if broker in ("kiwoom", "meritz") or _PLAIN.fullmatch(symbol):
        return True
    return broker == "kis" and (venue != ANY_US or _KIS_CLASS.fullmatch(symbol) is not None)


def us_lookups(broker: str, symbol: str) -> tuple[tuple[str, str], ...]:
    """Symbol and exchange pairs to ask about, in order. The first match is used.

    Kiwoom answers for all exchanges at once. It writes ``BRK.B`` as ``BRKb`` and
    ``ALL-B`` as ``ALL_pb``, but keeps some codes such as ``BH.A`` and ``ABR-D``,
    so the given spelling always goes first.
    Toss answers with the market. LS knows two exchange codes. The others have
    no such lookup and are asked on each exchange.
    """
    if broker == "toss":
        return ((symbol, ANY_US),)
    if broker != "kiwoom":
        sent = symbol.replace(".", "/") if broker == "kis" else symbol
        venues = ("NASDAQ", ANY_US) if broker == "ls" else ("NASDAQ", "NYSE", "AMEX")
        return tuple((sent, venue) for venue in venues)
    found = _SERIES.fullmatch(symbol)
    if found is None:
        return ((symbol, ANY_US),)
    root, share, preferred = found.groups()
    other = root + (f"_p{preferred.lower()}" if share is None else share.lower())
    if not is_us_symbol(other):  # ``_p`` can make a long symbol longer than any code.
        return ((symbol, ANY_US),)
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
    minutes: int | None = None


def plan_us(
    broker: str, environment: str, quote_method: str, symbol: str, venue: str, *,
    limit: int | None = None, since_ms: int | None = None, until_ms: int | None = None,
    minutes: int | None = None,
) -> UsPlan | None:
    """Return None when a valid daily interval contains no New York midnight."""
    if (broker not in _EXCHANGES or quote_method not in _MERITZ_ROUTES or not is_us_symbol(symbol)
            or venue not in ({ANY_US} if quote_method == FIND_VENUE and broker in ("kiwoom", "toss")
                             else _EXCHANGES[broker])
            or not us_documented(broker, environment, quote_method)):
        raise QuotePlanUnavailable("US equity route unavailable")
    first = last = None
    if quote_method == "fetch_ohlcv":
        bounds = daily_bounds(since_ms, until_ms, limit, zone="America/New_York")
        if bounds is None:
            return None
        first, last = bounds
    elif since_ms is not None or until_ms is not None:
        raise QuotePlanUnavailable("Only daily bars take an interval")
    elif quote_method == "fetch_minute_ohlcv":
        if (type(minutes) is not int or minutes not in US_MINUTES or limit is not None
                and (type(limit) is not int or not 1 <= limit <= MINUTE_PAGE)):
            raise QuotePlanUnavailable("Invalid US minute options")
    elif limit is not None and (quote_method != "fetch_order_book" or type(limit) is not int
                                or not 1 <= limit <= BOOK_DEPTH):
        raise QuotePlanUnavailable("Invalid US book limit")
    if minutes is not None and quote_method != "fetch_minute_ohlcv":
        raise QuotePlanUnavailable("Only minute bars take minutes")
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
        if minutes is not None:
            query += [("hour_cls_code", str(minutes * 60))]
        return UsPlan(*common, _MERITZ_ROUTES[quote_method], (), None, "GET", tuple(query), minutes)
    if broker in _us_sources.EXCHANGES:
        method, path, headers, pairs, text = _us_sources.request(
            broker, environment, quote_method, symbol, venue, first, last)
        return UsPlan(*common, path, headers, text, method, pairs)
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


def _amount(plan: UsPlan, row: dict, field: str | None) -> Decimal | None:
    """Kiwoom signs a price with its direction. The others do not."""
    if field is None:
        return None
    if plan.broker == "kiwoom":
        return _number(row, field, price=True)
    value = row.get(field)
    if plan.broker == "ls" and type(value) is float:
        # The LS table says Number and its examples send text. Up to 15 digits survive a float.
        text = repr(value)
        if len(text) > 16:
            raise ValueError(f"{field}: InvalidNumber")
        return _number({field: text}, field)
    return _meritz_number(row, field)


def _count(plan: UsPlan, row: dict, field: str | None) -> int | None:
    if field is None:
        return None
    if plan.broker == "kiwoom":
        return _whole(row, field)
    value = row.get(field)
    if plan.broker == "toss" and type(value) is str:  # Typed as a decimal, also for a volume.
        whole, point, rest = value.partition(".")
        if point and rest and not rest.strip("0"):
            return _whole({field: whole}, field)
    return _meritz_whole(row, field)


def _price(plan: UsPlan, row: dict, field: str) -> Decimal:
    price = _amount(plan, row, field)
    if price is None:
        raise ValueError(f"{field}: MissingField")
    if not price and plan.broker != "kiwoom":
        # Meritz answers an unknown symbol with a success code and zeros.
        raise ValueError(f"{field}: ZeroPrice")
    return price


def _dollars(row: dict, field: str) -> None:
    if _need_text(row, field) != "USD":
        raise ValueError(f"{field}: UnexpectedCurrency")


def _ticker(plan: UsPlan, root: dict) -> Ticker:
    last, start, high, low, previous, volume, currency = _TICKER_FIELDS[plan.broker]
    if currency is not None:
        _dollars(root, currency)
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


def _toss_side(plan: UsPlan, root: dict, field: str) -> tuple[OrderBookLevel, ...]:
    levels = []
    for row in _rows(root, field):
        price, quantity = _amount(plan, row, "price"), _count(plan, row, "volume")
        if not price or quantity is None:
            raise ValueError(f"{field}: IncompleteLevel")
        levels.append(OrderBookLevel(price, quantity))
    # The schema puts the lowest ask first, the publisher's own examples the highest.
    # Only a whole reversed side is turned around. OrderBook refuses any other order.
    if field == "asks" and len(levels) > 1 and levels[0].price > levels[-1].price:
        levels.reverse()
    return tuple(levels)


def _toss_book(plan: UsPlan, root: dict) -> OrderBook:
    """The document gives no depth, so every level is kept unless a limit was asked."""
    _dollars(root, "currency")
    bids, asks = _toss_side(plan, root, "bids"), _toss_side(plan, root, "asks")
    book = OrderBook(plan.symbol, plan.venue, plan.broker, bids=bids, asks=asks)
    return book if plan.limit is None else OrderBook(
        plan.symbol, plan.venue, plan.broker, bids=bids[:plan.limit], asks=asks[:plan.limit])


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


def _toss_day(row: dict) -> str:
    """The trading day, sent as its local midnight. Any other instant is refused."""
    text, day = _need_text(row, "timestamp"), None
    try:
        day = datetime.fromisoformat(text)
    except ValueError:
        pass
    if day is not None and day.tzinfo is not None:
        local = day.astimezone(ZoneInfo("America/New_York"))
        if not (local.hour or local.minute or local.second or local.microsecond):
            return local.strftime("%Y%m%d")
    raise ValueError("timestamp: InvalidTimestamp")


def _bar(plan: UsPlan, row: dict) -> Candle:
    _, day, start, high, low, close, volume = _BAR_FIELDS[plan.broker]
    if plan.broker == "toss":
        _dollars(row, "currency")
        text = _toss_day(row)
    else:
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


def _minute_bars(plan: UsPlan, root: dict) -> tuple[MinuteCandle, ...]:
    """The newest page, oldest first.

    The server labels a bar with its end in Korean time. Kiwoom labels the start,
    so the length of the bar is taken off here.
    """
    assert plan.minutes is not None
    bars = []
    for row in _rows(root, "data"):
        day, hour, start = _need_text(row, "korea_date"), _need_text(row, "korea_hour"), None
        if _DATE.fullmatch(day) and _HOUR.fullmatch(hour):
            try:
                start = (datetime.strptime(day + hour, "%Y%m%d%H%M%S").replace(tzinfo=_SEOUL)
                         - timedelta(minutes=plan.minutes))
            except (ValueError, OverflowError):
                pass
        if start is None:
            raise ValueError("korea_hour: InvalidTimestamp")
        bars.append(MinuteCandle(
            plan.symbol, plan.venue, plan.broker, plan.minutes, int(start.timestamp()) * 1000,
            open=_price(plan, row, "oprc"), high=_price(plan, row, "hprc"),
            low=_price(plan, row, "lprc"), close=_price(plan, row, "prpr"),
            volume=_count(plan, row, "cntg_vol"), adjustment="unspecified",
        ))
    if not bars:
        # A wrong exchange or symbol gets a success code and no rows.
        raise ValueError("data: NoBars")
    bars.sort(key=lambda bar: bar.timestamp)
    if any(a.timestamp == b.timestamp for a, b in zip(bars, bars[1:], strict=False)):
        raise ValueError("korea_hour: DuplicateDate")
    return tuple(bars[-(plan.limit or MINUTE_PAGE):])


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
        if _price(plan, data, "prpr") < 0:  # The symbol without a usable price is not understood.
            raise ValueError("prpr: InvalidPrice")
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


def decode_us(
    plan: UsPlan, text: str,
) -> Ticker | OrderBook | tuple[Candle, ...] | tuple[MinuteCandle, ...] | str:
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    if plan.broker in _us_sources.EXCHANGES:
        if plan.quote_method == FIND_VENUE:
            return _us_sources.found(plan.broker, plan.symbol, plan.venue, root,
                                     lambda row, field: _amount(plan, row, field))
        root = _us_sources.unwrap(plan.broker, plan.quote_method, plan.symbol, plan.venue, root)
    elif plan.quote_method == FIND_VENUE:
        return _venue(plan, root)
    if plan.quote_method == "fetch_minute_ohlcv":
        return _minute_bars(plan, root)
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
    elif plan.broker == "kiwoom" and _need_text(root, "stex_tp") != _EXCHANGES["kiwoom"][plan.venue]:
        raise ValueError("stex_tp: ExchangeMismatch")
    if plan.broker == "kis" and "curr" in root:  # The plain price has no currency.
        _dollars(root, "curr")
    if plan.broker == "toss" and plan.quote_method == "fetch_order_book":
        return _toss_book(plan, root)
    return _ticker(plan, root) if plan.quote_method == "fetch_ticker" else _book(plan, root)


def us_continuation(plan: UsPlan, text: str, header: DailyContinuation) -> DailyContinuation:
    """Whether an older page may exist. KIS, LS and DB pages do not prove that none does."""
    if plan.broker == "kiwoom":
        return header
    if plan.broker == "db" and header is DailyContinuation.MORE:
        # DB does not say which end of the interval such a page leaves out.
        raise IncompleteMarketData("daily_more_pages_indicated",
                                   delivery=DeliveryState.RESPONSE_RECEIVED, stage="quote")
    if plan.broker == "meritz":
        return extended_continuation(text)
    if plan.broker == "toss":
        root = parse_wire_json(text)
        page = root.get("result") if type(root) is dict else None
        if type(page) is dict and page.get("nextBefore", "") is None:
            return DailyContinuation.NONE
    return DailyContinuation.MORE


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
    if not page and plan.broker != "kiwoom":
        raise IncompleteMarketData("daily_coverage_unproven", delivery=received, stage="quote")
    # An older page can only be ruled out once this one reaches past the start.
    if continuation is DailyContinuation.MORE and (
            not page or page[0].timestamp > plan.since_ms):
        raise IncompleteMarketData(
            "daily_coverage_unproven" if plan.broker in ("kis", "ls", "db")
            else "daily_more_pages_indicated", delivery=received, stage="quote")
    bars = tuple(bar for bar in page if bar.timestamp >= plan.since_ms)
    return bars if plan.limit is None else bars[:plan.limit]
