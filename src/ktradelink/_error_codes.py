"""Pinned, broker-specific quote and token body error classification.

Every mapping below comes from that broker's own pinned publisher evidence in
``docs/brokers/rate-limit-error-evidence-2026-11-05.md`` and
``docs/brokers/paper-environment-evidence-2026-11-05.md``. Codes are **never**
transferred across brokers (G-E1). Upstream messages are **never** surfaced in
public exceptions. Only codes in the short published forms that
``shown_detail`` accepts can appear in ``detail`` (ADR 0044).
"""

import re
from collections.abc import Callable, Mapping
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
# normalize.py L126, kw_surface.py and skillgen.py L245. 5006 and 4091 are not published:
# the paper server's own sentences explained them on 2026-12-23 (ADR 0035).
_KIWOOM_BUSINESS_CODES = {
    "4058": BodyErrorDecision(BrokerRejected, "broker_paper_market_closed"),
    "5006": BodyErrorDecision(BrokerRejected, "broker_paper_account_not_for_orders"),
    "4091": BodyErrorDecision(BrokerRejected, "broker_paper_account_ended"),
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
    r"|warn_cls_code: (?:[1-9a-h]|UnclearWarning)"
    r"|status: [1-5][0-9]{2}|close_code: [1-4][0-9]{3}"
    r"|message: (?:InvalidValue|InvalidFrame|InvalidText|TooLarge)|handshake: InvalidEnvelope"
    r"|(?:ord_no|oder_no|data|root): (?:MissingField|InvalidNumber|InvalidEnvelope)"
    r"|token: (?:json|error|status|rsp_cd|code|access_token|token|token_type|expires_in"
    r"|access_token_token_expired|expires_dt)"
    r"|(?:rsp_cd|msg_cd|error_code): (?:[A-Z]{3}[0-9]{5}|[0-9]{4,5})"
    r"|error: (?:invalid_request|invalid_client|unsupported_grant_type|access_denied"
    r"|invalid-request|invalid-token|expired-token|token-revoked|forbidden|rate-limit-exceeded"
    r"|stock-not-found|unsupported-symbol|unsupported-market|market-not-supported-for-stock"
    r"|prerequisite-required|login-user-not-found|maintenance|internal-error)"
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


# DB: root ``rsp_cd``. Its published table lists the same codes under several HTTP
# statuses, so the code decides (dbsec-open-api@564b5100 docs/errors_and_rate_limits.md).
_DB_BODY_CODES: dict[str, BodyErrorDecision] = {
    **dict.fromkeys(("IGW00102", "IGW00103", "IGW00104", "IGW00105"),
                    BodyErrorDecision(AuthenticationError, "broker_credentials_rejected")),
    **dict.fromkeys(("IGW00121", "IGW00122"), BodyErrorDecision(
        AuthenticationError, "broker_token_rejected", drop_token=True)),
    "IGW00123": BodyErrorDecision(AuthenticationError, "broker_token_expired", drop_token=True),
    "IGW00201": BodyErrorDecision(RateLimitExceeded, "broker_rate_limit_exceeded"),
    "IGW00303": BodyErrorDecision(PermissionDenied, "broker_ip_mismatch"),
    "IGW40342": BodyErrorDecision(PermissionDenied, "broker_permission_denied"),
}
_REFUSED = BodyErrorDecision(BrokerRejected, "broker_request_rejected")
_DB_REQUEST_CODE = re.compile("IGW40[0-9]{3}")  # The request, not the server, was at fault.
# Toss: the OAuth ``error`` text, or ``error.code`` of its API envelope (OpenAPI 1.2.32).
_TOSS_CODES: dict[str, BodyErrorDecision] = {
    "invalid_client": BodyErrorDecision(AuthenticationError, "broker_credentials_rejected"),
    # The one published example says "IP address not allowed".
    "access_denied": BodyErrorDecision(PermissionDenied, "broker_ip_mismatch"),
    "invalid-token": _DB_BODY_CODES["IGW00121"],
    "token-revoked": _DB_BODY_CODES["IGW00121"],
    "expired-token": _DB_BODY_CODES["IGW00123"],
    "rate-limit-exceeded": _DB_BODY_CODES["IGW00201"],
    "stock-not-found": _REFUSED,
}


def _toss_code(root: Mapping[str, object]) -> object:
    error = root.get("error")
    return error.get("code") if type(error) is dict else error


_CODE_OF: dict[str, tuple[tuple[str, Callable[[Mapping[str, object]], object]], ...]] = {
    "kis": (("msg_cd", lambda root: root.get("msg_cd")),
            ("error_code", lambda root: root.get("error_code"))),
    "ls": (("rsp_cd", lambda root: root.get("rsp_cd")),),
    "db": (("rsp_cd", lambda root: root.get("rsp_cd")),),
    "toss": (("error", _toss_code),),
}


def refusal_detail(broker: str, root: object) -> str | None:
    """``rsp_cd: IGW00103`` for display: a short code of a known form, never a message."""
    if broker == "meritz":
        return meritz_refusal_code(root)
    if type(root) is not dict:
        return None
    for name, read in _CODE_OF.get(broker, ()):
        code = read(root)
        if type(code) is str and (detail := shown_detail(f"{name}: {code}")) is not None:
            return detail
    return None


def http_refusal(broker: str, root: object) -> BodyErrorDecision | None:
    """What a non-200 answer of KIS, DB or Toss means, when its own code settles it.

    LS publishes no codes for a throttle or a rejected token, so none is inferred.
    """
    if type(root) is not dict:
        return None
    if broker == "kis":
        return kis_quote_failure(root.get("msg_cd"))
    code = root.get("rsp_cd") if broker == "db" else _toss_code(root)
    if type(code) is not str:
        return None
    if broker == "db":
        return _DB_BODY_CODES.get(code) or (
            _REFUSED if _DB_REQUEST_CODE.fullmatch(code) else None)
    return _TOSS_CODES.get(code) if broker == "toss" else None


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
    if broker == "db":
        code = root.get("rsp_cd")
        return _DB_BODY_CODES.get(code, _DEFAULT_REJECTION) if type(code) is str \
            else _DEFAULT_REJECTION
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
    if broker == "db" and "access_token" not in root:
        code = root.get("rsp_cd")
        # A rejected token means nothing on the route that issues one.
        if type(code) is str and code in _DB_BODY_CODES and not _DB_BODY_CODES[code].drop_token:
            return _DB_BODY_CODES[code]
    return None
