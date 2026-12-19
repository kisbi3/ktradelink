"""Immutable domestic listing in a broker-supplied market snapshot."""

import re
from dataclasses import dataclass

SECURITY_TYPES = frozenset({
    "STOCK", "FOREIGN_STOCK", "DEPOSITARY_RECEIPT", "INFRASTRUCTURE_FUND", "REIT",
    "ETF", "FOREIGN_ETF", "ETN", "STOCK_WARRANTS",
})


@dataclass(frozen=True, slots=True)
class Market:
    """One listing. The requested market is not proof of trading venue or eligibility."""

    broker: str
    market: str
    symbol: str
    name: str
    security_type: str
    is_common_share: bool
    isin: str

    def __post_init__(self) -> None:
        for value in (self.broker, self.market, self.symbol, self.name, self.security_type, self.isin):
            if type(value) is not str or not value.strip() or not value.isprintable():
                raise ValueError("invalid market text")
        if self.market not in ("KOSPI", "KOSDAQ") or self.security_type not in SECURITY_TYPES:
            raise ValueError("unsupported market or security type")
        if not re.fullmatch("[0-9A-Z]{6}", self.symbol) or not re.fullmatch(
            "[A-Z]{2}[0-9A-Z]{9}[0-9]", self.isin
        ):
            raise ValueError("invalid domestic symbol or ISIN format")
        if type(self.is_common_share) is not bool:
            raise ValueError("is_common_share must be boolean")
