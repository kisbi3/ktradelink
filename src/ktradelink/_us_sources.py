"""US requests and answer blocks of KIS, LS, DB and Toss (ADR 0043).

From publisher documents and examples only. None of these four has answered a
US request of this package yet, so a live server may differ.
"""

import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ktradelink._account import _need_text, _rows

Pairs = tuple[tuple[str, str], ...]
Request = tuple[str, str, Pairs, Pairs, str | None]  # method, path, headers, query, JSON body
# LS has one code for NYSE and AMEX, so "US" is its exchange when the caller named neither.
EXCHANGES = {
    "kis": {"NASDAQ": "NAS", "NYSE": "NYS", "AMEX": "AMS"},
    "ls": {"NASDAQ": "82", "NYSE": "81", "AMEX": "81", "US": "81"},
    "db": {"NASDAQ": "FN", "NYSE": "FY", "AMEX": "FA"},
    "toss": {"NASDAQ": "NASDAQ", "NYSE": "NYSE", "AMEX": "AMEX", "US": "US_ETC"},
}
_LEAD_DAYS = 14  # Longer than a holiday week, so an earlier bar proves the first requested day.
_LS_BARS, _TOSS_BARS = 500, 200
_KIS = {
    "fetch_ticker": ("HHDFS76200200", "price-detail"),
    "fetch_order_book": ("HHDFS76200100", "inquire-asking-price"),
    "fetch_ohlcv": ("HHDFS76240000", "dailyprice"),
    "find_us_venue": ("HHDFS00000300", "price"),
}
_LS = {"fetch_ticker": "g3101", "fetch_order_book": "g3106", "fetch_ohlcv": "g3204",
       "find_us_venue": "g3104"}
_DB = {"fetch_ticker": "inquiry/price", "fetch_order_book": "inquiry/orderbook",
       "fetch_ohlcv": "chart/day", "find_us_venue": "inquiry/price"}
_TOSS = {"fetch_ticker": "prices", "fetch_order_book": "orderbook", "fetch_ohlcv": "candles",
         "find_us_venue": "stocks"}


def documented(broker: str, environment: str, quote_method: str) -> bool:
    """KIS publishes paper samples for the price and daily bars, not for the book."""
    return (broker, environment, quote_method) != ("kis", "paper", "fetch_order_book")


def request(broker: str, environment: str, quote_method: str, symbol: str, venue: str,
            first: date | None, last: date | None) -> Request:
    code = EXCHANGES[broker][venue]
    days = () if first is None or last is None else (
        (first - timedelta(days=_LEAD_DAYS)).strftime("%Y%m%d"), last.strftime("%Y%m%d"))
    if broker == "kis":
        # Only the plain price has a published paper sample. It has no open, high or low.
        tr_id, leaf = _KIS["find_us_venue" if environment == "paper" and
                           quote_method == "fetch_ticker" else quote_method]
        query = [("AUTH", ""), ("EXCD", code), ("SYMB", symbol)]
        if days:
            query += [("GUBN", "0"), ("BYMD", days[1]), ("MODP", "1")]
        return ("GET", f"/uapi/overseas-price/v1/quotations/{leaf}",
                (("tr_id", tr_id), ("custtype", "P"), ("tr_cont", "")), tuple(query), None)
    if broker == "toss":
        if quote_method in ("fetch_ticker", "find_us_venue"):
            query = [("symbols", symbol)]
        else:
            query = [("symbol", symbol)]
        if last is not None:
            before = datetime.combine(last, time.min, ZoneInfo("America/New_York")).isoformat()
            query += [("interval", "1d"), ("count", str(_TOSS_BARS)), ("before", before),
                      ("adjusted", "true")]
        return "GET", f"/api/v1/{_TOSS[quote_method]}", (), tuple(query), None
    content = ("content-type", "application/json; charset=utf-8")
    fields: dict[str, object]
    headers: Pairs
    if broker == "ls":
        tr_cd = _LS[quote_method]
        fields = {"delaygb": "R", "keysymbol": code + symbol, "exchcd": code, "symbol": symbol}
        if days:
            fields = {"sujung": "Y", **fields, "gubun": "2", "qrycnt": _LS_BARS, "comp_yn": "N",
                      "sdate": days[0], "edate": days[1], "cts_date": "", "cts_info": ""}
        path = f"/overseas-stock/{'chart' if days else 'market-data'}"
        headers = (content, ("tr_cd", tr_cd), ("tr_cont", "N"), ("tr_cont_key", ""),
                   ("mac_address", ""))
        body = {f"{tr_cd}InBlock": fields}
    else:
        fields = {"InputCondMrktDivCode": code, "InputIscd1": symbol}
        if days:
            fields |= {"InputOrgAdjPrc": "1", "InputDate1": days[0], "InputDate2": days[1]}
        path = f"/api/v1/quote/overseas-stock/{_DB[quote_method]}"
        headers = (content, ("cont_yn", "N"), ("cont_key", ""))
        body = {"In": fields}
    return "POST", path, headers, (), json.dumps(body, separators=(",", ":"))


