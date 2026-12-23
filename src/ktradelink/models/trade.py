"""One executed trade of a share (ADR 0053)."""

from dataclasses import dataclass
from decimal import Decimal

from ktradelink.models._validation import venue_currency


@dataclass(frozen=True, slots=True)
class Trade:
    """One trade from a broker's trade list, as reported. It is not a bar.

    ``time`` is the reported ``HH:MM:SS`` on the clock of the exchange, Seoul or New
    York. No list sends a date, so there is no timestamp. Kiwoom gives US times in whole
    minutes. Many trades can have the same time. The list is in trading order, oldest first.

    ``cumulative_volume`` is the volume of the day up to this trade. US lists have none.
    ``executed_on`` is ``"KRX"`` or ``"NXT"``. With ``venue="BROKER_COMPOSITE"`` it is what the
    broker says of each trade. It is ``None`` for US shares and where nothing is said.
    ``side_code`` is the sign Kiwoom puts before the volume, ``"+"`` or ``"-"``. The
    documents of its trade lists do not explain it. Meritz sends no such mark.
    """

    symbol: str
    venue: str
    broker: str
    price: Decimal
    volume: int
    time: str
    cumulative_volume: int | None
    executed_on: str | None
    side_code: str | None

    @property
    def currency(self) -> str:
        return venue_currency(self.venue)
