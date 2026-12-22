"""Private KIS/Kiwoom/LS/DB/Toss/Meritz publisher-evidence token parsing, no network I/O.

No automatic token issuance or refresh, and no unsupported broker extrapolation.
Errors never reflect the upstream body. Parser success is NOT live validation.
"""

import hashlib
import os
import threading
from datetime import datetime, timedelta, timezone
from enum import Enum
from time import monotonic_ns

from ktradelink._credential_runtime import (
    BearerLease,
    CredentialError,
    CredentialFailure,
    CredentialIdentity,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
)
from ktradelink._error_codes import (
    BodyErrorDecision,
    classify_token_body_error,
    shown_detail,
)
from ktradelink._https_transport import (
    MAX_RESPONSE_BYTES,
    TransportError,
    WireRequest,
    WireResponse,
    _token_send_attestation,
    _toss_token_write_is_latest,
)
from ktradelink._request_plan import AuthRequirements
from ktradelink._wire_json import parse_wire_json

KST = timezone(timedelta(hours=9))
# Library sanity bound, NOT a publisher limit: the LS example shows 86400 s.
MAX_RELATIVE_LIFETIME_S = 7 * 24 * 60 * 60
# KIS portal documents 24 hours and possible reuse of an earlier token.
KIS_MAX_LIFETIME_S = 24 * 60 * 60
# DB API guide token detail: valid for 24 hours from issue (개인/법인).
DB_MAX_LIFETIME_S = 24 * 60 * 60
# DB token response keys: the API guide example (`access_token`, `scope`,
# `token_type`, `expires_in`). The guide's field table names differ
# (`token`, `expire_in`); the example, the SDK and the testbed agree on these.
_DB_TOKEN_KEYS = frozenset(("access_token", "scope", "token_type", "expires_in"))
# The API guide example returns "oob" (the requested scope); the testbed
# example returns "login". Both are publisher-shown; no other value is.
_DB_TOKEN_SCOPES = ("oob", "login")
# Toss OpenAPI 1.2.28 OAuth2TokenResponse: required `access_token`,
# `token_type` (enum "Bearer") and `expires_in` (integer, seconds left). The
# schema does not forbid other keys; rejecting them is library policy.
_TOSS_TOKEN_KEYS = frozenset(("access_token", "token_type", "expires_in"))


class TokenFailure(Enum):
    BROKER_REJECTED = "token_rejected_by_broker"
    INVALID_RESPONSE = "token_response_invalid_or_unverified"
    EVIDENCE_MISSING = "token_expiry_timezone_not_supplied"
    STALE_CREDENTIAL = "credentials_changed_during_token_exchange"
    UNATTESTED = "token_response_not_received_by_transport"
    SUPERSEDED = "newer_token_already_cached"
    UNACKNOWLEDGED = "caller_acknowledgement_not_supplied"
    REISSUED = "token_reissued_with_unverifiable_expiry"


