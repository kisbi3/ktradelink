"""KTradeLink: a future unified Python interface for Korean securities brokers.

Experimental KRX candidates include ``fetch_ticker`` for KIS, Kiwoom, LS,
DB, Toss and Meritz, ``fetch_order_book`` for KIS, Kiwoom, DB and Meritz, and bounded adjusted
``fetch_ohlcv`` for Kiwoom and Meritz, with minute and tick bars. Toss and Kiwoom list
boards and Toss adds explicit composite depth.
Tests use synthetic inputs and mocked HTTPS. The separate simulation module
replays local data with no credential or network path.
Few gateway reads have been checked, see the documentation.
Network access is off by default. A Kiwoom or Meritz account can be read,
and Kiwoom orders sent, after separate opt-ins. Live orders need one more.
``BrokerClient.stream`` receives real-time trades and order books at Kiwoom and Meritz.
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
