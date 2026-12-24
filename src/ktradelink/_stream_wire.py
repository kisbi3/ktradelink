"""Addresses, messages and decoding of the real-time quote servers (ADR 0051, 0055).

Kiwoom follows the specification and client in its GitHub repository. Meritz
follows its specification export. Both were read with a server on 2026-12-23.
"""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from ktradelink._account import _meritz_number, _meritz_whole, _need_text, _number, _text, _whole
from ktradelink._bars import _clock, _kiwoom_price, _meritz_price, _meritz_volume, _moment, _ms
from ktradelink._error_codes import kiwoom_refusal_codes, shown_detail
from ktradelink._krx_markets import COMPOSITE_SCOPE, KRX_MARKETS
from ktradelink._us_equity import _EXCHANGES
from ktradelink.models import OrderBookLevel
from ktradelink.models._validation import US_VENUES
from ktradelink.models.stream import StreamBook, StreamTrade

CHANNELS = ("trades", "order_book")
DEPTH = 10
# Meritz publishes 20 per connection. Kiwoom publishes no number, so 100 is a library bound.
MAX_SUBSCRIPTIONS = {"kiwoom": 100, "meritz": 20}
MAX_STREAMS = {"kiwoom": 1, "meritz": 2}
_KIWOOM_HOSTS = {"live": "api.kiwoom.com", "paper": "mockapi.kiwoom.com"}
_KIWOOM_KINDS = {(False, "trades"): "0B", (False, "order_book"): "0D",
                 (True, "trades"): "FE", (True, "order_book"): "FT"}
# Of US shares. Korean daytime, regular session, after hours: each has its own feed.
_MERITZ_US = {"trades": ("ohhts_exst_cntd", "ohhts_exst_cntg", "ohhts_exst_cnta"),
              "order_book": ("ohhts_exst_aspr",)}
# Of Korean shares. No order book of NXT or of both markets is published.
_MERITZ_KRX = {("KRX", "trades"): ("ohhts_stck_cntg",), ("KRX", "order_book"): ("ohhts_stck_aspr",),
               ("NXT", "trades"): ("ohhts_nxt_cntg",), ("BROKER_COMPOSITE", "trades"): ("ohhts_unt_cntg",)}
# How a Kiwoom trade names its market (field 9081). The specification's example has "1" for KRX.
_KIWOOM_MARKS = {"1": "KRX", "KRX": "KRX", "NXT": "NXT"}
# Documented for Meritz's trade lists. The feed of both markets sends the field without explaining it.
_MERITZ_MARKS = {"1": "KRX", "2": "NXT"}
# As observed. The specification says the opposite, and 955 of 958 trades that Kiwoom sent too contradicted it (ADR 0055).
_MERITZ_SIDES: dict[str | None, Literal["buy", "sell"]] = {"1": "sell", "2": "buy"}
_DAY = re.compile("[0-9]{8}")
# Kiwoom puts one blank where a sign would be, as in " 181100". Seen in prices only.
_UNSIGNED = re.compile(r" [0-9]+(?:\.[0-9]+)?")
_KIWOOM_PRICES = ("10", *map(str, range(41, 61)))
_NEW_YORK = ZoneInfo("America/New_York")
_SEOUL = timezone(timedelta(hours=9))


@dataclass(frozen=True, slots=True)
class Topic:
    kind: str  # The broker's name of the feed.
    key: str  # The broker's name of the share in messages.
    exchange: str | None  # Kiwoom's US exchange code.
    symbol: str  # As the caller wrote it.
    venue: str
    channel: str


@dataclass(frozen=True, slots=True)
class StreamPlan:
    broker: str
    host: str
    port: int
    path: str
    topics: tuple[Topic, ...]


@dataclass(frozen=True, slots=True)
class Answer:
    """The reply to a sign-in or a subscription. ``detail`` has short codes only.

    ``action`` is Meritz's ``tr_type``, ``"1"`` for a registration. Kiwoom has another ``name`` for
    each action instead. ``key`` is the share, if named.
    """

    name: object
    accepted: bool
    detail: str | None
    action: object = "1"
    key: object = None


def _meritz_kinds(venue: str, channel: str) -> tuple[str, ...]:
    return _MERITZ_KRX.get((venue, channel), ()) if venue in KRX_MARKETS else _MERITZ_US[channel]


