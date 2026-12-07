"""Pinned, broker-specific HTTP-200 quote body error classification (ADR 0017).

Every mapping below comes from that broker's own pinned publisher evidence in
``docs/brokers/rate-limit-error-evidence-2026-11-05.md`` and
``docs/brokers/paper-environment-evidence-2026-11-05.md``. Codes are **never**
transferred across brokers (G-E1), and upstream messages or unmapped native
codes are **never** surfaced in public exceptions.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from ktradelink.errors import (
    AuthenticationError,
    BrokerRejected,
    KTradeLinkError,
    RateLimitExceeded,
    UnsupportedCapability,
)


@dataclass(frozen=True, slots=True)
class BodyErrorDecision:
    """Static public error mapping for a non-success HTTP-200 quote body."""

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


def classify_quote_body_error(
    broker: str, root: Mapping[str, object],
) -> BodyErrorDecision:
    """Classify a non-success HTTP-200 quote JSON root object for ``broker``.

    Unknown brokers, missing/wrong-typed code fields and unmapped codes all
    fail closed to ``BrokerRejected("quote_status_not_success")`` without
    dropping the cached token or leaking upstream text.
    """
    if broker == "kis":
        code = root.get("msg_cd")
        if type(code) is str:
            return _KIS_BODY_CODES.get(code, _DEFAULT_REJECTION)
        return _DEFAULT_REJECTION
    if broker == "kiwoom":
        code = root.get("return_code")
        if type(code) is int:  # excludes bool
            return _KIWOOM_BODY_CODES.get(code, _DEFAULT_REJECTION)
        return _DEFAULT_REJECTION
    # LS has no documented REST throttle or token-invalid body code (G-E16).
    return _DEFAULT_REJECTION
