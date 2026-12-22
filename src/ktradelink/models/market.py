"""Immutable domestic listing in a broker-supplied market snapshot."""

import re
from dataclasses import dataclass

SECURITY_TYPES = frozenset({
    "STOCK", "FOREIGN_STOCK", "DEPOSITARY_RECEIPT", "INFRASTRUCTURE_FUND", "REIT",
    "ETF", "FOREIGN_ETF", "ETN", "STOCK_WARRANTS",
})


@dataclass(frozen=True, slots=True)
class Market:
    """One listing. The requested market is not proof of trading venue or eligibility.

    Kiwoom reports no ISIN or common-share flag, and a security type only for
    some products. Those stay ``None`` instead of being guessed.
    ``type_label`` and ``status_label`` keep Kiwoom's own text.
    """

    broker: str
    market: str
    symbol: str
    name: str
    security_type: str | None
    is_common_share: bool | None
    isin: str | None
    type_label: str | None = None
    status_label: str | None = None

    def __post_init__(self) -> None:
        required: list[object] = [self.broker, self.market, self.symbol, self.name]
        if self.broker != "kiwoom":
            required += [self.security_type, self.isin]
        optional = (self.security_type, self.isin, self.type_label, self.status_label)
        for value in (*required, *(text for text in optional if text is not None)):
            if type(value) is not str or not value.strip() or not value.isprintable():
                raise ValueError("invalid market text")
        if self.market not in ("KOSPI", "KOSDAQ") or (
            self.security_type is not None and self.security_type not in SECURITY_TYPES
        ):
            raise ValueError("unsupported market or security type")
        if not re.fullmatch("[0-9A-Z]{6}", self.symbol) or (
            self.isin is not None and not re.fullmatch("[A-Z]{2}[0-9A-Z]{9}[0-9]", self.isin)
        ):
            raise ValueError("invalid domestic symbol or ISIN format")
        if type(self.is_common_share) is not bool and (
            self.broker != "kiwoom" or self.is_common_share is not None
        ):
            raise ValueError("is_common_share must be boolean")
