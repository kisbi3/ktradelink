"""Private, explicit opt-in HTTPS wire transport; no automatic broker access.

This module can assemble KIS/Kiwoom/LS/DB/Toss/Meritz *candidate* token/quote
requests from publisher evidence, but actual broker contract/provenance is
NOT verified.
Meritz requires an operator-supplied device field and supports read requests only.
Network I/O is disabled by default and never exercised in CI. No redirects,
proxies, retries, account calls or orders. Not a public fetch_ticker adapter.
"""

import hashlib
import http.client
import itertools
import json
import os
import socket
import ssl
import threading
import time
import weakref
from contextlib import ExitStack
from dataclasses import dataclass, field
from time import monotonic_ns as _elapsed_ns
from typing import Never
from urllib.parse import urlencode, urlsplit

from ktradelink import _wanted
from ktradelink._account import AccountPlan, plan_account
from ktradelink._bars import BarPlan, plan_bars
from ktradelink._credential_runtime import (
    BearerLease,
    CredentialError,
    CredentialIdentity,
    CredentialPair,
    CredentialSnapshot,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
)
from ktradelink._daily_history import API_ID as REGULAR_DAILY_API_ID
from ktradelink._daily_history import (
    DailyContinuation,
    RegularDailyPlan,
    continuation_hint,
    plan_regular_daily,
)
from ktradelink._diagnostics import GatewayStatus, PaperStatus, gateway_status, paper_code
from ktradelink._error_codes import (
    http_refusal,
    meritz_error_code,
    meritz_refusal_code,
    refusal_detail,
)
from ktradelink._extended_daily import ExtendedDailyPlan, plan_extended_daily
from ktradelink._http_body import BodyTooLarge, read_bounded_body
from ktradelink._markets import MarketPlan, plan_markets
from ktradelink._order import OrderPlan, plan_order
from ktradelink._order_book_plan import OrderBookRequestPlan, plan_order_book_request
from ktradelink._pacing import SharedRequestBudget, WritePacer
from ktradelink._request_plan import (
    AuthRequirements,
    QuoteRequestPlan,
    authentication_requirements,
    plan_ticker_request,
)
from ktradelink._transport_status import (
    ResponseReceipt,
    TransportError,
    TransportFailure,
    http_failure,
)
from ktradelink._us_equity import UsPlan, plan_us
from ktradelink._wire_json import parse_wire_json
from ktradelink.errors import DeliveryState, RateLimitExceeded

_QUOTE_PLANS = (QuoteRequestPlan, OrderBookRequestPlan, RegularDailyPlan, MarketPlan, AccountPlan,
                BarPlan, OrderPlan, ExtendedDailyPlan, UsPlan)
_QuotePlan = (
    QuoteRequestPlan | OrderBookRequestPlan | RegularDailyPlan | MarketPlan | AccountPlan
    | BarPlan | OrderPlan | ExtendedDailyPlan | UsPlan
)
MAX_RESPONSE_BYTES = 1_048_576  # Our own cap; NOT a publisher limit.


def _reject(kind: TransportFailure, delivery: DeliveryState = DeliveryState.NOT_SENT) -> Never:
    raise TransportError(kind, delivery)


_MERITZ_PLANS = (QuoteRequestPlan, OrderBookRequestPlan, ExtendedDailyPlan, AccountPlan, UsPlan,
                 OrderPlan, BarPlan)
_SUPPORTED_CANDIDATES = frozenset(("kis", "kiwoom", "ls", "db", "toss", "meritz"))


def _check_device(broker: str, pair: CredentialPair) -> None:
    if (broker == "meritz") != (pair.meritz_mac_address is not None):
        _reject(TransportFailure.EVIDENCE_MISSING)
    if broker != "meritz" and pair.meritz_client_name is not None:
        _reject(TransportFailure.EVIDENCE_MISSING)


def _client_headers(broker: str, pair: CredentialPair) -> tuple[tuple[str, str], ...]:
    """Without these Meritz answers HTTP 200 with a block page (seen live 2026-12-22).

    The publishers' clients of KIS and DB name themselves too, and LS and Toss
    are treated alike (ADR 0044). The name shows no user, host or project.
    Kiwoom answered without them, so its verified requests stay unchanged.
    """
    if broker == "kiwoom":
        return ()
    return (("accept", "*/*"), ("user-agent", pair.meritz_client_name or "python-http-client/3"))


