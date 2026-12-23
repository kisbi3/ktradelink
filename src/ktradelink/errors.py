"""Public, experimental error taxonomy for ``ktradelink.connect`` clients.

Every error carries only static text: a ``reason`` code chosen by this
library, the request ``stage`` it concerns and a ``delivery`` state. No error
contains a credential, token, header value, URL query, response body or
upstream message, and none chains the private exception that caused it
(``__cause__`` and ``__context__`` are ``None``).

``delivery`` describes the request named by ``stage``:

- ``NOT_SENT``: nothing of that request was written to the network.
- ``UNKNOWN``: the request may have reached the broker. **Never treat it as
  safe to repeat** for a non-idempotent operation; for a token request it may
  have issued a token that this client did not keep.
- ``RESPONSE_RECEIVED``: the broker answered; the answer was rejected.

HTTP-status-based classes (``AuthenticationError`` for 401, ``PermissionDenied``
for 403, ``RateLimitExceeded`` for 429, ``BrokerUnavailable`` for 5xx) follow
the generic HTTP meaning of the status. A bounded Meritz 500 envelope
can identify a token, throttle or business rejection (ADR 0026).
Under ADR 0017, pinned KIS and Kiwoom
HTTP-200 body codes also map to ``RateLimitExceeded``, ``AuthenticationError``
and ``UnsupportedCapability`` using static library reasons only; unmapped
codes stay ``BrokerRejected``. Raw upstream messages are never exposed. A refused
Kiwoom account or order request carries its short numeric codes in ``detail``.
"""

from enum import Enum

__all__ = [
    "AuthenticationError",
    "BrokerRejected",
    "BrokerUnavailable",
    "ClientClosed",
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
]


class DeliveryState(Enum):
    """Whether the request named by an error's ``stage`` reached the broker."""

    NOT_SENT = "not_sent"
    UNKNOWN = "may_have_been_sent"
    RESPONSE_RECEIVED = "response_received"


_STAGES = (None, "token", "quote", "order", "stream")


def _rebuild(cls, reason, delivery, stage, detail):
    return cls(reason, delivery=delivery, stage=stage, detail=detail)


class KTradeLinkError(Exception):
    """Base class. ``reason``/``stage``/``detail`` are static library strings.

    ``detail`` holds a decoder's static ``"<field>: <Kind>"`` text, never a
    value. For a refused Kiwoom account or order request it holds only the
    broker's short numeric codes (ADR 0035).
    """

    def __init__(self, reason: str, *, delivery: DeliveryState = DeliveryState.NOT_SENT,
                 stage: str | None = None, detail: str | None = None):
        if type(reason) is not str or not reason:
            raise TypeError("reason must be a non-empty str")
        if type(delivery) is not DeliveryState:
            raise TypeError("delivery must be a DeliveryState")
        if stage not in _STAGES:
            raise TypeError("stage must be None, 'token', 'quote', 'order' or 'stream'")
        if detail is not None and type(detail) is not str:
            raise TypeError("detail must be a str or None")
        self.reason = reason
        self.delivery = delivery
        self.stage = stage
        self.detail = detail
        text = f"{reason} (stage={stage or 'request'}, delivery={delivery.value})"
        if detail is not None:
            text += f" [{detail}]"
        super().__init__(text)

    def __reduce__(self):
        return (_rebuild, (type(self), self.reason, self.delivery, self.stage, self.detail))


class InvalidSymbol(KTradeLinkError):
    """The symbol is not exactly six ASCII ``[0-9A-Z]`` characters (ADR 0016).

    Nothing is case-folded, trimmed or stripped: lowercase, whitespace and
    native prefixes or suffixes (``A005930``, ``005930_NX``) are rejected. A
    well-formed alphanumeric symbol for a broker without evidence of such
    codes raises ``UnsupportedCapability`` instead. US symbols have their own
    rule. ``us_symbol_not_found`` means the broker lists no such symbol, and
    ``us_symbol_spelling_unverified`` that its spelling there is not published.
    """


class InvalidVenue(KTradeLinkError):
    """The venue is not one of the spec's venue names."""


class InvalidParameter(KTradeLinkError):
    """An argument is malformed, unknown or not accepted yet (e.g. ``params``)."""


class IncompleteAccountData(KTradeLinkError):
    """The broker indicated more rows than the single page that was read."""


class OrderOutcomeUnknown(KTradeLinkError):
    """An order instruction was written, but nothing proves what became of it.

    The broker may have accepted it. **Never send it again** before checking
    ``fetch_open_orders`` and ``fetch_fills``. This covers timeouts, lost or
    unreadable answers and every HTTP error status.
    """


class IncompleteMarketData(KTradeLinkError):
    """The requested history cannot be established within the page budget."""


class UnsupportedCapability(KTradeLinkError):
    """The broker, environment, venue or capability is not enabled here."""


class NetworkDisabled(KTradeLinkError):
    """The client was created without ``allow_network=True``; nothing was sent."""


class ClientClosed(KTradeLinkError):
    """The client was closed; its credentials and token were dropped."""


class AuthenticationError(KTradeLinkError):
    """HTTP 401 or a pinned KIS/Kiwoom HTTP-200 auth/environment error code (ADR 0017)."""


class PermissionDenied(KTradeLinkError):
    """HTTP 403 from the broker (generic HTTP meaning, not a verified code)."""


class RateLimitExceeded(KTradeLinkError):
    """HTTP 429 or a pinned KIS/Kiwoom HTTP-200 throttle code (ADR 0017). Never retried."""


class BrokerUnavailable(KTradeLinkError):
    """HTTP 5xx from the broker. Nothing is retried automatically."""


class TransportError(KTradeLinkError):
    """Connection, TLS, write, read, redirect or other non-success HTTP failure.

    Check ``delivery``: ``UNKNOWN`` means the request may have been received.
    """


class BrokerRejected(KTradeLinkError):
    """HTTP 200 whose body carries an unmapped non-success broker status (ADR 0017).

    Upstream messages are never exposed. Only a refused Kiwoom account or
    order request shows its numeric codes, in ``detail``.
    """


class ResponseSchemaError(KTradeLinkError):
    """HTTP 200 whose body is missing, malformed or fails the strict decoder."""
