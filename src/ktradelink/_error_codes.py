"""Pinned, broker-specific HTTP-200 quote and token body error classification.

Every mapping below comes from that broker's own pinned publisher evidence in
``docs/brokers/rate-limit-error-evidence-2026-11-05.md`` and
``docs/brokers/paper-environment-evidence-2026-11-05.md``. Codes are **never**
transferred across brokers (G-E1), and upstream messages or unmapped native
codes are **never** surfaced in public exceptions.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from ktradelink.errors import (
    AuthenticationError,
    BrokerRejected,
    KTradeLinkError,
    PermissionDenied,
    RateLimitExceeded,
    UnsupportedCapability,
)


@dataclass(frozen=True, slots=True)
class BodyErrorDecision:
    """Static public error mapping for a non-success HTTP-200 body."""

    error_cls: type[KTradeLinkError]
    reason: str
    drop_token: bool = False


_DEFAULT_REJECTION = BodyErrorDecision(BrokerRejected, "quote_status_not_success")

# KIS: root ``msg_cd`` (string) on non-"0" ``rt_cd`` responses.
# Evidence: EGW00201 (rate-limit ledger K1/K8), EGW00123 (legacy K19),
# MCA00124 (paper-environment ledger K20).
_KIS_BODY_CODES: dict[str, BodyErrorDecision] = {
    "EGW00201": BodyErrorDecision(RateLimitExceeded, "broker_rate_limit_exceeded"),
    "EGW00123": BodyErrorDecision(
        AuthenticationError, "broker_token_expired", drop_token=True,
    ),
    "MCA00124": BodyErrorDecision(AuthenticationError, "broker_environment_mismatch"),
}

# Kiwoom REST: root ``return_code`` (exact int, never bool) on non-0 responses.
# Evidence: 1700-1702 (W1/W4 RATE_LIMIT_CODES), 8005/8031/8103 (W4 L84-96),
# 8030 (paper-environment ledger W1), 8104 (W1 / capability inventory).
_KIWOOM_BODY_CODES: dict[int, BodyErrorDecision] = {
    1700: BodyErrorDecision(RateLimitExceeded, "broker_rate_limit_exceeded"),
    1701: BodyErrorDecision(RateLimitExceeded, "broker_rate_limit_exceeded"),
    1702: BodyErrorDecision(RateLimitExceeded, "broker_rate_limit_exceeded"),
    8005: BodyErrorDecision(
        AuthenticationError, "broker_token_rejected", drop_token=True,
    ),
    8031: BodyErrorDecision(
        AuthenticationError, "broker_token_rejected", drop_token=True,
    ),
    8103: BodyErrorDecision(
        AuthenticationError, "broker_token_rejected", drop_token=True,
    ),
    8030: BodyErrorDecision(AuthenticationError, "broker_environment_mismatch"),
    8104: BodyErrorDecision(UnsupportedCapability, "broker_paper_route_unsupported"),
}


def kis_quote_failure(code: object) -> BodyErrorDecision | None:
    """Look up only documented KIS failures, including on a contradictory success."""
    return _KIS_BODY_CODES.get(code) if type(code) is str else None


# W3/W4, ADR 0017: the first REST marker only. WebSocket CODE= is out of scope.
_KIWOOM_REST_MARKER = re.compile(r"\[([0-9]{3,5}):")


def kiwoom_rest_marker(message: object) -> str | None:
    """Digits of the first ``[NNNN:`` marker in ``return_msg``, never its text."""
    marker = _KIWOOM_REST_MARKER.search(message) if type(message) is str else None
    return None if marker is None else marker[1]


def classify_quote_body_error(
    broker: str, root: Mapping[str, object],
) -> BodyErrorDecision:
    """Classify a non-success HTTP-200 quote JSON root object for ``broker``.

    Unknown brokers, missing/wrong-typed code fields and unmapped codes all
    fail closed to ``BrokerRejected("quote_status_not_success")`` without
    dropping the cached token or leaking upstream text.
    """
    if broker == "kis":
        return kis_quote_failure(root.get("msg_cd")) or _DEFAULT_REJECTION
    if broker == "kiwoom":
        code = root.get("return_code")
        if type(code) is int:  # excludes bool
            if code == 3 and kiwoom_rest_marker(root.get("return_msg")) == "8005":
                return _KIWOOM_BODY_CODES[8005]
            return _KIWOOM_BODY_CODES.get(code, _DEFAULT_REJECTION)
        return _DEFAULT_REJECTION
    if broker == "meritz" and root.keys() <= {"rsp_cd", "rsp_msg"}:
        code = root.get("rsp_cd")
        if type(code) is str and type(root.get("rsp_msg", "")) is str:
            if code in ("EGW00121", "EGW00123"):
                reason = "broker_token_expired" if code == "EGW00123" else "broker_token_rejected"
                return BodyErrorDecision(AuthenticationError, reason, drop_token=True)
            if code == "EGW00200":
                return BodyErrorDecision(RateLimitExceeded, "broker_rate_limit_exceeded")
    # LS has no documented REST throttle or token-invalid body code (G-E16).
    return _DEFAULT_REJECTION


# W1 is a broker-wide error catalog. The token route has its own allowlist:
# a quote-only cache eviction decision must never trigger a token refresh.
_CREDENTIALS = BodyErrorDecision(AuthenticationError, "broker_credentials_rejected")
_DEVICE = BodyErrorDecision(AuthenticationError, "broker_device_authentication_failed")
_KIWOOM_TOKEN_CODES = {
    1700: _KIWOOM_BODY_CODES[1700],
    1701: _KIWOOM_BODY_CODES[1701],
    1702: _KIWOOM_BODY_CODES[1702],
    8001: _CREDENTIALS,
    8002: _CREDENTIALS,
    8010: BodyErrorDecision(PermissionDenied, "broker_ip_mismatch"),
    8020: _CREDENTIALS,
    8030: _KIWOOM_BODY_CODES[8030],
    8031: BodyErrorDecision(AuthenticationError, "broker_environment_mismatch"),
    8040: _DEVICE,
    8050: _DEVICE,
    8104: _KIWOOM_BODY_CODES[8104],
}


_KIWOOM_ISSUED_FIELDS = frozenset({"token", "token_type", "expires_dt"})
_KIWOOM_TOKEN_FIELDS = _KIWOOM_ISSUED_FIELDS | {"return_code", "return_msg"}


def classify_token_body_error(
    broker: str, root: Mapping[str, object],
) -> BodyErrorDecision | None:
    """Recognize only unambiguous failure envelopes, never expose message text.

    These are conditional classifications, not claims that a token endpoint
    will return HTTP 200 or these fields. See auth-failures-2026-12-19.md.
    The wrapped 8030 rule follows a sanitized paper status, ``2[8030]``, seen
    on 2026-12-22. Its JSON type and field set are unknown, so requiring an
    integer and empty token fields is a conservative rule tested offline.
    """
    if broker == "kiwoom":
        code = root.get("return_code")
        if type(code) is not int or not root.keys() <= _KIWOOM_TOKEN_FIELDS:
            return None
        if code == 2 and kiwoom_rest_marker(root.get("return_msg")) == "8030":
            if all(root.get(key) in ("", None) for key in _KIWOOM_ISSUED_FIELDS):
                return _KIWOOM_BODY_CODES[8030]
        if root.keys().isdisjoint(_KIWOOM_ISSUED_FIELDS):
            return _KIWOOM_TOKEN_CODES.get(code)
    if broker == "kis" and root.keys() <= {"rt_cd", "msg_cd", "msg1"}:
        if root.get("rt_cd") == "1" and root.get("msg_cd") == "MCA00124":
            return _KIS_BODY_CODES["MCA00124"]
    return None
