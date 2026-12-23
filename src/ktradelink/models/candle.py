"""Normalized daily equity bars, not a broker response parser."""

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from zoneinfo import ZoneInfo

from ktradelink.models._validation import (
    US_LABELS,
    InfoScalar,
    freeze_info,
    validate_integer,
    validate_price,
    validate_provenance,
    venue_currency,
)


def _session_day(session_date: str) -> dt.date:
    """Validate the same daily label for the value object and offline planner."""
    if not isinstance(session_date, str) or len(session_date) != 10:
        raise ValueError("session_date must be canonical YYYY-MM-DD")
    try:
        day = dt.date.fromisoformat(session_date)
    except ValueError:
        day = None
    if day is None or day.isoformat() != session_date:
        raise ValueError("session_date must be a valid canonical YYYY-MM-DD")
    # 1970-01-01 00:00 KST falls on the previous UTC day.
    if day < dt.date(1970, 1, 2):
        raise ValueError("session_date must be 1970-01-02 or later for a nonnegative anchor")
    return day


def _session_anchor(session_date: str, venue: str = "KRX") -> int:
    """Return the exchange's local midnight label as integer UTC milliseconds."""
    day = _session_day(session_date)
    zone = "America/New_York" if venue in US_LABELS else "Asia/Seoul"
    midnight = dt.datetime.combine(day, dt.time.min, tzinfo=ZoneInfo(zone))
    delta = midnight.astimezone(dt.UTC) - dt.datetime(1970, 1, 1, tzinfo=dt.UTC)
    return delta // dt.timedelta(milliseconds=1)


@dataclass(frozen=True, slots=True)
class Candle:
    """A daily value with an explicit session and explicit adjustment provenance.

    timestamp is a session anchor, not an execution time. This class does not
    infer holidays, completion, signs, adjustment factors or source coverage.
    ``session`` is ``regular``, or ``extended`` when the source includes trades
    after the regular session, so its close can differ from the official one.
    On a US exchange the label is New York midnight, and the prices are kept
    as sent: before the open, the close can lie outside high and low.
    Only 1d is implemented at this stage; unknown scopes must not be
    relabeled to make construction pass. No public serialization helpers.
    """

    symbol: str
    venue: str
    broker: str
    timeframe: str
    timestamp: int
    session_date: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int | None
    adjustment: str
    session: str
    info: Mapping[str, InfoScalar] = field(default_factory=dict, repr=False)
    complete: bool | None = None
    source_timestamp: int | None = None
    retrieved_at: int | None = None
    scope_description: str | None = None

    def __post_init__(self) -> None:
        validate_provenance(self.symbol, self.venue, self.broker, self.scope_description)
        if self.timeframe != "1d":
            raise ValueError("only 1d Candle values are implemented")
        if self.session not in ("regular", "extended"):
            raise ValueError("session must be regular or extended")
        if self.adjustment not in ("raw", "adjusted"):
            raise ValueError("adjustment must be raw or adjusted")
        anchor = _session_anchor(self.session_date, self.venue)
        validate_integer("timestamp", self.timestamp, nullable=False)
        if self.timestamp != anchor:
            raise ValueError("timestamp must match session_date's local midnight anchor")
        for name in ("open", "high", "low", "close"):
            validate_price(name, getattr(self, name), nullable=False)
        if self.venue not in US_LABELS and not (
                self.low <= self.open <= self.high and self.low <= self.close <= self.high):
            raise ValueError("OHLC must satisfy low <= open/close <= high")
        validate_integer("volume", self.volume)
        validate_integer("source_timestamp", self.source_timestamp)
        validate_integer("retrieved_at", self.retrieved_at)
        if self.complete is not None and type(self.complete) is not bool:
            raise ValueError("complete must be bool or None")
        object.__setattr__(self, "info", freeze_info(self.info))

    @property
    def currency(self) -> str:
        """``"USD"`` on a US exchange, otherwise ``"KRW"``. Prices are never converted."""
        return venue_currency(self.venue)

    def __hash__(self) -> int:
        return hash((
            self.symbol, self.venue, self.broker, self.timeframe, self.timestamp,
            self.session_date, self.open, self.high, self.low, self.close, self.volume,
            self.adjustment, self.session, tuple(sorted(self.info.items())),
            self.complete, self.source_timestamp, self.retrieved_at, self.scope_description,
        ))


@dataclass(frozen=True, slots=True)
class MinuteCandle:
    """One minute-based bar exactly as reported. No gap is filled or removed.

    ``timestamp`` is the start of the bar as UTC milliseconds. Kiwoom labels
    the start, as observed paper reads showed. Meritz labels the end, so
    ``minutes`` are taken off. The one-minute KRX bars compared so far held the second at
    their end at Meritz and the second at their start at Kiwoom. ``adjustment`` is ``"unspecified"`` where the
    publisher does not say whether prices are adjusted. Bars outside the regular session can be
    included, minutes can be missing and the newest bar can be unfinished.
    """

    symbol: str
    venue: str
    broker: str
    minutes: int
    timestamp: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int | None
    adjustment: str


@dataclass(frozen=True, slots=True)
class TickCandle:
    """One bar of ``ticks`` trades exactly as reported, or one trade when it is 1.

    ``time`` is the reported ``HH:MM:SS`` on the clock of the exchange, Seoul or New York.
    ``timestamp`` is the same moment as UTC milliseconds. It is ``None`` at Meritz,
    which sends a time without a date. The time of a Kiwoom bar seems to be that
    of its first trade, and US times are whole minutes there. Several bars can have the same time. The list
    is in trading order, oldest first. The newest bar can hold fewer trades.
    """

    symbol: str
    venue: str
    broker: str
    ticks: int
    timestamp: int | None
    time: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int | None
    adjustment: str
