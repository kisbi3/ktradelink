"""KTradeLink: a future unified Python interface for Korean securities brokers.

Experimental KRX candidates include ``fetch_ticker`` for KIS, Kiwoom, LS,
DB, Toss and Meritz, ``fetch_order_book`` for KIS, Kiwoom, DB and Meritz, and bounded adjusted
``fetch_ohlcv`` for Kiwoom and Meritz. Kiwoom also has minute bars. Toss and Kiwoom list
boards and Toss adds explicit composite depth.
Tests use synthetic inputs and mocked HTTPS. The separate simulation module
replays local data with no credential or network path.
Few gateway reads have been checked, see the documentation.
Network access is off by default. A Kiwoom paper or Meritz live account can be
read, and Kiwoom paper orders sent, after separate opt-ins. There are no live
order or streaming operations.
"""

from ktradelink._open import load_credentials, open_broker
from ktradelink._public_client import (
    BrokerClient,
    Capability,
    Credentials,
    capabilities,
    connect,
)
from ktradelink.errors import (
    AuthenticationError,
    BrokerRejected,
    BrokerUnavailable,
    ClientClosed,
    DeliveryState,
    IncompleteAccountData,
    IncompleteMarketData,
    InvalidParameter,
    InvalidSymbol,
    InvalidVenue,
    KTradeLinkError,
    NetworkDisabled,
    OrderOutcomeUnknown,
    PermissionDenied,
    RateLimitExceeded,
    ResponseSchemaError,
    TransportError,
    UnsupportedCapability,
)

__version__ = "0.0.0.dev0"

__all__ = [
    "AuthenticationError",
    "BrokerClient",
    "BrokerRejected",
    "BrokerUnavailable",
    "Capability",
    "ClientClosed",
    "Credentials",
    "DeliveryState",
    "IncompleteAccountData",
    "IncompleteMarketData",
    "InvalidParameter",
    "InvalidSymbol",
    "InvalidVenue",
    "KTradeLinkError",
    "NetworkDisabled",
    "OrderOutcomeUnknown",
    "PermissionDenied",
    "RateLimitExceeded",
    "ResponseSchemaError",
    "TransportError",
    "UnsupportedCapability",
    "__version__",
    "capabilities",
    "connect",
    "load_credentials",
    "open_broker",
]