def _token_wire(
    auth: AuthRequirements, pair: CredentialPair,
) -> tuple[bytes, tuple[tuple[str, str], ...]]:
    """The one canonical token body/header shape per evidenced broker.

    KIS/Kiwoom: JSON from their pinned publisher samples. LS: form body from
    its API guide token detail. DB: the same form fields, from its API guide
    token detail and the official SDK at 564b5100 (ADR 0015); the testbed's
    URL-query sample is never built. TLS verification is never disabled.
    Every other broker fails closed.
    """
    fields: tuple[tuple[str, str], ...]
    body: bytes | None
    _check_device(auth.broker, pair)
    key_name, secret_name = auth.credential_field_names
    if auth.broker in ("kis", "kiwoom") and auth.token_request_format == "json":
        body = json.dumps({
            "grant_type": "client_credentials",
            key_name: pair.client_key,
            secret_name: pair.client_secret,
        }, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        return body, (("content-type", "application/json;charset=UTF-8"),
                      *_client_headers(auth.broker, pair))
    if auth.token_request_format == "form" and (
        (auth.broker in ("ls", "db") and auth.scope == "oob")
        or (auth.broker == "meritz" and auth.scope == "login"
            and (key_name, secret_name) == ("client_id", "client_secret"))
    ):
        fields = (
            ("grant_type", "client_credentials"),
            (key_name, pair.client_key),
            (secret_name, pair.client_secret),
            ("scope", auth.scope),
        )
    elif (auth.broker == "toss" and auth.token_request_format == "form" and auth.scope is None
            and (key_name, secret_name) == ("client_id", "client_secret")):
        # OpenAPI 1.2.28 OAuth2TokenRequest: exactly these three form fields.
        fields = (
            ("grant_type", "client_credentials"),
            (key_name, pair.client_key),
            (secret_name, pair.client_secret),
        )
    else:
        _reject(TransportFailure.EVIDENCE_MISSING)
    # A lone surrogate cannot be UTF-8 percent-encoded. The UnicodeEncodeError
    # would carry the whole secret in ``.object``, so it is replaced by a
    # static error raised outside the handler (no __context__ chain).
    try:
        body = urlencode(fields).encode("ascii")
    except UnicodeError:
        body = None
    if body is None:
        _reject(TransportFailure.INVALID_REQUEST)
    headers = (("content-type", "application/x-www-form-urlencoded"),)
    return body, headers + _client_headers(auth.broker, pair)


# Toss keeps ONE valid token per client: issuing a new one invalidates the
# previous one at once (OpenAPI 1.2.28, /oauth2/token). Per-profile caches
# cannot see that, so this process records, per client id digest, the
# sequence of the most recent Toss token send that began writing. Only a
# lease from that send can be used for a Toss quote (ADR 0015). Another
# process using the same client is NOT visible.
_TOSS_TOKEN_WRITES: dict[bytes, int] = {}
# Toss quote writes in progress per client id digest. A quote claims its slot
# in the same critical section as its final latest-token check, and a Toss
# token send may not start writing while any slot is held, so no quote write
# can begin after a newer token write began (ChatGPT review of PR #30, M1).
_TOSS_QUOTE_WRITES: dict[bytes, set[object]] = {}


def _toss_client(pair: CredentialPair) -> bytes:
    """Digest of the Toss client id; the id itself is never kept here."""
    # surrogatepass: never raises, so the id cannot leak through an exception.
    return hashlib.sha256(pair.client_key.encode("utf-8", "surrogatepass")).digest()


def _toss_token_write_is_latest(pair: CredentialPair, sequence: object) -> bool:
    """True only for the latest Toss token send to this client in the process."""
    if type(sequence) is not int:
        return False
    with _TOKEN_STATE_LOCK:
        return _TOSS_TOKEN_WRITES.get(_toss_client(pair)) == sequence


def _claim_toss_quote_write(client: bytes, sequence: object, owner: object) -> bool:
    """Atomically re-check that ``sequence`` is still the latest Toss token send
    and register a quote write for ``client``. Release with
    ``_release_toss_quote_write``. No I/O happens under the lock."""
    if type(sequence) is not int:
        return False
    with _TOKEN_STATE_LOCK:
        if _TOSS_TOKEN_WRITES.get(client) != sequence:
            return False
        _TOSS_QUOTE_WRITES.setdefault(client, set()).add(owner)
        return True


def _release_toss_quote_write(client: bytes, owner: object) -> None:
    with _TOKEN_STATE_LOCK:
        owners = _TOSS_QUOTE_WRITES.get(client)
        if owners is not None:
            owners.discard(owner)
            if not owners:
                del _TOSS_QUOTE_WRITES[client]


@dataclass(frozen=True, slots=True, repr=False, weakref_slot=True)
class WireRequest:
    """Transient private request: body/headers can contain secrets; NEVER log."""

    source: AuthRequirements | _QuotePlan = field(
        repr=False, compare=False
    )
    method: str
    origin: str
    path: str
    query: tuple[tuple[str, str], ...]
    headers: tuple[tuple[str, str], ...] = field(repr=False)
    body: bytes | None = field(repr=False)
    purpose: str
    credential_snapshot: CredentialSnapshot | None = field(default=None, repr=False, compare=False)

    bearer_lease: BearerLease | None = field(default=None, repr=False, compare=False)
    token_cache: InMemoryTokenCache | None = field(default=None, repr=False, compare=False)

    def __repr__(self) -> str:
        return "WireRequest(<redacted>)"

    def __post_init__(self) -> None:
        if type(self.source) in _QUOTE_PLANS:
            canonical: _QuotePlan | None = None
            try:
                if type(self.source) is MarketPlan:
                    canonical = plan_markets(
                        self.source.broker, self.source.environment, self.source.market
                    )
                elif type(self.source) is AccountPlan:
                    canonical = plan_account(
                        self.source.broker, self.source.environment, self.source.account_method,
                        self.source.symbol, venue=self.source.venue, day=self.source.day,
                        target=self.source.target,
                    )
                elif type(self.source) is BarPlan:
                    canonical = plan_bars(
                        self.source.broker, self.source.environment, self.source.unit,
                        self.source.symbol, self.source.size, until_date=self.source.until_date,
                        limit=self.source.limit, venue=self.source.venue,
                    )
                elif type(self.source) is UsPlan:
                    canonical = plan_us(
                        self.source.broker, self.source.environment, self.source.quote_method,
                        self.source.symbol, self.source.venue, limit=self.source.limit,
                        since_ms=self.source.since_ms, until_ms=self.source.until_ms,
                        size=self.source.size, until_date=self.source.until_date,
                    )
                elif type(self.source) is OrderPlan:
                    canonical = plan_order(
                        self.source.broker, self.source.environment, self.source.action,
                        self.source.symbol, quantity=self.source.quantity,
                        price=self.source.price, order_type=self.source.order_type,
                        order_id=self.source.order_id, venue=self.source.venue,
                        day=self.source.day,
                    )
                elif type(self.source) is RegularDailyPlan:
                    canonical = plan_regular_daily(
                        self.source.broker, self.source.symbol, venue=self.source.venue,
                        environment=self.source.environment, since_ms=self.source.since_ms,
                        until_ms=self.source.until_ms, limit=self.source.limit,
                    )
                elif type(self.source) is ExtendedDailyPlan:
                    canonical = plan_extended_daily(
                        self.source.broker, self.source.symbol, venue=self.source.venue,
                        environment=self.source.environment, since_ms=self.source.since_ms,
                        until_ms=self.source.until_ms, limit=self.source.limit,
                    )
                elif type(self.source) is OrderBookRequestPlan:
                    canonical = plan_order_book_request(
                        self.source.broker, self.source.symbol,
                        venue=self.source.venue, environment=self.source.environment,
                        limit=self.source.limit,
                    )
                elif type(self.source) is QuoteRequestPlan:
                    canonical = plan_ticker_request(
                        self.source.broker, self.source.symbol,
                        venue=self.source.venue, environment=self.source.environment,
                    )
            except (TypeError, ValueError):
                _reject(TransportFailure.INVALID_REQUEST)
            if canonical is None or self.source != canonical or self.purpose != "quote":
                _reject(TransportFailure.INVALID_REQUEST)
            if (self.method, self.origin, self.path, self.query) != (
                canonical.method, canonical.origin, canonical.path, canonical.query
            ):
                _reject(TransportFailure.INVALID_REQUEST)
        elif type(self.source) is AuthRequirements:
            try:
                auth = authentication_requirements(
                    self.source.broker, environment=self.source.environment
                )
            except (TypeError, ValueError):
                _reject(TransportFailure.INVALID_REQUEST)
            if self.source != auth or self.purpose != "token":
                _reject(TransportFailure.INVALID_REQUEST)
            if (self.method, self.origin, self.path, self.query) != (
                "POST", auth.token_origin, auth.token_path, ()
            ):
                _reject(TransportFailure.INVALID_REQUEST)
        else:
            _reject(TransportFailure.INVALID_REQUEST)

        if (type(self.credential_snapshot) is not CredentialSnapshot
                or type(self.credential_snapshot.identity) is not CredentialIdentity
                or type(self.credential_snapshot.pair) is not CredentialPair
                or type(self.credential_snapshot.owner) is not InMemoryCredentialProvider
                or self.credential_snapshot.identity.broker != self.source.broker
                or self.credential_snapshot.identity.environment != self.source.environment):
            _reject(TransportFailure.INVALID_REQUEST)
        if self.source.broker not in _SUPPORTED_CANDIDATES:
            _reject(TransportFailure.EVIDENCE_MISSING)
        parsed = urlsplit(self.origin)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.path or parsed.query or parsed.fragment
                or parsed.hostname not in self.origin):
            _reject(TransportFailure.INVALID_REQUEST)
        if type(self.method) is not str or self.method not in ("GET", "POST"):
            _reject(TransportFailure.INVALID_REQUEST)
        if (type(self.body) not in (bytes, type(None)) or type(self.headers) is not tuple
                or type(self.query) is not tuple):
            _reject(TransportFailure.INVALID_REQUEST)
        if type(self.path) is not str or not self.path.startswith("/") or self.path.startswith("//"):
            _reject(TransportFailure.INVALID_REQUEST)
        if ("?" in self.path or "#" in self.path or "\r" in self.path
                or "\n" in self.path or "\\" in self.path):
            _reject(TransportFailure.INVALID_REQUEST)
        sensitive = {"appkey", "appsecret", "appsecretkey", "secretkey", "client_secret",
                     "client_id", "authorization", "token", "access_token", "password"}
        for item in self.query:
            if type(item) is not tuple or len(item) != 2:
                _reject(TransportFailure.INVALID_REQUEST)
            key, value = item
            if (type(key) is not str or type(value) is not str or key.lower() in sensitive
                    or any(c in key + value for c in "\r\n\x00")):
                _reject(TransportFailure.INVALID_REQUEST)
        if len(self.headers) > 32:
            _reject(TransportFailure.INVALID_REQUEST)
        seen: set[str] = set()
        for item in self.headers:
            if type(item) is not tuple or len(item) != 2:
                _reject(TransportFailure.INVALID_REQUEST)
            name, value = item
            if (type(name) is not str or type(value) is not str
                    or not name or not name.isascii() or not all(
                        c.isalnum() or c in "-_" for c in name
                    ) or any(c in value for c in "\r\n\x00")):
                _reject(TransportFailure.INVALID_REQUEST)
            if name.lower() in seen:
                _reject(TransportFailure.INVALID_REQUEST)
            seen.add(name.lower())
        if len(self.body or b"") > MAX_RESPONSE_BYTES:
            _reject(TransportFailure.INVALID_REQUEST)
        if self.method == "GET" and self.body is not None:
            _reject(TransportFailure.INVALID_REQUEST)

        # Validate the entire wire shape, not only its destination. No arbitrary
        # Host/framing headers, alternate symbols, or unrelated secret payloads.
        pair = self.credential_snapshot.pair
        _check_device(self.source.broker, pair)
        expected_body: bytes | None
        if isinstance(self.source, AuthRequirements):
            if self.bearer_lease is not None or self.token_cache is not None:
                _reject(TransportFailure.INVALID_REQUEST)
            expected_body, expected_headers = _token_wire(self.source, pair)
        else:
            if (type(self.bearer_lease) is not BearerLease
                    or type(self.token_cache) is not InMemoryTokenCache
                    or self.bearer_lease.snapshot is not self.credential_snapshot):
                _reject(TransportFailure.INVALID_REQUEST)
            expected_headers = self.source.public_headers + (
                ("authorization", f"Bearer {self.bearer_lease.access_token}"),
            )
            if self.source.broker == "kis":
                expected_headers += (("appkey", pair.client_key), ("appsecret", pair.client_secret))
            if self.source.broker == "meritz":
                if type(self.source) not in _MERITZ_PLANS or pair.meritz_mac_address is None:
                    _reject(TransportFailure.EVIDENCE_MISSING)
                expected_headers += (("mac_address", pair.meritz_mac_address),)
            expected_headers += _client_headers(self.source.broker, pair)
            expected_body = (self.source.json_body.encode("utf-8")
                             if self.source.json_body is not None else None)
        if self.body != expected_body or self.headers != expected_headers:
            _reject(TransportFailure.INVALID_REQUEST)