def subscriptions(broker: str, venue: str, channels: tuple[str, ...]) -> int:
    """How many subscriptions one share needs, or 0 when a channel does not exist there."""
    if broker == "kiwoom":
        return len(channels)
    needed = [len(_meritz_kinds(venue, channel)) for channel in channels]
    return sum(needed) if all(needed) else 0


def plan_stream(broker: str, environment: str, listings: tuple[tuple[str, str, str], ...],
                channels: tuple[str, ...]) -> StreamPlan:
    """``listings`` holds the caller's symbol, the broker's symbol and the exchange."""
    us = listings[0][2] in US_VENUES
    topics = []
    for symbol, sent, venue in listings:
        exchange = _EXCHANGES[broker][venue] if us else None
        for channel in channels:
            if broker == "kiwoom":
                topics.append(Topic(_KIWOOM_KINDS[us, channel], sent, exchange, symbol, venue, channel))
            else:
                key = f"{exchange}@{sent}" if us else sent
                topics += [Topic(kind, key, None, symbol, venue, channel)
                           for kind in _meritz_kinds(venue, channel)]
    if broker == "kiwoom":
        path = "/api/us/websocket" if us else "/api/dostk/websocket"
        return StreamPlan(broker, _KIWOOM_HOSTS[environment], 10000, path, tuple(topics))
    return StreamPlan(broker, "openapi.imeritz.com", 29443, "/websocket", tuple(topics))


def requests(plan: StreamPlan, token: str) -> list[tuple[str, str | None, dict[str, object]]]:
    """Messages in order, each after the name and the share that its answer may have.

    Each one waits for its answer. When Meritz got several at once, it confirmed all
    of them under the last name and sent no data.
    """
    if plan.broker == "meritz":
        return [(topic.kind, topic.key, {"header": {"token": f"Bearer {token}", "tr_type": "1"},
                                         "body": {"tr_cd": topic.kind, "tr_key": topic.key}})
                for topic in plan.topics]
    items = dict.fromkeys((topic.key, topic.exchange) for topic in plan.topics)
    data = {"item": [key if exchange is None else {"jmcode": key, "stex_tp": exchange}
                     for key, exchange in items],
            "type": list(dict.fromkeys(topic.kind for topic in plan.topics))}
    return [("LOGIN", None, {"trnm": "LOGIN", "token": token}),
            ("REG", None, {"trnm": "REG", "grp_no": "1", "refresh": "1", "data": [data]})]


def covered(plan: StreamPlan, name: str, key: str | None) -> tuple[Topic, ...]:
    """The topics that one of these requests subscribes to. A sign-in has none."""
    if plan.broker == "kiwoom":
        return plan.topics if name == "REG" else ()
    return tuple(topic for topic in plan.topics if (topic.kind, topic.key) == (name, key))


def is_ping(root: object) -> bool:
    """A failure stays one, whatever else the message claims to be."""
    return type(root) is dict and root.get("trnm") == "PING" and not (
        _failed(root, "rsp_cd") or _failed(root, "return_code"))


def _failed(part: dict, field: str) -> bool:
    """Whether this part of a message carries a code other than success."""
    if part.get(field) is None:
        return False
    code = part[field]
    return code not in (("00000", "0000") if field == "rsp_cd" else (0, "0")) or type(code) not in (int, str)


def _dict(root: dict, field: str) -> dict:
    value = root.get(field)
    if type(value) is not dict:
        raise ValueError(f"{field}: InvalidEnvelope")
    return value


def _find(plan: StreamPlan, kind: object, key: object, exchange: object = None) -> Topic:
    for topic in plan.topics:
        if (topic.kind, topic.key) == (kind, key) and topic.exchange in (None, exchange):
            return topic
    raise ValueError("topic: NotSubscribed")


def _levels(row: dict, price_name: str, size_name: str, first: tuple[int, int],
            number_of, price_of, count_of) -> tuple[OrderBookLevel, ...]:
    """All ranks must be sent. Unused ones are empty or zero, and only at the end."""
    levels: list[OrderBookLevel] = []
    ended = False
    for rank in range(DEPTH):
        field, size = price_name.format(first[0] + rank), size_name.format(first[1] + rank)
        for name in (field, size):
            if row.get(name) is None:
                raise ValueError(f"{name}: MissingField")
        price, quantity = number_of(row, field), count_of(row, size)
        if not price and not quantity:
            ended = True
            continue
        if ended or not price or quantity is None or quantity < 0:
            raise ValueError(f"{field}: IncompleteLevel")
        levels.append(OrderBookLevel(price_of(row, field), quantity))
    return tuple(levels)