def _block(root: dict, name: str) -> dict:
    block = root.get(name)
    if type(block) is not dict:
        raise ValueError(f"{name}: MissingField")
    return block


def _same(row: dict, field: str, expected: str) -> None:
    if _need_text(row, field) != expected:
        raise ValueError(f"{field}: {'Symbol' if field != 'exchcd' else 'Exchange'}Mismatch")


def unwrap(broker: str, quote_method: str, symbol: str, venue: str, root: dict) -> dict:
    """The block with the values, after its symbol was checked where the answer has one.

    DB names no symbol at all. Toss names none in a book or in bars. Daily bars
    are under ``rows``.
    """
    code, daily = EXCHANGES[broker][venue], quote_method == "fetch_ohlcv"
    if broker == "kis":
        head = _block(root, "output1" if daily or quote_method == "fetch_order_book" else "output")
        # The real-time key ends with exchange and symbol, as in the samples' DNASAAPL.
        if not _need_text(head, "rsym").endswith(code + symbol):
            raise ValueError("rsym: SymbolMismatch")
        if daily:
            return {"rows": _rows(root, "output2")}
        return head | _block(root, "output2") if quote_method == "fetch_order_book" else head
    if broker == "ls":
        name = f"{_LS[quote_method]}OutBlock"
        head = _block(root, name)
        _same(head, "symbol", symbol)
        _same(head, "exchcd", code)
        return {"rows": _rows(root, f"{name}1")} if daily else head
    if broker == "db":
        return {"rows": _rows(root, "Out")} if daily else _block(root, "Out")
    if quote_method == "fetch_ticker":
        rows = _rows(root, "result")
        if len(rows) != 1:
            raise ValueError("result: UnexpectedCount")
        _same(rows[0], "symbol", symbol)
        return rows[0]
    head = _block(root, "result")
    return head | {"rows": _rows(head, "candles")} if daily else head


def found(broker: str, symbol: str, venue: str, root: dict) -> str:
    """The exchange that lists the symbol, or "" when this answer names none."""
    if broker == "toss":
        rows = _rows(root, "result")
        if not rows:
            return ""
        if len(rows) != 1:
            raise ValueError("result: UnexpectedCount")
        _same(rows[0], "symbol", symbol)
        market = _need_text(rows[0], "market")
        names = [name for name, code in EXCHANGES["toss"].items() if code == market]
        if not names:
            raise ValueError("market: UnclearExchange")
        return names[0]
    # No document says how an unknown symbol or a wrong exchange is answered. Blanks
    # and zeros count as "not here". Anything else must pass the usual checks.
    # LS repeats the symbol it was asked for, so only a price shows a listing there. A KIS
    # sample tests for a success status with "조회할 자료가 없습니다" but shows no block for it.
    name, price = {"kis": ("output", "last"), "ls": ("g3104OutBlock", "pcls"),
                   "db": ("Out", "Prpr")}[broker]
    if root.get(name) in (None, "", [], {}):
        return ""
    value = _block(root, name).get(price)
    if not value or type(value) is str and not value.strip("0. "):
        return ""
    unwrap(broker, "find_us_venue", symbol, venue, root)
    return venue