@dataclass(frozen=True, slots=True, repr=False, eq=False, weakref_slot=True)
class WireResponse:
    """Untrusted HTTP bytes, not authenticated quote/exchange provenance.

    Identity-compared on purpose: a response received by ``HttpsTransport``
    is attested by object identity (see ``_token_send_attestation``), so an
    equal-looking object built elsewhere never inherits that attestation.
    """

    request: WireRequest = field(repr=False, compare=False)
    status: int
    body: bytes = field(repr=False)
    regular_daily_api_matched: bool = field(default=False, repr=False)
    daily_continuation: DailyContinuation = field(default=DailyContinuation.NONE, repr=False)
    quote_api_matched: bool = field(default=False, repr=False)

    def __repr__(self) -> str:
        return "WireResponse(<redacted>)"

    @property
    def json_text(self) -> str:
        try:
            text = self.body.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            text = None
        if text is None:
            _reject(TransportFailure.READ, DeliveryState.RESPONSE_RECEIVED)
        return text


def _candidate_broker(identity: CredentialIdentity) -> None:
    if identity.broker not in _SUPPORTED_CANDIDATES:
        _reject(TransportFailure.EVIDENCE_MISSING)


def build_token_request(
    identity: CredentialIdentity, provider: InMemoryCredentialProvider,
) -> WireRequest:
    """Candidate token POST from publisher evidence, no sending."""
    if type(identity) is not CredentialIdentity or type(provider) is not InMemoryCredentialProvider:
        _reject(TransportFailure.INVALID_REQUEST)
    _candidate_broker(identity)
    creds = provider.load(identity)
    provider.require_current(creds)
    auth = authentication_requirements(identity.broker, environment=identity.environment)
    # Never clone DB's unsafe URL credential testbed example or infer other
    # brokers' token body semantics: _token_wire fails closed for them.
    body, headers = _token_wire(auth, creds.pair)
    return WireRequest(
        auth, "POST", auth.token_origin, auth.token_path, (), headers, body, "token",
        credential_snapshot=creds,
    )


