"""Value-free, allowlisted classifications for read failures."""

from dataclasses import dataclass

from ktradelink import errors

# Error objects can also be constructed by callers. Never copy exception
# names, arbitrary reason strings, decoder details or chained exceptions.
_KINDS = {
    errors.AuthenticationError: "authentication",
    errors.BrokerRejected: "rejected",
    errors.BrokerUnavailable: "unavailable",
    errors.ClientClosed: "closed",
    errors.IncompleteAccountData: "incomplete",
    errors.IncompleteMarketData: "incomplete",
    errors.InvalidParameter: "parameter",
    errors.InvalidSymbol: "symbol",
    errors.InvalidVenue: "venue",
    errors.NetworkDisabled: "network_disabled",
    errors.OrderOutcomeUnknown: "order_unknown",
    errors.PermissionDenied: "permission",
    errors.RateLimitExceeded: "throttled",
    errors.ResponseSchemaError: "schema",
    errors.TransportError: "transport",
    errors.UnsupportedCapability: "unsupported",
}
_REASONS = (
    "symbol_must_be_six_uppercase_alphanumerics",
    "async_read_capacity", "async_worker_unavailable", "async_read_failed",
    "deadline_exceeded", "deadline_worker_unavailable", "native_decoder_unavailable",
    "local_rate_limit", "http_rate_limited", "https_connect_failed", "tls_handshake_failed",
    "request_write_failed_or_unknown", "response_headers_unavailable", "response_body_read_failed",
    "response_body_exceeds_library_limit", "token_request_in_flight", "market_list_in_flight",
    "token_invalid_before_send", "token_exchange_already_in_flight", "toss_quote_write_in_flight",
    "credential_changed_before_send", "http_unauthorized", "http_forbidden",
    "http_server_error", "http_status_rejected", "redirect_refused", "clock_unavailable",
    "invalid_http_request", "real_network_disabled", "broker_wire_contract_not_verified",
    "token_rejected_by_broker", "token_response_not_received_by_transport",
    "token_expiry_timezone_not_supplied", "caller_acknowledgement_not_supplied",
    "key_folder_unavailable", "key_folder_ambiguous", "key_account_not_selected", "key_pair_missing",
    "key_folder_unsafe", "credentials_for_another_connection",
    "key_file_unsafe", "key_file_unreadable", "invalid_account_ending", "invalid_key_folder",
    "meritz_device_not_found",
    "invalid_us_symbol", "us_symbol_not_found", "us_symbol_spelling_unverified",
    "us_lookup_more_pages_indicated", "us_lookup_continuation_invalid",
    "us_account_and_orders_paper_only", "us_account_read_takes_no_symbol",
    "us_orders_are_limit_only", "us_order_change_takes_no_share_count",
    "positive_dollar_price_required", "order_book_limit_out_of_range",
    "listing_required", "listing_venue_required", "venue_not_supported", "broker_not_registered",
    "client_inherited_from_another_process",
    "db_prior_token_uncertain", "meritz_explicit_device_required", "broker_request_rejected",
    "broker_answered_with_web_page",
    "quote_api_id_mismatch", "quote_symbol_unverified",
    "quote_status_missing", "quote_status_invalid", "quote_status_not_success",
    "quote_response_not_utf8", "quote_response_not_a_json_object",
    "quote_ambiguous_result_and_error", "order_book_depth_mismatch", "composite_book_mismatch",
    "token_response_unbound", "quote_response_unbound", "quote_status_conflict",
    "quote_rejected_by_decoder", "quote_provenance_mismatch",
    "broker_environment_mismatch", "broker_credentials_rejected", "broker_ip_mismatch",
    "broker_permission_denied",
    "broker_device_authentication_failed", "broker_rate_limit_exceeded", "broker_token_expired",
    "broker_token_rejected", "broker_paper_route_unsupported", "token_response_invalid_or_unverified",
    "token_reissued_with_unverifiable_expiry", "newer_token_already_cached",
    "daily_more_pages_indicated", "daily_coverage_unproven", "daily_bar_on_closure",
    "account_access_not_enabled", "account_route_not_enabled", "account_more_pages_indicated",
    "account_continuation_invalid", "broker_method_not_enabled",
    "alphanumeric_symbol_not_evidenced_for_broker", "client_closed", "engine_closed",
    "network_not_enabled", "daily_api_id_mismatch", "daily_continuation_invalid",
    "daily_page_dates_invalid", "daily_page_invalid", "daily_provenance_mismatch",
    "daily_route_not_enabled", "invalid_daily_interval_or_limit", "invalid_daily_options",
    "invalid_market_options", "market_list_not_enabled", "market_more_pages_indicated",
    "invalid_minute_options", "minute_route_not_enabled",
    "invalid_tick_options", "tick_route_not_enabled",
    "invalid_trade_options", "trade_route_not_enabled",
    "broker_paper_market_closed", "broker_paper_account_not_for_orders",
    "broker_paper_account_ended",
    "order_access_not_enabled", "order_route_not_enabled",
    "live_orders_not_acknowledged", "live_orders_opt_in_without_live_orders",
    "order_refused_by_broker", "order_held_by_warning", "order_not_in_open_list",
    "meritz_orders_are_limit_only", "order_answer_contradictory", "order_result_unavailable",
    "invalid_order_limit", "order_limits_without_orders", "order_quantity_above_limit",
    "order_value_above_limit", "order_value_limit_missing_for_currency", "order_limit_needs_share_count",
    "market_order_value_unknown",
    "invalid_order_side", "invalid_order_id", "explicit_order_type_required",
    "explicit_share_count_required", "positive_whole_won_price_required", "unexpected_order_price",
    "websockets_not_installed", "invalid_stream_options", "stream_not_enabled",
    "stream_channel_not_enabled",
    "too_many_stream_subscriptions", "stream_already_open", "stream_closed",
    "stream_connect_failed", "stream_connection_lost", "stream_answer_timeout",
    "stream_answer_unexpected", "stream_message_invalid", "stream_sign_in_refused",
    "stream_refused_by_broker", "stream_session_limit", "stream_closed_by_broker",
    "stream_reconnect_failed", "stream_failed",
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
    try:
        stage = error.stage
        delivery = error.delivery
        reason = error.reason
    except AttributeError:
        # Public exceptions can be constructed or modified outside the SDK.
        return Diagnostic("unexpected", "unknown", "unknown", None)
    return Diagnostic(
        _KINDS[type(error)],
        stage if type(stage) is str and stage in ("token", "quote", "order", "stream") else "request",
        delivery.value if type(delivery) is errors.DeliveryState else "unknown",
        reason if type(reason) is str and reason in _REASONS else None,
    )


_ACTIONS = {
    "async_read_capacity": "check_async_capacity",
    "async_worker_unavailable": "check_worker_pool",
    "broker_ip_mismatch": "check_registered_ip",
    "broker_credentials_rejected": "check_credentials_and_environment",
    "broker_environment_mismatch": "check_environment",
    "broker_paper_route_unsupported": "check_paper_support",
    "broker_device_authentication_failed": "check_device_registration",
    "meritz_explicit_device_required": "check_device_registration",
    "broker_token_expired": "check_session",
    "broker_token_rejected": "check_session",
    "token_invalid_before_send": "check_session",
    "http_unauthorized": "check_session",
    "credential_changed_before_send": "check_credentials_and_environment",
    "token_response_invalid_or_unverified": "check_token_contract",
    "token_reissued_with_unverifiable_expiry": "check_token_contract",
    "quote_provenance_mismatch": "check_response_source",
    "token_response_unbound": "check_response_source",
    "quote_response_unbound": "check_response_source",
    "quote_status_conflict": "check_response_source",
    "quote_status_missing": "check_response_source",
    "quote_status_invalid": "check_response_source",
    "order_book_depth_mismatch": "check_response_source",
    "redirect_refused": "check_response_source",
    "http_status_rejected": "check_response_source",
    "http_server_error": "check_broker_status",
    "quote_status_not_success": "check_broker_status",
    "quote_symbol_unverified": "check_response_source",
    "quote_api_id_mismatch": "check_response_source",
    "local_rate_limit": "check_request_budget",
    "http_rate_limited": "check_request_budget",
    "broker_rate_limit_exceeded": "check_request_budget",
    "native_decoder_unavailable": "check_native_install",
    "broker_paper_market_closed": "check_market_hours",
    "broker_paper_account_not_for_orders": "check_paper_account",
    "broker_paper_account_ended": "check_paper_account",
    "order_refused_by_broker": "check_order_details",
    "order_held_by_warning": "check_order_details",
    "order_not_in_open_list": "check_order_details",
    "order_quantity_above_limit": "check_order_details",
    "order_value_above_limit": "check_order_details",
    "order_value_limit_missing_for_currency": "check_order_details",
    "order_limit_needs_share_count": "check_order_details",
    "market_order_value_unknown": "check_order_details",
    "key_folder_unavailable": "check_key_files",
    "key_folder_ambiguous": "check_key_files",
    "key_account_not_selected": "check_key_files",
    "key_pair_missing": "check_key_files",
    "key_folder_unsafe": "check_key_files",
    "credentials_for_another_connection": "check_key_files",
    "key_file_unsafe": "check_key_files",
    "key_file_unreadable": "check_key_files",
    "stream_closed_by_broker": "check_other_connections",
    "stream_session_limit": "check_other_connections",
    "stream_sign_in_refused": "check_session",
}


def recovery_hint(report: Diagnostic) -> str:
    """A fixed action code for an operator. Never retry or echo upstream text."""
    if type(report) is not Diagnostic:
        return "review_failure"
    if report.category == "order_unknown":
        return "check_open_orders_and_fills"
    if type(report.delivery) is not str or report.delivery not in ("not_sent", "response_received"):
        return "verify_delivery_before_retry"
    if type(report.code) is str and report.code in _ACTIONS:
        return _ACTIONS[report.code]
    return "review_failure"
