"""Real-time trades and order books, and the gaps between them (ADR 0051)."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from ktradelink.models._validation import venue_currency
from ktradelink.models.order_book import OrderBookLevel, _validate_side


@dataclass(frozen=True, slots=True)
class StreamTrade:
    """One trade as the broker sent it.

    ``time`` is the reported ``HH:MM:SS`` on the clock of the exchange, Seoul or
    New York. US times are whole minutes at Kiwoom. ``timestamp`` is the same moment as UTC
    milliseconds, or ``None`` when no date is sent, as in every Korean trade.
    ``received_at`` is when this computer got the message, in UTC milliseconds.

    ``side`` is who took the price, set only for Korean trades. Kiwoom documents it. At Meritz it
    follows what was observed: ``"1"`` is a sell and ``"2"`` a buy. Its documents say the opposite, but
    nearly all trades compared with Kiwoom contradicted them (ADR 0055).
    ``side_code`` is the broker's own mark, as sent, where its meaning is not certain. For Korean
    trades at Meritz it is that ``"1"`` or ``"2"``. For US trades at Kiwoom it is the sign of the
    volume, ``"+"`` or ``"-"``, which the documents do not explain.
    ``delayed`` is Meritz's own mark for US quotes and otherwise ``None``.
    ``executed_on`` is the market of a Korean trade, ``"KRX"`` or ``"NXT"``. It is ``None`` for US
    trades, and for a trade of both markets combined whose market the broker did not say.
    """

    symbol: str
    venue: str
    broker: str
    price: Decimal
    volume: int
    cumulative_volume: int | None
    side: Literal["buy", "sell"] | None
    side_code: str | None
    time: str
    timestamp: int | None
    received_at: int
    delayed: bool | None = None
    executed_on: str | None = None

    @property
    def currency(self) -> str:
        return venue_currency(self.venue)


@dataclass(frozen=True, slots=True)
class StreamBook:
    """The whole order book of up to ten levels after a change, best price first.

    The time fields are those of ``StreamTrade``. A book has a ``timestamp`` only for
    US shares at Meritz. ``scope_description`` says when the broker combined KRX and NXT.
    """

    symbol: str
    venue: str
    broker: str
    bids: tuple[OrderBookLevel, ...]
    asks: tuple[OrderBookLevel, ...]
    time: str
    timestamp: int | None
    received_at: int
    delayed: bool | None = None
    scope_description: str | None = None

    def __post_init__(self) -> None:
        _validate_side("bids", self.bids)
        _validate_side("asks", self.asks)

    @property
    def currency(self) -> str:
        return venue_currency(self.venue)


@dataclass(frozen=True, slots=True)
class StreamGap:
    """Data is missing between the events before and after this one.

    ``"connection_lost"``: nothing was received until the connection was made again.
    ``"buffer_full"``: the program read too slowly. ``dropped`` is how many events were
    discarded for that reason, and can also be above zero after a lost connection.
    Nothing is filled in.
    """

    reason: Literal["connection_lost", "buffer_full"]
    dropped: int = 0


StreamEvent = StreamTrade | StreamBook | StreamGap