def _total(row: dict, field: str, count_of) -> int | None:
    total = count_of(row, field)
    if total is not None and total < 0:
        raise ValueError(f"{field}: NegativeVolume")
    return total


def _mark(row: dict, field: str) -> str | None:
    """A code of one character. Its value may be unknown, but longer text is not passed on."""
    mark = _text(row, field)
    if mark is not None and (len(mark) != 1 or not mark.isprintable()):
        raise ValueError(f"{field}: InvalidValue")
    return mark


def _count(row: dict, field: str, count_of) -> int:
    count = count_of(row, field)
    if count is None:
        raise ValueError(f"{field}: MissingField")
    if count < 0:
        raise ValueError(f"{field}: NegativeVolume")
    return count


# Each quote with the subscription it came through. One share can have several for its trades.
Quotes = tuple[tuple[Topic, StreamTrade | StreamBook], ...]


def read_kiwoom(plan: StreamPlan, root: dict, text: str, now: int) -> Answer | Quotes:
    name = root.get("trnm")
    if "return_code" in root:
        code = root["return_code"]
        accepted = type(code) in (int, str) and code in (0, "0")
        if name != "REAL" or not accepted:
            return Answer(name, accepted, kiwoom_refusal_codes(text))
    elif name in ("LOGIN", "REG", "REMOVE"):
        raise ValueError("return_code: MissingField")
    if name != "REAL":
        return ()
    rows = root.get("data")
    if type(rows) is not list:
        raise ValueError("data: InvalidEnvelope")
    kinds = {topic.kind for topic in plan.topics}
    if not kinds:
        raise ValueError("topic: NotSubscribed")  # Before the sign-in or the request.
    found = []
    for row in rows:
        if type(row) is not dict:
            raise ValueError("data: InvalidEnvelope")
        if row.get("type") in kinds:
            topic = _find(plan, row["type"], row.get("item"), row.get("stexTp"))
            found.append((topic, _kiwoom(topic, _dict(row, "values"), now)))
    return tuple(found)


def _kiwoom(topic: Topic, row: dict, now: int) -> StreamTrade | StreamBook:
    us = topic.exchange is not None
    where = (topic.symbol, topic.venue, "kiwoom")
    row = {**row, **{name: value[1:] for name in _KIWOOM_PRICES
                     if type(value := row.get(name)) is str and _UNSIGNED.fullmatch(value)}}
    if topic.channel == "order_book":
        return StreamBook(
            *where, bids=_levels(row, "{}", "{}", (51, 71), _number, _kiwoom_price, _whole),
            asks=_levels(row, "{}", "{}", (41, 61), _number, _kiwoom_price, _whole),
            time=_clock(row, "21"), timestamp=None, received_at=now,
            scope_description=COMPOSITE_SCOPE if topic.venue == "BROKER_COMPOSITE" else None)
    market = None if us else _kiwoom_market(topic.venue, _text(row, "9081"))
    price, volume = _kiwoom_price(row, "10"), _whole(row, "15")
    if not price:
        raise ValueError("10: ZeroPrice")
    if volume is None:
        raise ValueError("15: MissingField")
    moment = _ms(_moment(row, "22", "51020", _NEW_YORK)) if us else None
    mark = _need_text(row, "15")[0]
    sign = mark if mark in "+-" else None
    return StreamTrade(
        *where, price, abs(volume), _total(row, "13", _whole),
        # The meaning of the sign is documented for Korean trades only.
        None if us else {"+": "buy", "-": "sell"}.get(mark),  # type: ignore[arg-type]
        sign if us else None, _clock(row, "51020" if us else "20"), moment, now, executed_on=market)


def _kiwoom_market(venue: str, mark: str | None) -> str | None:
    """The market of a trade. One of another market than asked, or of an unknown one, is refused."""
    asked = None if venue == "BROKER_COMPOSITE" else venue
    if mark is None:
        return asked
    market = _KIWOOM_MARKS.get(mark)
    if market is None or asked not in (None, market):
        raise ValueError("9081: VenueMismatch")
    return market


