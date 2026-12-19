"""KTradeLink: a future unified Python interface for Korean securities brokers.

Experimental KRX candidates include ``fetch_ticker`` for KIS, Kiwoom, LS,
DB, Toss and Meritz, ``fetch_order_book`` for KIS, Kiwoom and DB, and bounded adjusted
``fetch_ohlcv`` for Kiwoom. Toss adds explicit composite depth and board listings.
Tests use synthetic inputs and mocked HTTPS. The separate simulation module
replays local data and simulates fills with no credential or network path.
Live and paper gateways remain unverified.
Network access is off by default. There are no broker account, order or
streaming operations.
"""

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
    IncompleteMarketData,
    InvalidParameter,
    InvalidSymbol,
    InvalidVenue,
    KTradeLinkError,
    NetworkDisabled,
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
    "IncompleteMarketData",
    "InvalidParameter",
    "InvalidSymbol",
    "InvalidVenue",
    "KTradeLinkError",
    "NetworkDisabled",
    "PermissionDenied",
    "RateLimitExceeded",
    "ResponseSchemaError",
    "TransportError",
    "UnsupportedCapability",
    "__version__",
    "capabilities",
    "connect",
]