def build_quote_request(
    plan: _QuotePlan, identity: CredentialIdentity,
    provider: InMemoryCredentialProvider, tokens: InMemoryTokenCache,
    *, now_ms: int,
) -> WireRequest:
    """Bind one enabled market-data plan to one current credential and lease.

    A Toss quote needs the lease from the latest Toss token send to that
    client in this process; anything else, including a lease put into the
    cache by hand, fails ``TOKEN_UNAVAILABLE`` (ADR 0015).
    """
    if (type(plan) not in _QUOTE_PLANS
            or type(identity) is not CredentialIdentity
            or type(provider) is not InMemoryCredentialProvider
            or type(tokens) is not InMemoryTokenCache):
        _reject(TransportFailure.INVALID_REQUEST)
    _candidate_broker(identity)
    if (identity.broker, identity.environment) != (plan.broker, plan.environment):
        _reject(TransportFailure.INVALID_REQUEST)
    credential = provider.load(identity)
    _check_device(plan.broker, credential.pair)
    lease = tokens.get(provider, identity, now_ms=now_ms)
    if lease.snapshot is not credential:
        _reject(TransportFailure.INVALID_REQUEST)
    if plan.broker == "toss" and not _toss_token_write_is_latest(
            credential.pair, lease.issue_sequence):
        _reject(TransportFailure.TOKEN_UNAVAILABLE)
    headers = list(plan.public_headers)
    headers.append(("authorization", f"Bearer {lease.access_token}"))
    if plan.broker == "meritz":
        device = credential.pair.meritz_mac_address
        if device is None or type(plan) not in _MERITZ_PLANS:
            _reject(TransportFailure.EVIDENCE_MISSING)
        headers.append(("mac_address", device))
    if plan.broker == "kis":
        headers.extend((
            ("appkey", credential.pair.client_key),
            ("appsecret", credential.pair.client_secret),
        ))
    headers.extend(_client_headers(plan.broker, credential.pair))
    return WireRequest(
        plan, plan.method, plan.origin, plan.path, plan.query,
        tuple(headers), plan.json_body.encode("utf-8") if plan.json_body is not None else None,
        "quote", credential_snapshot=credential, bearer_lease=lease, token_cache=tokens,
    )


@dataclass(frozen=True, slots=True)
class _TokenSendAttestation:
    """What the transport itself observed about one token send."""

    sequence: int  # process-wide order in which token sends started
    send_start_ms: int  # real clock read after TLS, immediately before the write
    send_start_ns: int  # monotonic sample paired with the wall clock above


_TOKEN_STATE_LOCK = threading.Lock()
_TOKEN_SEQUENCE = itertools.count(1)
# (id(provider), identity), or ("toss", client digest) for Toss.
_TOKENS_IN_FLIGHT: dict[tuple[object, object], int] = {}
_TOKEN_ATTESTATIONS: "weakref.WeakKeyDictionary[WireResponse, _TokenSendAttestation]" = (
    weakref.WeakKeyDictionary()
)


@dataclass(slots=True, repr=False)
class _SendScope:
    """Own the connection and optional token claim until both are released."""

    connection: http.client.HTTPSConnection | None = None
    flight: tuple[tuple[object, object], int] | None = None

    def claim(self, key: tuple[object, object]) -> int:
        with _TOKEN_STATE_LOCK:
            if key in _TOKENS_IN_FLIGHT:
                _reject(TransportFailure.TOKEN_IN_FLIGHT)
            sequence = next(_TOKEN_SEQUENCE)
            # Register before publication. Only release our own send.
            self.flight = (key, sequence)
            _TOKENS_IN_FLIGHT[key] = sequence
            return sequence

    def close(self) -> None:
        # Close directly. Re-raising a callback interrupt from ExitStack can
        # keep the request in a traceback cycle even after the caller returns.
        try:
            conn, self.connection = self.connection, None
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    # Preserve the send outcome on ordinary close failures.
                    pass
        finally:
            if self.flight is not None:
                key, sequence = self.flight
                with _TOKEN_STATE_LOCK:
                    if _TOKENS_IN_FLIGHT.get(key) == sequence:
                        del _TOKENS_IN_FLIGHT[key]
                self.flight = None


def _token_send_attestation(response: object) -> _TokenSendAttestation | None:
    """The transport's record for a token response it received, else None.

    A ``WireResponse`` built anywhere else, including a field-for-field copy,
    has no record.
    """
    if type(response) is not WireResponse:
        return None
    with _TOKEN_STATE_LOCK:
        return _TOKEN_ATTESTATIONS.get(response)


def _meritz_failure(response: http.client.HTTPResponse) -> tuple[TransportFailure, str | None]:
    """Classify a bounded error envelope, with its short code but never a message."""
    try:
        body = read_bounded_body(response, MAX_RESPONSE_BYTES)
        root = parse_wire_json(body.decode("utf-8"))
        code = meritz_error_code(root)
        if code is None:
            return TransportFailure.SERVER, None
        return {
            "EGW00121": TransportFailure.TOKEN_REJECTED,
            "EGW00123": TransportFailure.TOKEN_EXPIRED,
            "EGW00200": TransportFailure.BROKER_LIMIT,
            "EGW00201": TransportFailure.BROKER_LIMIT,
        }.get(code, TransportFailure.REFUSED), meritz_refusal_code(root)
    except Exception:
        return TransportFailure.SERVER, None