def read_meritz(plan: StreamPlan, root: dict, now: int) -> Answer | Quotes:
    # A failure counts wherever it is, before anything is confirmed or passed on.
    for part in (root, root.get("header"), root.get("body")):
        if type(part) is dict and _failed(part, "rsp_cd"):
            return Answer(None, False, shown_detail(f"rsp_cd: {part['rsp_cd']}"))
    # A refused subscription was answered with a code and a message only, without a header (ADR 0055).
    bare = root.get("header") is None and "rsp_cd" in root
    head = root if bare else _dict(root, "header")
    if "rsp_cd" in head:
        code = head["rsp_cd"]
        accepted = type(code) is str and code in ("00000", "0000")
        detail = shown_detail(f"rsp_cd: {code}")
        # A bare success names nothing, so it confirms nothing.
        return Answer(None, accepted, detail) if bare else Answer(
            head.get("tr_cd"), accepted, detail, head.get("tr_type"), head.get("tr_key"))
    topic = _find(plan, head.get("tr_cd"), head.get("tr_key"))
    event = _meritz(topic, _dict(root, "body"), now)
    return () if event is None else ((topic, event),)


def _meritz(topic: Topic, row: dict, now: int) -> StreamTrade | StreamBook | None:
    where = (topic.symbol, topic.venue, "meritz")
    if topic.venue in KRX_MARKETS:
        if _need_text(row, "shrn_iscd").strip() != topic.key:
            raise ValueError("shrn_iscd: UnexpectedSymbol")
        if topic.channel == "order_book":
            return StreamBook(*where, *_meritz_book(row, "bidp_rsqn{}", "askp_rsqn{}"),
                              time=_clock(row, "bsop_hour"), timestamp=None, received_at=now)
        # Every other code announces an expected price, not a trade.
        if _need_text(row, "hour_cls_code") != "0":
            return None
        # An unknown code is no error, but no market either. Only the feed of both markets has the field.
        market: str | None = _MERITZ_MARKS.get(_text(row, "exch_code") or "")
        if topic.venue != "BROKER_COMPOSITE":
            if market not in (None, topic.venue):
                raise ValueError("exch_code: VenueMismatch")
            market = topic.venue
        code = _mark(row, "cntg_cls_code")
        return StreamTrade(*where, _meritz_price(row, "prpr"), _meritz_volume_of(row, "cntg_vol"),
                           _total(row, "acml_vol", _meritz_whole), _MERITZ_SIDES.get(code), code,
                           _clock(row, "bsop_hour"), None, now, executed_on=market)
    if _need_text(row, "iscd") != topic.key:
        raise ValueError("iscd: UnexpectedSymbol")
    time, moment = _both_clocks(row)
    delayed = {"0": False, "1": True}.get(_need_text(row, "dely_yn"))
    if topic.channel == "order_book":
        return StreamBook(*where, *_meritz_book(row, "shnu_aspr_rsqn{}", "seln_aspr_rsqn{}"),
                          time=time, timestamp=moment, received_at=now, delayed=delayed)
    return StreamTrade(*where, _meritz_price(row, "prpr"), _meritz_volume_of(row, "cnqn"),
                       _total(row, "acml_vol", _meritz_whole), None, None, time, moment, now, delayed)


def _meritz_volume_of(row: dict, field: str) -> int:
    return _count(row, field, _meritz_volume)


def _meritz_book(row: dict, bid_size: str, ask_size: str,
                 ) -> tuple[tuple[OrderBookLevel, ...], tuple[OrderBookLevel, ...]]:
    return (_levels(row, "bidp{}", bid_size, (1, 1), _meritz_number, _meritz_price, _meritz_whole),
            _levels(row, "askp{}", ask_size, (1, 1), _meritz_number, _meritz_price, _meritz_whole))


def _both_clocks(row: dict) -> tuple[str, int]:
    """New York and Korean time name one instant. The Korean one is never ambiguous."""
    korea = _moment(row, "korea_date", "korea_hour", _SEOUL)
    day, clock = _need_text(row, "acpl_date"), _clock(row, "acpl_hour")
    if not _DAY.fullmatch(day) or korea.astimezone(_NEW_YORK) != _wall(day, clock, korea):
        raise ValueError("korea_hour: TimeMismatch")
    return clock, _ms(korea)


def _wall(day: str, clock: str, korea: datetime) -> datetime | None:
    try:
        local = datetime.strptime(day + clock, "%Y%m%d%H:%M:%S").replace(tzinfo=_NEW_YORK)
    except ValueError:
        return None
    return local.replace(fold=korea.astimezone(_NEW_YORK).fold)
