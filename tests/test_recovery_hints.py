"""Operator hints must stay safe for user-constructed diagnostics."""

import pytest

from ktradelink.diagnostics import Diagnostic, diagnose, recovery_hint
from ktradelink.errors import DeliveryState, ResponseSchemaError


@pytest.mark.parametrize(("code", "hint"), [
    ("broker_environment_mismatch", "check_environment"),
    ("broker_ip_mismatch", "check_registered_ip"),
    ("broker_credentials_rejected", "check_credentials_and_environment"),
    ("broker_token_expired", "check_session"),
    ("token_reissued_with_unverifiable_expiry", "check_token_contract"),
    ("quote_signed_price", "verify_price_sign"),
    ("quote_signed_zero", "verify_zero_price"),
    ("quote_symbol_unverified", "check_response_source"),
    ("token_response_unbound", "check_response_source"),
    ("quote_response_unbound", "check_response_source"),
    ("quote_status_conflict", "check_response_source"),
    ("broker_rate_limit_exceeded", "check_request_budget"),
    ("local_rate_limit", "check_request_budget"),
    ("native_decoder_unavailable", "check_native_install"),
    ("SYNTHETIC_UPSTREAM_MESSAGE", "review_failure"),
])
def test_operator_action_is_allowlisted(code, hint):
    error = ResponseSchemaError(code, stage="quote", delivery=DeliveryState.RESPONSE_RECEIVED)
    assert recovery_hint(diagnose(error)) == hint


@pytest.mark.parametrize("delivery", ["unknown", "may_have_been_sent", None, [], "SYNTHETIC"])
def test_uncertain_delivery_has_priority(delivery):
    assert recovery_hint(Diagnostic("throttled", "quote", delivery, "local_rate_limit")) == (
        "verify_delivery_before_retry"
    )


def test_arbitrary_diagnostic_fields_are_never_echoed():
    assert recovery_hint(Diagnostic("SYNTHETIC", "SYNTHETIC", "not_sent", [])) == "review_failure"
    assert recovery_hint(object()) == "review_failure"


@pytest.mark.parametrize("field", ["stage", "delivery", "reason"])
def test_incomplete_sdk_error_has_no_trusted_fields(field):
    error = ResponseSchemaError("SYNTHETIC_UPSTREAM_MESSAGE", stage="quote")
    delattr(error, field)
    assert diagnose(error) == Diagnostic("unexpected", "unknown", "unknown", None)