def _gateway_failure(response: http.client.HTTPResponse, request: WireRequest,
                     failure: TransportFailure) -> tuple[TransportFailure, str | None, bool]:
    """Refine an HTTP error by the broker's own code. Unknown codes keep the status class.

    The last value says that the code rejects the token, whatever class the error keeps.
    """
    broker = request.source.broker
    try:
        root = parse_wire_json(read_bounded_body(response, MAX_RESPONSE_BYTES).decode("utf-8"))
        detail, decision = refusal_detail(broker, root), http_refusal(broker, root)
    except Exception:
        return failure, None, False
    rejected = decision is not None and decision.drop_token and request.purpose != "token"
    # A throttle or a denied access stays one, whatever general code comes with it.
    if decision is not None and (
            failure is TransportFailure.RATE_LIMITED and decision.error_cls is not RateLimitExceeded
            or failure is TransportFailure.FORBIDDEN
            and decision.reason == TransportFailure.REFUSED.value):
        return failure, detail, rejected
    # An issuing route has no token to reject, and HTTP 401 on a quote always rejects it.
    if decision is None or (decision.drop_token if request.purpose == "token"
                            else failure.rejects_token and not decision.drop_token):
        return failure, detail, rejected
    return TransportFailure(decision.reason), detail, rejected


def _redactions(request: WireRequest) -> tuple[str, ...]:
    if request.credential_snapshot is None:
        return ()
    pair = request.credential_snapshot.pair
    secrets = [pair.client_key, pair.client_secret]
    if pair.meritz_mac_address is not None:
        secrets.append(pair.meritz_mac_address)
    if request.bearer_lease is not None:
        secrets.append(request.bearer_lease.access_token)
    return tuple(secrets)


def _paper_native_code(request: WireRequest, response: http.client.HTTPResponse,
                       http: int, body: bytes | None) -> str | None:
    """Use the normal 200 body once. Only the opt-in tool reads a failed response."""
    try:
        secrets = _redactions(request)
        if secrets:
            if http != 200:
                body = read_bounded_body(response, MAX_RESPONSE_BYTES)
            if body is not None:
                return paper_code(request.source.broker, body, secrets)
    except Exception:
        pass  # Optional inspection cannot reclassify a failure.
    return None


def _error_diagnostic(response: http.client.HTTPResponse, request: WireRequest) -> GatewayStatus | None:
    """Redacted status envelope of an HTTP error body; the body is discarded."""
    try:
        body = read_bounded_body(response, MAX_RESPONSE_BYTES)
        secrets = _redactions(request)
        return gateway_status(body, redact=secrets) if secrets else None
    except Exception:
        return None


def _wall_clock_ms() -> int:
    """The only send-time clock. Tests may monkeypatch this module function;
    there is deliberately no constructor or per-call clock parameter, so a
    network-enabled sender cannot be handed a frozen or rolled-back time."""
    return time.time_ns() // 1_000_000


def _binding_failure(request: WireRequest, now_ms: int) -> TransportFailure | None:
    snapshot = request.credential_snapshot
    if snapshot is None or type(snapshot.owner) is not InMemoryCredentialProvider:
        return TransportFailure.INVALID_REQUEST
    provider = snapshot.owner
    try:
        provider.require_current(snapshot)
    except CredentialError:
        return TransportFailure.STALE_CREDENTIAL
    if request.purpose == "quote":
        if request.token_cache is None or request.bearer_lease is None:
            return TransportFailure.INVALID_REQUEST
        try:
            current_lease = request.token_cache.get(provider, snapshot.identity, now_ms=now_ms)
        except CredentialError:
            return TransportFailure.TOKEN_UNAVAILABLE
        if current_lease is not request.bearer_lease:
            return TransportFailure.TOKEN_UNAVAILABLE
        if request.source.broker == "toss" and not _toss_token_write_is_latest(
                snapshot.pair, current_lease.issue_sequence):
            return TransportFailure.TOKEN_UNAVAILABLE
    return None


# Limit even orphaned DNS calls. No queue or automatic retry on exhaustion.
_MAX_TIMED_WORKERS = 32
_TIMED_SLOTS = threading.BoundedSemaphore(_MAX_TIMED_WORKERS)


def _after_fork_child() -> None:
    """Only the forking thread survived. Never wait on a copied lock or slot."""
    global _TOKEN_STATE_LOCK, _TIMED_SLOTS, _TOKEN_ATTESTATIONS
    _TOKEN_STATE_LOCK = threading.Lock()
    _TIMED_SLOTS = threading.BoundedSemaphore(_MAX_TIMED_WORKERS)
    _TOKEN_ATTESTATIONS = weakref.WeakKeyDictionary()
    _TOKENS_IN_FLIGHT.clear()
    _TOSS_QUOTE_WRITES.clear()
    _TOSS_TOKEN_WRITES.clear()
    # Continue _TOKEN_SEQUENCE above all inherited DB observations. Restarting
    # at 1 could misidentify a duplicate token as the original response.


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork_child)