class _DbIssueHistory:
    """Detect same-token responses with the original expiry across clients (ADR 0015)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Digest -> (original send, retention deadline). None marks an ambiguous send.
        self._seen: dict[bytes, tuple[int | None, int]] = {}
        self._pruned_through_ns = -1

    def reissued(self, access: str, sequence: int, send_start_ns: int) -> bool:
        digest = hashlib.sha256(access.encode("ascii")).digest()
        with self._lock:
            # Response processing order may differ from send order. A delayed
            # response cannot claim a fresh lifetime against incomplete history.
            for key in [k for k, (_, until) in self._seen.items() if until < send_start_ns]:
                _, until = self._seen.pop(key)
                self._pruned_through_ns = max(self._pruned_through_ns, until)
            seen = self._seen.get(digest)
            if seen is not None:
                return seen[0] != sequence
            ambiguous = send_start_ns <= self._pruned_through_ns
            # Local cache expiry is only a lower bound. Retain even a refused
            # response for a full lifetime after observation, using elapsed time.
            until = monotonic_ns() + DB_MAX_LIFETIME_S * 1_000_000_000
            self._seen[digest] = (None if ambiguous else sequence, until)
            return ambiguous


_DB_ISSUED = _DbIssueHistory()


def _after_fork_child() -> None:
    # Preserve duplicate evidence and the pruning cutoff. An inherited lock
    # can never be released by a worker that only exists in the parent.
    _DB_ISSUED._lock = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork_child)


def _header_safe_token(value: object) -> str:
    """Printable ASCII without spaces: a JSON ``\\ud800`` escape or other text
    that cannot go into a Bearer header (RFC 6750 b64token) fails closed."""
    if (type(value) is not str or not value.isascii() or not value.isprintable()
            or " " in value):
        raise ValueError("invalid token characters")
    return value


def _json_int_seconds(value: object, maximum: int) -> int:
    """A JSON integer (never bool, float or string) between 1 and ``maximum``."""
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError("invalid token lifetime")
    return value


def _ls_lifetime_seconds(field: str, value: object) -> int:
    """Example form: ``expires_in`` JSON int. Table form: ``expire_in`` String
    of at most 10 ASCII digits without sign, space or leading zero."""
    if field == "expires_in" and type(value) is int:
        seconds = value
    elif (field == "expire_in" and type(value) is str and 1 <= len(value) <= 10
            and value.isascii() and value.isdigit() and value[0] != "0"):
        seconds = int(value)
    else:
        raise ValueError("undocumented token lifetime representation")
    if not 1 <= seconds <= MAX_RELATIVE_LIFETIME_S:
        raise ValueError("invalid token lifetime")
    return seconds


def _meritz_token(payload: dict[str, object]) -> tuple[str, int]:
    """Token and lifetime, the two fields the publisher's own client reads.

    Its documents disagree on ``scope``, so harmless extra keys are ignored. A
    status that is not a success refuses the token next to it, as the common
    specification (``rsp_cd``) and the publisher's OAuth check (``code``) do.
    The damaged-code exception is for quotes only. No lifetime is guessed.
    """
    field = "rsp_cd"
    try:
        if payload.get(field) not in (None, "", "0000"):
            raise ValueError("gateway refusal")
        field = "code"
        status = payload.get(field)
        if status is not None and (
                type(status) not in (int, str) or str(status) not in ("0", "200", "0000")):
            raise ValueError("gateway refusal")
        field = "access_token"
        access = _header_safe_token(payload[field])
        if not 1 <= len(access) <= 8192:
            raise ValueError("invalid token length")
        field = "token_type"
        kind = payload.get(field, "Bearer")
        if type(kind) is not str or kind.lower() != "bearer":
            raise ValueError("unexpected token type")
        # The published schema uses a digit string, its example a JSON integer.
        field = "expires_in"
        seconds = payload[field]
        if (type(seconds) is str and 1 <= len(seconds) <= 10 and seconds.isascii()
                and seconds.isdigit() and not seconds.startswith("0")):
            seconds = int(seconds)
        return access, _json_int_seconds(seconds, MAX_RELATIVE_LIFETIME_S)
    except (ValueError, KeyError):
        code = shown_detail(f"rsp_cd: {payload[field]}") if field == "rsp_cd" else None
        detail = code or f"token: {field}"
    raise TokenError(TokenFailure.INVALID_RESPONSE, detail=detail)


class TokenError(RuntimeError):
    """Static error only, body and exception chain are intentionally discarded."""

    def __init__(self, kind: TokenFailure, decision: BodyErrorDecision | None = None,
                 detail: str | None = None):
        self.kind = kind
        self.decision = decision
        self.detail = detail  # A field name or a short broker code, never a value.
        super().__init__(kind.value)


def save_example_token_response(
    response: WireResponse, identity: CredentialIdentity,
    provider: InMemoryCredentialProvider, cache: InMemoryTokenCache, *, now_ms: int,
    kis_expiry_timezone: timezone | None = None,
    db_production_key_acknowledged: bool = False,
    db_no_prior_token_acknowledged: bool = False,
) -> BearerLease:
    """Accept an explicit verified HTTP-200 response body; no network or retry.

    Uses publisher example expiration fields, not an inferred TTL. KIS's
    sample has a naive timestamp: a caller must explicitly supply its fixed
    timezone interpretation. When KIS also supplies seconds, use those
    only to shorten the lease. Never use them to infer a fresh issue.
    Only a response that ``HttpsTransport`` itself received is cached
    (``UNATTESTED`` otherwise). LS returns a relative lifetime in seconds; the
    lease expires that long after the transport's own clock reading taken
    just before the request write, never after the caller's ``now_ms``, so
    the lifetime cannot be stretched. ``now_ms`` only rejects an expiry that
    has already passed. A token from an earlier send never replaces one from a
    later send (``SUPERSEDED``).

    DB (ADR 0015) returns a relative ``expires_in`` too, but re-issues the
    same token with its original expiry when one is still valid, and live and
    demo app keys share one origin. Neither is visible in the response, so a
    DB lease needs both caller acknowledgements: ``db_production_key_
    acknowledged`` (the app key is a production key, matching the ``live``
    label) and ``db_no_prior_token_acknowledged`` (no unexpired token existed
    for this app key when the request was sent: a first issue, more than 24 h
    after the last one, or after a revoke). Otherwise ``UNACKNOWLEDGED``. A
    token this process already received from an earlier send is refused as
    ``REISSUED`` whatever the caller acknowledges. Other processes are not
    visible. Passing either acknowledgement for another broker is refused.

    Toss (ADR 0015) keeps one valid token per client and invalidates the
    previous one on every issue. A Toss response is cached only if no later
    Toss token send to the same client id has started writing in this
    process, from any provider or profile (``SUPERSEDED`` otherwise).
    A failed parse does not mutate the cache. Exchange-time credential rotation
    is rejected before writing the token. Future production support needs
    separately verified quote/source/status/expiry semantics.
    """
    if (type(response) is not WireResponse or type(identity) is not CredentialIdentity
            or type(provider) is not InMemoryCredentialProvider
            or type(cache) is not InMemoryTokenCache or type(now_ms) is not int
            or now_ms < 0):
        raise TokenError(TokenFailure.INVALID_RESPONSE)
    req = response.request
    if (type(req) is not WireRequest or type(req.source) is not AuthRequirements
            or req.purpose != "token" or type(response.status) is not int
            or req.source.broker != identity.broker
            or req.source.environment != identity.environment or response.status != 200):
        raise TokenError(TokenFailure.INVALID_RESPONSE)
    snap = req.credential_snapshot
    if snap is None or snap.identity != identity or snap.owner is not provider:
        raise TokenError(TokenFailure.STALE_CREDENTIAL)
    try:
        provider.require_current(snap)
    except CredentialError:
        stale = True
    else:
        stale = False
    if stale:
        raise TokenError(TokenFailure.STALE_CREDENTIAL)

    if type(response.body) is not bytes or len(response.body) > MAX_RESPONSE_BYTES:
        raise TokenError(TokenFailure.INVALID_RESPONSE)

    expires = None
    lifetime_s = None
    kis_cap_s = None
    date_format = None
    expiry_text = None
    problem = "json"
    try:
        payload = parse_wire_json(response.json_text)
        if type(payload) is not dict:
            raise ValueError("not a dict")
        if any(key in payload for key in ("error", "error_code", "error_description")):
            problem = "error"
            raise ValueError("explicit error response")
        decision = classify_token_body_error(identity.broker, payload)
        if decision is not None and _token_send_attestation(response) is not None:
            raise TokenError(TokenFailure.BROKER_REJECTED, decision)
        if identity.broker == "kis" and any(k in payload for k in ("rt_cd", "msg_cd", "msg1")):
            raise ValueError("gateway status envelope on token response")
        kind = "Bearer" if identity.broker == "meritz" else payload["token_type"]
        if type(kind) is not str or kind.lower() != "bearer":
            raise ValueError("unexpected token type")
        if identity.broker == "ls":
            # LS API guide token detail documents the lifetime two ways: the
            # field table says `expire_in`, type String, length 10; the response
            # example says `expires_in` as a JSON number. Each (name, type) pair
            # is accepted only as documented; mixed or both/neither fail closed.
            if any(key in payload for key in ("rsp_cd", "rsp_msg")):
                raise ValueError("gateway status envelope on token response")
            if payload["scope"] != "oob":
                raise ValueError("unexpected token scope")
            access = payload["access_token"]
            present = [key for key in ("expires_in", "expire_in") if key in payload]
            if len(present) != 1:
                raise ValueError("ambiguous token lifetime field")
            lifetime_s = _ls_lifetime_seconds(present[0], payload[present[0]])
        elif identity.broker == "meritz":
            access, lifetime_s = _meritz_token(payload)
        elif identity.broker == "db":
            # Exactly the API guide example's keys: an `rsp_cd`/`error`
            # envelope, the field table's `token`/`expire_in` names or any
            # other extra key fails closed. token_type is exactly "Bearer".
            if set(payload) != _DB_TOKEN_KEYS or kind != "Bearer":
                raise ValueError("undocumented DB token response shape")
            if type(payload["scope"]) is not str or payload["scope"] not in _DB_TOKEN_SCOPES:
                raise ValueError("unexpected token scope")
            access = payload["access_token"]
            lifetime_s = _json_int_seconds(payload["expires_in"], DB_MAX_LIFETIME_S)
        elif identity.broker == "toss":
            if set(payload) != _TOSS_TOKEN_KEYS or kind != "Bearer":
                raise ValueError("undocumented Toss token response shape")
            access = payload["access_token"]
            lifetime_s = _json_int_seconds(payload["expires_in"], MAX_RELATIVE_LIFETIME_S)
        elif identity.broker == "kis":
            access = payload["access_token"]
            expiry_text = payload["access_token_token_expired"]
            if type(expiry_text) is not str:
                raise ValueError("invalid token expiry")
            if "expires_in" in payload:
                kis_cap_s = _json_int_seconds(payload["expires_in"], KIS_MAX_LIFETIME_S)
            date_format = "%Y-%m-%d %H:%M:%S"
            expires = datetime.strptime(expiry_text, date_format)
        elif identity.broker == "kiwoom":
            if type(payload.get("return_code")) is not int or payload["return_code"] != 0:
                raise ValueError("invalid token status")
            access = payload["token"]
            expiry_text = payload["expires_dt"]
            if type(expiry_text) is not str:
                raise ValueError("invalid token expiry")
            date_format = "%Y%m%d%H%M%S"
            expires = datetime.strptime(expiry_text, date_format)
        else:
            raise ValueError("unsupported broker")
        access = _header_safe_token(access)
        if not 1 <= len(access) <= 8192:
            raise ValueError("invalid token length")
        if expires is not None and (
                date_format is None or expires.strftime(date_format) != expiry_text):
            raise ValueError("ambiguous date format")
        valid = True
    except (ValueError, TypeError, KeyError, OverflowError, AttributeError,
            RecursionError, TransportError):
        valid = False
    if not valid:
        raise TokenError(TokenFailure.INVALID_RESPONSE,
                         detail=f"token: {problem}" if identity.broker == "meritz" else None)
    if identity.broker == "kis":
        if kis_expiry_timezone is None:
            raise TokenError(TokenFailure.EVIDENCE_MISSING)
        if type(kis_expiry_timezone) is not timezone:
            raise TokenError(TokenFailure.INVALID_RESPONSE)
        expiry_timezone = kis_expiry_timezone
    else:
        if kis_expiry_timezone is not None:
            raise TokenError(TokenFailure.INVALID_RESPONSE)
        expiry_timezone = KST  # Explicitly assigned in the pinned Kiwoom auth source.
    db_acks = (db_production_key_acknowledged, db_no_prior_token_acknowledged)
    if any(type(ack) is not bool for ack in db_acks) or (
            identity.broker != "db" and any(db_acks)):
        raise TokenError(TokenFailure.INVALID_RESPONSE)
    attestation = _token_send_attestation(response)
    if attestation is None:
        raise TokenError(TokenFailure.UNATTESTED)
    if lifetime_s is not None:
        # Counted from just before the write: the server cannot have issued
        # the token earlier, so this never overstates the remaining lifetime
        # of a FRESHLY issued token (for DB see the re-issue check below).
        expires_at_ms = attestation.send_start_ms + lifetime_s * 1000
    else:
        if expires is None:
            raise TokenError(TokenFailure.INVALID_RESPONSE)
        try:
            expires_at_ms = int(expires.replace(tzinfo=expiry_timezone).timestamp() * 1000)
        except (ValueError, OverflowError, OSError):
            expires_at_ms = -1
        if kis_cap_s is not None:
            # A reissued KIS token can be older than this request. Neither
            # its relative field nor response latency can extend the date.
            expires_at_ms = min(expires_at_ms, attestation.send_start_ms + kis_cap_s * 1000)
    if identity.broker == "db":
        # Recorded before any refusal below: the gateway issued this token
        # whether or not this call caches it.
        if _DB_ISSUED.reissued(access, attestation.sequence, attestation.send_start_ns):
            raise TokenError(TokenFailure.REISSUED)
        if not all(db_acks):
            raise TokenError(TokenFailure.UNACKNOWLEDGED)
    if expires_at_ms <= now_ms:
        raise TokenError(TokenFailure.INVALID_RESPONSE)
    if identity.broker == "toss" and not _toss_token_write_is_latest(
            snap.pair, attestation.sequence):
        # A later Toss token send to the same client, from any provider or
        # profile in this process, has already invalidated this token.
        raise TokenError(TokenFailure.SUPERSEDED)
    # Check again for rotated credentials before mutation; no automatic refresh.
    try:
        provider.require_current(snap)
    except CredentialError:
        stale = True
    else:
        stale = False
    if stale:
        raise TokenError(TokenFailure.STALE_CREDENTIAL)
    # Never credit response latency or wall-clock rollback to the token lifetime.
    deadline_ns = attestation.send_start_ns + (expires_at_ms - attestation.send_start_ms) * 1_000_000
    try:
        lease = cache.put(provider, snap, access_token=access, expires_at_ms=expires_at_ms,
                          now_ms=now_ms, issue_sequence=attestation.sequence,
                          send_deadline_ns=deadline_ns)
        refused = None
    except CredentialError as error:
        refused = error.kind
    if refused is CredentialFailure.SUPERSEDED:
        raise TokenError(TokenFailure.SUPERSEDED)
    if refused is CredentialFailure.STALE:
        raise TokenError(TokenFailure.STALE_CREDENTIAL)
    if refused is not None:
        raise TokenError(TokenFailure.INVALID_RESPONSE)
    return lease
