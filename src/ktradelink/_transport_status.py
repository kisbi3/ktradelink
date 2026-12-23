"""Shared HTTP status rules and request-bound transport errors. No I/O."""

from __future__ import annotations

import weakref
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from ktradelink.errors import DeliveryState, KTradeLinkError

if TYPE_CHECKING:
    from ktradelink._diagnostics import GatewayStatus
    from ktradelink._https_transport import WireRequest


@dataclass(frozen=True, slots=True)
class RequestFailure:
    """Static facts for a public error. Construct the exception on the caller's side."""

    error_cls: type[KTradeLinkError]
    reason: str
    stage: str | None = None
    delivery: DeliveryState = DeliveryState.NOT_SENT
    detail: str | None = None

    def exception(self) -> KTradeLinkError:
        return self.error_cls(self.reason, stage=self.stage, delivery=self.delivery,
                              detail=self.detail)


class TransportFailure(Enum):
    INVALID_REQUEST = "invalid_http_request"
    NOT_ENABLED = "real_network_disabled"
    STALE_CREDENTIAL = "credential_changed_before_send"
    TOKEN_UNAVAILABLE = "token_invalid_before_send"
    TOKEN_IN_FLIGHT = "token_exchange_already_in_flight"
    QUOTE_IN_FLIGHT = "toss_quote_write_in_flight"
    EVIDENCE_MISSING = "broker_wire_contract_not_verified"
    DEADLINE = "deadline_exceeded"
    GIVEN_UP = "stream_closed"
    CAPACITY = "deadline_worker_unavailable"
    CONNECT = "https_connect_failed"
    TLS = "tls_handshake_failed"
    WRITE = "request_write_failed_or_unknown"
    RESPONSE = "response_headers_unavailable"
    READ = "response_body_read_failed"
    OVERSIZED = "response_body_exceeds_library_limit"
    REDIRECT = "redirect_refused"
    UNAUTHORIZED = "http_unauthorized"
    FORBIDDEN = "http_forbidden"
    LOCAL_LIMIT = "local_rate_limit"
    RATE_LIMITED = "http_rate_limited"
    SERVER = "http_server_error"
    TOKEN_REJECTED = "broker_token_rejected"
    TOKEN_EXPIRED = "broker_token_expired"
    BROKER_LIMIT = "broker_rate_limit_exceeded"
    REFUSED = "broker_request_rejected"
    WEB_PAGE = "broker_answered_with_web_page"
    CREDENTIALS = "broker_credentials_rejected"
    ENVIRONMENT = "broker_environment_mismatch"
    ADDRESS = "broker_ip_mismatch"
    PERMISSION = "broker_permission_denied"
    HTTP = "http_status_rejected"

    @property
    def rejects_token(self) -> bool:
        return self in (TransportFailure.UNAUTHORIZED, TransportFailure.TOKEN_REJECTED,
                        TransportFailure.TOKEN_EXPIRED)


def http_failure(status: object) -> TransportFailure | None:
    """Accept only an exact 200. Broker-specific body checks follow separately."""
    if type(status) is not int or not 100 <= status <= 599:
        return TransportFailure.RESPONSE
    if status == 200:
        return None
    if 300 <= status < 400:
        return TransportFailure.REDIRECT
    if status == 401:
        return TransportFailure.UNAUTHORIZED
    if status == 403:
        return TransportFailure.FORBIDDEN
    if status == 429:
        return TransportFailure.RATE_LIMITED
    if 500 <= status <= 599:
        return TransportFailure.SERVER
    return TransportFailure.HTTP


class ResponseReceipt:
    """One send's rejection evidence, even when cleanup is interrupted."""

    __slots__ = ("rejected_request",)

    def __init__(self) -> None:
        self.rejected_request: weakref.ReferenceType[WireRequest] | None = None

    def received(self, request: WireRequest, failure: TransportFailure | None) -> None:
        if failure is not None and failure.rejects_token:
            self.rejected_request = weakref.ref(request)

    def rejects(self, request: WireRequest) -> bool:
        return self.rejected_request is not None and self.rejected_request() is request


class TransportError(RuntimeError):
    """Only static classifications; no URL, headers, body, or origin exception.

    ``diagnostic`` is ``None`` unless the sender opted in with
    ``collect_diagnostics=True`` and an HTTP error response carried a status
    envelope. It holds only the sanitised, redacted code and message from
    ``_diagnostics.gateway_status`` and never appears in ``str``/``repr``.
    """

    def __init__(self, kind: TransportFailure, delivery: DeliveryState,
                 diagnostic: GatewayStatus | None = None, *, unauthorized: bool = False,
                 detail: str | None = None):
        # A shallow copy shares field values but is a different send. Never
        # retain a request or its credentials just to identify a rejection.
        self._rejected_request: weakref.ReferenceType[WireRequest] | None = None
        self.unauthorized = unauthorized or kind.rejects_token
        self.kind = kind
        self.delivery = delivery
        self.diagnostic = diagnostic
        self.detail = detail  # A short broker code such as "rsp_cd: IGW50024", or None.
        super().__init__(kind.value)

    def bind_rejection(self, receipt: ResponseReceipt) -> None:
        if self.unauthorized and self._rejected_request is None:
            self._rejected_request = receipt.rejected_request

    def rejects(self, request: WireRequest) -> bool:
        return (self.unauthorized and self._rejected_request is not None
                and self._rejected_request() is request)