class _Attempt:
    """One bounded send. Cancellation and write admission share one lock."""

    def __init__(self, end_ns: int):
        self.end_ns = end_ns
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._receipt: ResponseReceipt
        self._cancelled = False
        self._worker_owns_slot = False
        self._socket: socket.socket | None = None
        self._state = DeliveryState.NOT_SENT
        self._result: WireResponse | TransportError | None = None
        self._given_up = _wanted.signal()  # For the worker, which has its own context.

    def remaining(self) -> float:
        return max(0, self.end_ns - _elapsed_ns()) / 1_000_000_000

    def expired(self) -> bool:
        with self._lock:
            return self._cancelled or not self.remaining()

    def admit(self, sock: socket.socket | None) -> bool:
        with self._lock:
            if self._cancelled or not self.remaining() or _wanted.given_up():
                return False
            self._socket = sock
            self._state = DeliveryState.UNKNOWN
            return True

    @property
    def _unauthorized(self) -> bool:
        return self._receipt.rejected_request is not None

    def received(self, request: WireRequest, failure: TransportFailure | None,
                 paper: PaperStatus | None = None, http: int | None = None) -> None:
        with self._lock:
            if self._cancelled:
                return
            if paper is not None:
                paper.stage, paper.http, paper.native = request.purpose, http, None
            self._receipt.received(request, failure)
            self._state = DeliveryState.RESPONSE_RECEIVED

    def publish_code(self, paper: PaperStatus, code: str) -> None:
        with self._lock:
            if not self._cancelled and self.remaining():
                paper.native = code

    def _run(self, sender: "HttpsTransport", request: WireRequest) -> None:
        # An interrupted Thread.start() may have launched a worker. Exactly
        # one side takes responsibility for releasing the slot.
        with self._lock:
            if self._cancelled:
                return
            self._worker_owns_slot = True
        # No decoder or cache mutation in the worker. Never propagate its
        # traceback or exception context back to the caller.
        result: WireResponse | TransportError | None = None
        try:
            with _wanted.until(self._given_up):
                result = sender._send_once(request, self._receipt, self)
        except TransportError as exc:
            result = TransportError(exc.kind, exc.delivery, exc.diagnostic, detail=exc.detail,
                                    unauthorized=exc.unauthorized or self._unauthorized)
        except Exception:
            result = TransportError(TransportFailure.RESPONSE, self._state,
                                    unauthorized=self._unauthorized)
        finally:
            with self._lock:
                self._socket = None
                if not self._cancelled:
                    self._result = result
            _TIMED_SLOTS.release()
            self._done.set()

    def send(self, sender: "HttpsTransport", request: WireRequest,
             receipt: ResponseReceipt) -> WireResponse:
        self._receipt = receipt
        if not self.remaining():
            _reject(TransportFailure.DEADLINE)
        if not _TIMED_SLOTS.acquire(blocking=False):
            _reject(TransportFailure.CAPACITY)
        try:
            try:
                threading.Thread(target=self._run, args=(sender, request), daemon=True).start()
            except Exception:
                started = False
            else:
                started = True
            if not started:
                # start() can raise after the worker has observed a rejection.
                # Freeze both observations before reporting the capacity error.
                state = self._cancel()
                raise TransportError(TransportFailure.CAPACITY, state,
                                     unauthorized=self._unauthorized)
            finished = self._done.wait(self.remaining())
            with self._lock:
                if finished and self.remaining():
                    if isinstance(self._result, TransportError):
                        raise self._result
                    if self._result is None:
                        raise TransportError(TransportFailure.RESPONSE, self._state,
                                             unauthorized=self._unauthorized)
                    response = self._result
                    self._result = None
                    return response
        except BaseException:
            # Also cover Ctrl-C, caller timeouts, and cancellation while
            # starting the thread. Do not convert them to successful sends.
            self._cancel()
            raise
        # A known 401 still revokes the used lease even when diagnostics,
        # socket cleanup or scheduling exhausted the caller's budget.
        state = self._cancel()
        raise TransportError(TransportFailure.DEADLINE, state, unauthorized=self._unauthorized)

    def _cancel(self) -> DeliveryState:
        with self._lock:
            if self._cancelled:
                return self._state
            self._cancelled = True
            # This also runs when send() raises the worker's TransportError.
            # Keeping that error would create an attempt -> traceback -> send
            # frame -> attempt cycle retaining the request until cyclic GC.
            self._result = None
            if not self._worker_owns_slot:
                _TIMED_SLOTS.release()
            state, sock = self._state, self._socket
        # Interrupt a slow write/header/body. A resolver may still unwind
        # later, but cannot pass admit() or cause another request.
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
        return state


