"""Value-free, allowlisted classifications for market-data failures."""

from dataclasses import dataclass

from ktradelink import errors

# Error objects can also be constructed by callers. Never copy exception
# names, arbitrary reason strings, decoder details or chained exceptions.
_KINDS = {
    errors.AuthenticationError: "authentication",
    errors.BrokerRejected: "rejected",
    errors.BrokerUnavailable: "unavailable",
    errors.ClientClosed: "closed",
    errors.IncompleteMarketData: "incomplete",
    errors.InvalidParameter: "parameter",
    errors.InvalidSymbol: "symbol",
    errors.InvalidVenue: "venue",
    errors.NetworkDisabled: "network_disabled",
    errors.PermissionDenied: "permission",
    errors.RateLimitExceeded: "throttled",
    errors.ResponseSchemaError: "schema",
    errors.TransportError: "transport",
    errors.UnsupportedCapability: "unsupported",
}
_REASONS = (
    "deadline_exceeded", "deadline_worker_unavailable", "native_decoder_unavailable",
    "local_rate_limit", "http_rate_limited", "https_connect_failed", "tls_handshake_failed",
    "request_write_failed_or_unknown", "response_headers_unavailable", "response_body_read_failed",
    "response_body_exceeds_library_limit", "token_request_in_flight", "market_list_in_flight",
    "client_inherited_from_another_process",
    "db_prior_token_uncertain", "meritz_explicit_device_required", "broker_request_rejected",
    "quote_api_id_mismatch", "quote_symbol_unverified", "quote_signed_price",
    "quote_signed_zero", "quote_rejected_by_decoder", "quote_provenance_mismatch",
    "broker_environment_mismatch", "broker_credentials_rejected", "broker_ip_mismatch",
    "broker_device_authentication_failed", "broker_rate_limit_exceeded", "broker_token_expired",
    "broker_token_rejected", "broker_paper_route_unsupported", "token_response_invalid_or_unverified",
    "token_reissued_with_unverifiable_expiry", "newer_token_already_cached",
    "daily_more_pages_indicated", "daily_coverage_unproven", "daily_bar_on_closure",
)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """A failure category, stage, delivery classification and optional known code."""

    category: str
    stage: str
    delivery: str
    code: str | None


def diagnose(error: Exception) -> Diagnostic:
    """Classify a caught error without including user input or broker messages."""
    if type(error) not in _KINDS or not isinstance(error, errors.KTradeLinkError):
        return Diagnostic("unexpected", "unknown", "unknown", None)
    stage = error.stage
    delivery = error.delivery
    reason = error.reason
    return Diagnostic(
        _KINDS[type(error)],
        stage if type(stage) is str and stage in ("token", "quote") else "request",
        delivery.value if type(delivery) is errors.DeliveryState else "unknown",
        reason if type(reason) is str and reason in _REASONS else None,
    )
