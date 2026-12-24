"""The two Korean markets, and both combined, as each broker names them (ADR 0052 to 0054)."""

from collections.abc import Callable
from dataclasses import replace
from typing import Final, TypeVar, cast

from ktradelink._wire_json import parse_wire_json
from ktradelink.models import OrderBook, Ticker

COMPOSITE_SCOPE: Final = "KRX and NXT combined by the broker"
# Read in market hours and after both markets had closed (ADR 0054).
MERITZ_BOOK_SCOPE: Final = (
    "KRX and NXT combined by the broker; "
    "after both markets had closed its sizes were those of KRX alone")
_Quote = TypeVar("_Quote", Ticker, OrderBook)

# A suffix of the code at Kiwoom, a parameter at Meritz.
KRX_MARKETS = {
    "KRX": {"kiwoom": "", "meritz": "J"},
    "NXT": {"kiwoom": "_NX", "meritz": "NJ"},
    "BROKER_COMPOSITE": {"kiwoom": "_AL", "meritz": "TJ"},
}


def sent_code(broker: str, code: str, venue: str) -> str:
    """The code as the broker receives it. Kiwoom repeats it in its answer."""
    return code + KRX_MARKETS[venue]["kiwoom"] if broker == "kiwoom" else code


def takes_market(broker: str, venue: object) -> bool:
    return type(venue) is str and venue in KRX_MARKETS and broker in KRX_MARKETS[venue]


def decode_market_quote(
    decode: Callable[[str, str, str, str], _Quote], broker: str, symbol: str, venue: str, text: str,
) -> _Quote:
    """Read a Kiwoom or Meritz quote of any Korean market with the native decoder.

    The answer has the same fields in every market, and the native decoder takes
    KRX only. It checks the code as sent. The market asked for is named here.
    """
    if not takes_market(broker, venue):
        return decode(broker, symbol, venue, text)
    quote = decode(broker, sent_code(broker, symbol, venue), "KRX", text)
    if broker == "meritz":
        # Documented for the request only. An answer that names another market is refused.
        root = cast(dict[str, dict[str, object]], parse_wire_json(text))  # The decoder has read it.
        named = root["data"].get("mrkt_div_code")
        if named not in (None, "", KRX_MARKETS[venue][broker]):
            raise ValueError("mrkt_div_code: VenueMismatch")
    if venue == "KRX":
        return quote
    scope = None
    if venue == "BROKER_COMPOSITE":
        scope = MERITZ_BOOK_SCOPE if broker == "meritz" and type(quote) is OrderBook else COMPOSITE_SCOPE
    return replace(quote, symbol=symbol, venue=venue, scope_description=scope)