class HttpsTransport:
    """Zero-retry TLS-verified sender; disabled until explicitly opted in.

    Uses http.client directly: it does not read HTTP(S)_PROXY, copy environment
    credentials, follow redirects, keep a cookie jar or reuse connections.
    Never call with real keys without the maintainer's separate live approval.

    Token expiry is always checked against the real UTC clock, read before
    connecting and again after the TLS handshake. No caller-supplied clock is
    accepted (follow-up to the ChatGPT review of PR #24).

    At most one token request per provider and credential identity is in
    flight in this process (for Toss: per client id, across providers and
    profiles); a second concurrent one fails ``TOKEN_IN_FLIGHT`` before
    connecting. A received token response is attested with its send order
    and the clock reading taken just before the write. A Toss token send that
    starts writing retires every earlier Toss lease for that client in this
    process, even if the send then fails (ADR 0015). The final latest-token
    check of a Toss quote and the claim of its write are one atomic step, and
    a Toss token send fails ``QUOTE_IN_FLIGHT`` (nothing written) while a
    Toss quote for the same client is being written, so no quote write starts
    after a newer token write started. Nothing waits or retries.

    With ``collect_diagnostics=True`` (default off), an HTTP error response
    body is read within the usual bound only to extract a redacted status
    envelope into ``TransportError.diagnostic``; the body is then discarded.
    """

    __slots__ = ("_enabled", "_timeout_ms", "_diagnostics", "_paper_status", "_pacer", "_pid")

    def __init__(self, *, network_enabled: bool = False, timeout_ms: int = 5_000,
                 collect_diagnostics: bool = False, rate_limit: bool = False,
                 request_budget: SharedRequestBudget | None = None):
        if (type(network_enabled) is not bool or type(timeout_ms) is not int
                or not 1 <= timeout_ms <= 60_000 or type(collect_diagnostics) is not bool
                or type(rate_limit) is not bool
                or (request_budget is not None and (
                    type(request_budget) is not SharedRequestBudget or not rate_limit))):
            _reject(TransportFailure.INVALID_REQUEST)
        self._pid = os.getpid()
        self._enabled = network_enabled
        self._timeout_ms = timeout_ms
        self._diagnostics = collect_diagnostics
        self._paper_status: PaperStatus | None = None
        self._pacer: SharedRequestBudget | WritePacer | None = request_budget
        if self._pacer is None and rate_limit:
            self._pacer = WritePacer()

    def allows(self, source, purpose: str, *, reserve: bool = False) -> bool:
        if self._pid != os.getpid():
            return False
        path = source.token_path if purpose == "token" else source.path
        return self._pacer is None or self._pacer.allows(
            source.broker, source.environment, purpose, path, reserve=reserve
        )

    def _admit_write(self, request: WireRequest, scope: ExitStack) -> bool:
        source = request.source
        if isinstance(source, AuthRequirements) and isinstance(self._pacer, SharedRequestBudget):
            if self._pid != os.getpid():
                return False
            return self._pacer._try_admit(
                scope, source.broker, source.environment, "token", source.token_path, reserve=True,
            )
        return self.allows(source, request.purpose, reserve=True)

    @staticmethod
    def _now_ms() -> int | None:
        try:
            value = _wall_clock_ms()  # looked up at call time
        except Exception:
            return None
        if type(value) is not int or value < 0:
            return None
        return value

    def _checked_binding_time(self, request: WireRequest) -> int:
        """Sample the wall clock and check the exact credential and lease for this send."""
        now_ms = self._now_ms()
        if now_ms is None:
            _reject(TransportFailure.INVALID_REQUEST)
        failure = _binding_failure(request, now_ms)
        if failure is not None:
            _reject(failure)
        return now_ms

    def __repr__(self) -> str:
        return "HttpsTransport(<redacted>)"

    def _open_https(self, host: str, *, port: int | None, timeout: float,
                    context: ssl.SSLContext) -> http.client.HTTPSConnection:
        """Keep connection creation bound to the transport that owns the worker."""
        return http.client.HTTPSConnection(host, port=port, timeout=timeout, context=context)

    def _connect(self, host: str, port: int | None, attempt: _Attempt | None,
                 scope: _SendScope) -> http.client.HTTPSConnection:
        try:
            # Unlike create_default_context(), this does not inspect SSLKEYLOGFILE.
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_default_certs(ssl.Purpose.SERVER_AUTH)
            if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
                _reject(TransportFailure.TLS)
            timeout = self._timeout_ms / 1_000
            if attempt is not None:
                timeout = min(timeout, attempt.remaining())
                if not timeout:
                    _reject(TransportFailure.DEADLINE)
            conn = self._open_https(host, port=port, timeout=timeout, context=context)
            scope.connection = conn
            if _wanted.given_up():
                _reject(TransportFailure.GIVEN_UP)
            conn.connect()
            return conn
        except TransportError:
            raise
        except ssl.SSLError:
            failure = TransportFailure.TLS
        except Exception:
            failure = TransportFailure.CONNECT
        _reject(failure)

    def send(self, request: WireRequest, *, deadline_ns: int | None = None,
             receipt: ResponseReceipt | None = None) -> WireResponse:
        """One attempt. An optional absolute monotonic deadline spans multiple sends."""
        if self._pid != os.getpid():
            _reject(TransportFailure.INVALID_REQUEST)
        if receipt is None:
            receipt = ResponseReceipt()
        try:
            if deadline_ns is None:
                return self._send_once(request, receipt, None)
            return _Attempt(deadline_ns).send(self, request, receipt)
        except TransportError as error:
            # Include 401s observed just before timeout or a partial worker start.
            error.bind_rejection(receipt)
            raise

    def _send_once(self, request: WireRequest, receipt: ResponseReceipt,
                   attempt: _Attempt | None) -> WireResponse:
        if type(request) is not WireRequest:
            _reject(TransportFailure.INVALID_REQUEST)
        # Defend against mutated/fabricated request objects, not hostile Python.
        request.__post_init__()
        if not self._enabled:
            _reject(TransportFailure.NOT_ENABLED)
        self._checked_binding_time(request)
        if not self.allows(request.source, request.purpose):
            _reject(TransportFailure.LOCAL_LIMIT)
        scope = _SendScope()
        try:
            return self._exchange(request, attempt, scope, receipt)
        finally:
            # Also clean up if TLS or final admission failed before the write.
            scope.close()

    def _exchange(self, request: WireRequest, attempt: _Attempt | None,
                  scope: _SendScope, receipt: ResponseReceipt) -> WireResponse:
        # Timed observations must be ordered against caller cancellation.
        observer = attempt if attempt is not None else receipt
        parsed = urlsplit(request.origin)
        if parsed.hostname is None or request.credential_snapshot is None:
            _reject(TransportFailure.INVALID_REQUEST)
        target = request.path
        if request.query:
            target += "?" + urlencode(request.query)

        regular_daily_api_matched = False
        quote_api_matched = False
        daily_continuation = DailyContinuation.NONE
        sequence = None
        toss_client = None
        toss_quote_client = None
        if request.purpose == "quote" and request.source.broker == "toss":
            toss_quote_client = _toss_client(request.credential_snapshot.pair)
        if request.purpose == "token":
            snapshot = request.credential_snapshot
            key: tuple[object, object]
            if request.source.broker == "toss":
                # One token per client on the Toss side: serialise on the
                # client itself, across providers and profiles.
                toss_client = _toss_client(snapshot.pair)
                key = ("toss", toss_client)
            else:
                key = (id(snapshot.owner), snapshot.identity)
            sequence = scope.claim(key)

        response_status: int | None = None
        paper = None
        response_body: bytes | None = None
        before_write_ms: int | None = None
        before_write_ns: int | None = None
        diagnostic: GatewayStatus | None = None
        detail: str | None = None
        failure: TransportFailure | None = None
        state = DeliveryState.NOT_SENT
        conn = self._connect(parsed.hostname, parsed.port, attempt, scope)
        # Fail before charging a pacing interval for a change during TLS.
        if self._pacer is not None:
            self._checked_binding_time(request)
        if attempt is not None and attempt.expired():
            _reject(TransportFailure.DEADLINE)
        if _wanted.given_up():
            _reject(TransportFailure.GIVEN_UP)

        # A refusal releases the slot before socket cleanup. An admitted
        # token holds it until the worker has finished closing the connection.
        with ExitStack() as admission:
            if not self._admit_write(request, admission):
                _reject(TransportFailure.LOCAL_LIMIT)
            try:
                # A reservation may straddle close, revocation or expiry. Recheck
                # before Toss retirement and before a timed send becomes UNKNOWN.
                if sequence is not None:
                    before_write_ns = _elapsed_ns()
                before_write_ms = self._checked_binding_time(request)
                if failure is None and toss_client is not None:
                    assert sequence is not None
                    # From here Toss may issue a new token and invalidate the
                    # previous one, whatever this send's outcome turns out to be.
                    # Never start while a quote with the current token is writing.
                    with _TOKEN_STATE_LOCK:
                        if _TOSS_QUOTE_WRITES.get(toss_client):
                            failure = TransportFailure.QUOTE_IN_FLIGHT
                        elif attempt is not None and not attempt.admit(conn.sock):
                            failure = TransportFailure.DEADLINE
                        else:
                            _TOSS_TOKEN_WRITES[toss_client] = sequence
                # The same prepared request can be sent concurrently. Each
                # write owns a distinct claim, including during interruption.
                owner = object() if toss_quote_client is not None else None
                try:
                    if toss_quote_client is not None:
                        assert request.bearer_lease is not None
                        if not _claim_toss_quote_write(toss_quote_client,
                                                       request.bearer_lease.issue_sequence, owner):
                            failure = TransportFailure.TOKEN_UNAVAILABLE
                    # Toss token admission is atomic with retirement above.
                    if failure is None and attempt is not None and toss_client is None:
                        if not attempt.admit(conn.sock):
                            failure = (TransportFailure.GIVEN_UP if _wanted.given_up()
                                       else TransportFailure.DEADLINE)
                    elif failure is None and _wanted.given_up():
                        failure = TransportFailure.GIVEN_UP
                    if failure is None:
                        state = DeliveryState.UNKNOWN  # any write failure may be partial
                        try:
                            conn.request(
                                request.method, target, body=request.body,
                                headers=dict(request.headers),
                            )
                        except Exception:
                            failure = TransportFailure.WRITE
                finally:
                    if toss_quote_client is not None:
                        _release_toss_quote_write(toss_quote_client, owner)

                if failure is None:
                    try:
                        response = conn.getresponse()
                        response_status = response.status
                        state = DeliveryState.RESPONSE_RECEIVED
                    except Exception:
                        failure = TransportFailure.RESPONSE
                    else:
                        failure = http_failure(response_status)
                        if (request.source.environment == "paper" and request.source.broker in ("kis", "kiwoom")
                                and failure is not TransportFailure.RESPONSE):
                            paper = self._paper_status
                        if attempt is not None:
                            attempt.received(request, failure, paper, response_status)
                        else:
                            if paper is not None:
                                paper.stage, paper.http, paper.native = request.purpose, response_status, None
                            receipt.received(request, failure)
                        if (failure is TransportFailure.SERVER and response_status == 500
                                and request.source.broker == "meritz"):
                            failure, detail = _meritz_failure(response)
                            observer.received(request, failure)
                        elif request.source.broker == "meritz" and response_status in (400, 401, 403):
                            # A bad app key is HTTP 403. Keep its class and add the code.
                            _, detail = _meritz_failure(response)
                        elif (self._diagnostics and self._paper_status is None and failure is not None
                              and failure is not TransportFailure.RESPONSE):
                            diagnostic = _error_diagnostic(response, request)
                        elif (failure is not None and response_status >= 400
                              and self._paper_status is None
                              and request.source.broker in ("kis", "ls", "db", "toss")):
                            failure, detail, rejected = _gateway_failure(response, request, failure)
                            observer.received(request, TransportFailure.TOKEN_REJECTED if rejected
                                              else failure)

                if failure is None:
                    try:
                        if (not isinstance(request.source, (AuthRequirements, RegularDailyPlan))
                                and request.source.broker in ("kis", "kiwoom")):
                            # Kiwoom requires the response ID. Check any KIS echo
                            # defensively. Duplicate headers join with commas and fail.
                            kis = request.source.broker == "kis"
                            name = "tr_id" if kis else "api-id"
                            expected_id = dict(request.source.public_headers)[name]
                            actual_id = response.getheader(name)
                            quote_api_matched = (kis and actual_id is None) or (
                                type(actual_id) is str and actual_id == expected_id
                            )
                        if type(request.source) is RegularDailyPlan:
                            # HTTPResponse joins duplicates with commas. Retain only a
                            # single exact match, never a raw header or continuation key.
                            api_id = response.getheader("api-id")
                            regular_daily_api_matched = (
                                type(api_id) is str and api_id == REGULAR_DAILY_API_ID
                            )
                        if type(request.source) is UsPlan and request.source.broker == "db":
                            # DB spells the header with an underscore. Its key format is unpublished.
                            if (response.getheader("cont_yn") or "").upper() == "Y":
                                daily_continuation = DailyContinuation.MORE
                        elif type(request.source) in (RegularDailyPlan, ExtendedDailyPlan, AccountPlan,
                                                      MarketPlan, UsPlan):
                            daily_continuation = continuation_hint(
                                response.getheader("cont-yn"), response.getheader("next-key"),
                                spaces=type(request.source) is UsPlan
                                or type(request.source) is AccountPlan and request.source.venue != "KRX",
                            )
                        response_body = read_bounded_body(response, MAX_RESPONSE_BYTES)
                        # Never for an order: a page does not prove that it was refused.
                        if (type(request.source) is not OrderPlan
                                and response_body.lstrip().startswith(b"<")):
                            failure = TransportFailure.WEB_PAGE
                    except BodyTooLarge:
                        failure = TransportFailure.OVERSIZED
                    except Exception:
                        failure = TransportFailure.READ
                if (paper is not None and response_status is not None
                        and (attempt is None or not attempt.expired())):
                    code = _paper_native_code(request, response, response_status, response_body)
                    if code is not None:
                        if attempt is None:
                            paper.native = code
                        else:
                            attempt.publish_code(paper, code)
            finally:
                # Finish socket cleanup before releasing the shared token slot.
                scope.close()

        # Outside except handlers: prevent original URL/header/payload exceptions
        # from being retained by the public error via __context__.
        if failure is not None:
            raise TransportError(failure, state, diagnostic, detail=detail)
        assert response_status is not None and response_body is not None
        received = WireResponse(
            request, response_status, response_body,
            regular_daily_api_matched=regular_daily_api_matched,
            daily_continuation=daily_continuation,
            quote_api_matched=quote_api_matched,
        )
        if sequence is not None:
            assert before_write_ms is not None and before_write_ns is not None
            with _TOKEN_STATE_LOCK:
                _TOKEN_ATTESTATIONS[received] = _TokenSendAttestation(
                    sequence, before_write_ms, before_write_ns
                )
        return received
