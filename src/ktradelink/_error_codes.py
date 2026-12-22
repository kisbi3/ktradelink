"""Pinned, broker-specific HTTP-200 quote and token body error classification.

Every mapping below comes from that broker's own pinned publisher evidence in
``docs/brokers/rate-limit-error-evidence-2026-11-05.md`` and
``docs/brokers/paper-environment-evidence-2026-11-05.md``. Codes are **never**
transferred across brokers (G-E1), and upstream messages or unmapped native
codes are **never** surfaced in public exceptions, except the short numeric
codes of a refused Kiwoom account or order request (``kiwoom_refusal_codes``).
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from ktradelink._wire_json import parse_wire_json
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
# Business refusals seen inside a generic code (Kiwoom-Plugin at 7dcf8218):
# normalize.py L126, kw_surface.py and skillgen.py L245.
_KIWOOM_BUSINESS_CODES = {
    "4058": BodyErrorDecision(BrokerRejected, "broker_paper_market_closed"),
    "7006": _KIWOOM_BODY_CODES[8104],
    "9000": _KIWOOM_BODY_CODES[8104],
}
KIWOOM_REFUSALS = frozenset(
    row.reason for row in (*_KIWOOM_BODY_CODES.values(), *_KIWOOM_BUSINESS_CODES.values())
)


def kis_quote_failure(code: object) -> BodyErrorDecision | None:
    """Look up only documented KIS failures, including on a contradictory success."""
    return _KIS_BODY_CODES.get(code) if type(code) is str else None


# W3/W4, ADR 0017: the first REST marker only. WebSocket CODE= is out of scope.
_KIWOOM_REST_MARKER = re.compile(r"\[([0-9]{3,5}):")


def kiwoom_rest_marker(message: object) -> str | None:
    """Digits of the first ``[NNNN:`` marker in ``return_msg``, never its text."""
    marker = _KIWOOM_REST_MARKER.search(message) if type(message) is str else None
    return None if marker is None else marker[1]


# The only details that may leave an async worker: short codes, or a field name.
_SHOWN_DETAIL = re.compile(
    r"return_code: -?[0-9]{1,5}(?: \[[0-9]{3,5}\])?(?: RC[0-9]{4})?"
    r"|(?:ord_no|root): (?:MissingField|InvalidNumber|InvalidEnvelope)"
    r"|token: (?:json|error|rsp_cd|code|access_token|token_type|expires_in)"
    r"|rsp_cd: (?:[A-Z]{3}[0-9]{5}|[0-9]{4,5})"
)


def shown_detail(detail: object) -> str | None:
    return detail if type(detail) is str and _SHOWN_DETAIL.fullmatch(detail) else None


# The publisher places the cause of an error in these root fields only.
_MERITZ_ERROR_KEYS = frozenset(("rsp_cd", "rsp_msg", "rsp_sub_msg"))


def meritz_error_code(root: object) -> str | None:
    """``rsp_cd`` of a strict Meritz error envelope. The messages are never read out."""
    if (type(root) is not dict or not root.keys() <= _MERITZ_ERROR_KEYS
            or any(type(root.get(key, "")) is not str for key in ("rsp_msg", "rsp_sub_msg"))):
        return None
    code = root.get("rsp_cd")
    if (type(code) is not str or not 1 <= len(code) <= 8 or not code.isascii()
            or not code.isalnum() or code == "0000"):
        return None
    return code


def meritz_refusal_code(root: object) -> str | None:
    """``rsp_cd: IGW50024`` for display only, and only for a code of a published form."""
    return shown_detail(f"rsp_cd: {meritz_error_code(root)}")


_KIWOOM_BUSINESS_MARKER = re.compile(r"\(RC([0-9]{4}):")
_KIWOOM_PLAIN_MARKER = re.compile(r"\[([0-9]{3,5})[:\]]")


def _kiwoom_business_code(message: object) -> str | None:
    marker = _KIWOOM_BUSINESS_MARKER.search(message) if type(message) is str else None
    return None if marker is None else marker[1]


def kiwoom_refusal_codes(text: str) -> str | None:
    """``return_code: 20 [2000] RC4058``: short codes only, never message text (ADR 0035)."""
    try:
        root = parse_wire_json(text)
    except (ValueError, TypeError, RecursionError):
        return None
    if type(root) is not dict:
        return None
    code = root.get("return_code")
    if type(code) is not int or not -99_999 <= code <= 99_999:
        return None
    message, detail = root.get("return_msg"), f"return_code: {code}"
    inner = _KIWOOM_PLAIN_MARKER.search(message) if type(message) is str else None
    business = _kiwoom_business_code(message)
    if inner is not None:
        detail += f" [{inner[1]}]"
    return detail if business is None else f"{detail} RC{business}"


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
            message = root.get("return_msg")
            if code == 3 and kiwoom_rest_marker(message) in ("8005", "8031", "8103"):
                return _KIWOOM_BODY_CODES[8005]
            business = _KIWOOM_BUSINESS_CODES.get(_kiwoom_business_code(message) or "")
            return _KIWOOM_BODY_CODES.get(code, business or _DEFAULT_REJECTION)
        return _DEFAULT_REJECTION
    if broker == "meritz":
        code = meritz_error_code(root)
        if code in ("EGW00121", "EGW00123"):
            reason = "broker_token_expired" if code == "EGW00123" else "broker_token_rejected"
            return BodyErrorDecision(AuthenticationError, reason, drop_token=True)
        if code in ("EGW00200", "EGW00201"):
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
    The wrapped rule follows a sanitized paper status, ``2[8030]``, seen on
    2026-12-22, and the publisher's note that a generic code such as 3 wraps
    the specific one. Requiring an integer and empty token fields is a
    conservative rule tested offline.
    """
    if broker == "kiwoom":
        code = root.get("return_code")
        if type(code) is not int or not root.keys() <= _KIWOOM_TOKEN_FIELDS:
            return None
        marker = kiwoom_rest_marker(root.get("return_msg"))
        if code in (2, 3) and marker is not None:
            if all(root.get(key) in ("", None) for key in _KIWOOM_ISSUED_FIELDS):
                if not marker.startswith("0"):
                    return _KIWOOM_TOKEN_CODES.get(int(marker))
        if root.keys().isdisjoint(_KIWOOM_ISSUED_FIELDS):
            return _KIWOOM_TOKEN_CODES.get(code)
    if broker == "kis" and root.keys() <= {"rt_cd", "msg_cd", "msg1"}:
        if root.get("rt_cd") == "1" and root.get("msg_cd") == "MCA00124":
            return _KIS_BODY_CODES["MCA00124"]
    return None
