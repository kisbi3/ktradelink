"""Experimental public market data (ADRs 0013, 0021, 0022 and 0023).

This module only composes the existing private pieces:

    request planner -> in-memory credential provider and token cache
    -> HttpsTransport token send -> save_example_token_response
    -> HttpsTransport quote send -> root status check -> native decoder -> typed model

Nothing is sent unless the caller created the client with
``allow_network=True`` and ``accept_unverified=True``. Each market-data
call sends at most one token request and at most one quote request. Nothing
is retried or refreshed in the background. Errors carry static reasons only
(see ``ktradelink.errors``).
"""

import json
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timezone
from decimal import Decimal
from os import getpid
from time import monotonic_ns
from typing import cast, overload

from ktradelink import _https_transport as _transport
from ktradelink._credential_runtime import (
    CredentialError,
    CredentialFailure,
    CredentialIdentity,
    CredentialPair,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
)
from ktradelink._daily_history import RegularDailyPlan, plan_regular_daily, select_daily
from ktradelink._error_codes import classify_quote_body_error
from ktradelink._https_transport import (
    HttpsTransport,
    TransportFailure,
    build_quote_request,
    build_token_request,
)
from ktradelink._markets import MarketPlan, decode_markets, markets_ready, plan_markets
from ktradelink._order_book_plan import (
    ORDER_BOOK_DEPTH,
    OrderBookRequestPlan,
    book_depth,
    decode_offline_order_book_response,
    plan_order_book_request,
)
from ktradelink._pacing import SharedRequestBudget
from ktradelink._request_plan import (
    QuotePlanUnavailable,
    QuoteRequestPlan,
    _is_public_symbol,
    _symbol_evidenced_for,
    authentication_requirements,
    decode_offline_quote_response,
    plan_ticker_request,
)
from ktradelink._token_codec import TokenError, TokenFailure, save_example_token_response
from ktradelink.errors import (
    AuthenticationError,
    BrokerRejected,
    BrokerUnavailable,
    ClientClosed,
    DeliveryState,
    InvalidParameter,
    InvalidSymbol,
    InvalidVenue,
    KTradeLinkError,
    NetworkDisabled,
    PermissionDenied,
    RateLimitExceeded,
    ResponseSchemaError,
    TransportError,
    UnsupportedCapability,
)
from ktradelink.models import Candle, Market, OrderBook, OrderBookLevel, Ticker
from ktradelink.models.candle import _session_anchor

KNOWN_BROKERS = ("kis", "kiwoom", "ls", "db", "toss", "meritz")
ENVIRONMENTS = ("live", "paper")
DOCUMENTED_CANDIDATE = "documented_candidate"
UNSUPPORTED = "unsupported"
# Library policy, not publisher evidence: a cached token with this little
# lifetime left is not reused, so it does not expire while a quote is in flight.
TOKEN_REUSE_MARGIN_MS = 60_000
_PROFILE_ALIAS = "public"
_SPEC_VENUES = ("KRX", "NXT", "BROKER_COMPOSITE")
_DECODER_DETAIL = re.compile(r"[A-Za-z0-9_.]{1,64}: [A-Za-z]{1,32}")
_KIWOOM_TICKER_PRICES = ("cur_prc", "open_pric", "high_pric", "low_pric")
_KIWOOM_BOOK_PRICES = ("sel_fpr_bid", "buy_fpr_bid") + tuple(
    f"{side}_{rank}th_pre_bid"
    for rank in range(2, ORDER_BOOK_DEPTH + 1)
    for side in ("sel", "buy")
)
_SIGNED_PRICE = re.compile(r"[+-][0-9]+(?:[.][0-9]+)?")
_SIGNED_ZERO = re.compile(r"[+-]0+(?:[.]0+)?")


@dataclass(frozen=True, slots=True)
class _QuoteStatus:
    status_field: str | None  # root quote status field (None for Toss result/error)
    status_ok: str | int | None  # exact accepted value and JSON type


@dataclass(frozen=True, slots=True)
class _FetchTickerProfile(_QuoteStatus):
    preflight: str  # synthetic payload decoded before anything is sent
    preflight_volume: int | None = 0  # expected volume from preflight decode
    negative_preflight: str | None = None  # payload the native build MUST reject


# Brokers whose public fetch_ticker is enabled. Adding one is a reviewed
# one-entry change here; its token/quote wire must already be enabled in
# _https_transport. Requiring the root status is library policy: the native
# decoders accept a missing status for synthetic examples (ADR 0008), but a
# missing upstream status is never treated as success on this public path.
_FETCH_TICKER = {
    "kis": _FetchTickerProfile(
        "rt_cd", "0", '{"rt_cd":"0","output":{"stck_prpr":"72000","acml_vol":"0"}}'),
    "kiwoom": _FetchTickerProfile(
        "return_code", 0,
        '{"return_code":0,"stk_cd":"005930","cur_prc":"72000","trde_qty":"0"}'),
    "ls": _FetchTickerProfile(
        "rsp_cd", "00000",
        '{"rsp_cd":"00000","t1102OutBlock":{"shcode":"005930","price":72000,"volume":0}}'),
    "db": _FetchTickerProfile(
        "rsp_cd", "00000",
        '{"rsp_cd":"00000","Out":{"Prpr":"72000"}}',
        preflight_volume=None,
        negative_preflight='{"Out":{"Prpr":"72000"}}',
    ),
    "meritz": _FetchTickerProfile(
        "rsp_cd", "0000",
        '{"rsp_cd":"0000","data":{"shrn_iscd":"005930","stck_prpr":72000,"acml_vol":0}}',
        negative_preflight='{"rsp_cd":"0000","data":{"shrn_iscd":"","stck_prpr":0}}',
    ),
    "toss": _FetchTickerProfile(
        None, None,
        '{"result":[{"symbol":"005930","lastPrice":"72000","currency":"KRW"}]}',
        preflight_volume=None,
    ),
}

# Explicit per-method allowlist. LS t1101 can be decoded offline but cannot
# select KRX. Adding a ticker profile never enables a book route.
_FETCH_ORDER_BOOK = {
    "kis": _QuoteStatus("rt_cd", "0"),
    "kiwoom": _QuoteStatus("return_code", 0),
    "db": _QuoteStatus("rsp_cd", "00000"),
    "toss": _QuoteStatus(None, None),
}
_FETCH_OHLCV = {"kiwoom": _QuoteStatus("return_code", 0)}
_METHODS: Mapping[str, Mapping[str, _QuoteStatus]] = {
    "fetch_ticker": _FETCH_TICKER,
    "fetch_order_book": _FETCH_ORDER_BOOK,
    "fetch_ohlcv": _FETCH_OHLCV,
    "load_markets": {"toss": _QuoteStatus(None, None)},
}

_DELIVERY = {
    _transport.DeliveryState.NOT_SENT: DeliveryState.NOT_SENT,
    _transport.DeliveryState.UNKNOWN: DeliveryState.UNKNOWN,
    _transport.DeliveryState.RESPONSE_RECEIVED: DeliveryState.RESPONSE_RECEIVED,
}
_TRANSPORT_CLASSES: dict[TransportFailure, type[KTradeLinkError]] = {
    TransportFailure.UNAUTHORIZED: AuthenticationError,
    TransportFailure.FORBIDDEN: PermissionDenied,
    TransportFailure.LOCAL_LIMIT: RateLimitExceeded,
    TransportFailure.RATE_LIMITED: RateLimitExceeded,
    TransportFailure.SERVER: BrokerUnavailable,
    TransportFailure.MERITZ_INVALID: AuthenticationError,
    TransportFailure.MERITZ_EXPIRED: AuthenticationError,
    TransportFailure.MERITZ_THROTTLED: RateLimitExceeded,
    TransportFailure.MERITZ_REJECTED: BrokerRejected,
    TransportFailure.NOT_ENABLED: NetworkDisabled,
    TransportFailure.EVIDENCE_MISSING: UnsupportedCapability,
    # Only close() changes this client's credentials.
    TransportFailure.STALE_CREDENTIAL: ClientClosed,
}


@dataclass(frozen=True, slots=True)
class Capability:
    """Honest per-environment state of one method. Nothing is ``supported``.

    ``documented_candidate`` means: implemented from publisher documentation
    and examples, tested offline only, never verified against a live or paper
    gateway (spec section 7).
    """

    broker: str
    method: str
    environment: str
    venue: str
    state: str
    reason: str


def _capability(broker: str, environment: str, method: str) -> Capability:
    try:
        authentication_requirements(broker, environment=environment)
        documented = True
    except (TypeError, ValueError):
        documented = False
    if not documented:
        state, reason = UNSUPPORTED, "environment_not_documented"
    elif broker not in _METHODS[method]:
        state, reason = UNSUPPORTED, "no_reviewed_token_and_quote_route"
    else:
        state, reason = DOCUMENTED_CANDIDATE, "publisher_documented_not_gateway_verified"
    venue = "BROKER_COMPOSITE" if method == "fetch_order_book" and broker == "toss" else "KRX"
    return Capability(broker, method, environment, venue, state, reason)


def capabilities(broker: str) -> tuple[Capability, ...]:
    """State by method, venue and environment for the selected broker.

    Anything not listed is unsupported. Toss books are composite only.
    """
    if type(broker) is not str or broker not in KNOWN_BROKERS:
        raise InvalidParameter("unknown_broker")
    return tuple(_capability(broker, env, method) for method in _METHODS for env in ENVIRONMENTS)


class Credentials:
    """App key and secret, supplied explicitly by the caller.

    The library never reads them from the environment, files or a keychain.
    ``repr``/``str`` are redacted and the object cannot be pickled or copied.
    Python memory stays introspectable: do not dump private attributes.
    """

    __slots__ = ("_pair",)

    def __init__(self, app_key: str, app_secret: str, *,
                 meritz_mac_address: str | None = None):
        try:
            pair = CredentialPair(app_key, app_secret, meritz_mac_address=meritz_mac_address)
        except CredentialError:
            pair = None
        if pair is None:  # raised outside the handler: no chained context
            raise InvalidParameter("invalid_credentials")
        self._pair = pair

    def __repr__(self) -> str:
        return "Credentials(<redacted>)"

    __str__ = __repr__

    def __reduce_ex__(self, protocol):
        raise TypeError("Credentials cannot be pickled or copied")


def _now_ms(stage: str, delivery: DeliveryState = DeliveryState.NOT_SENT) -> int:
    """The transport's real UTC clock, so tests patch a single function.

    A failure is reported for the request named by ``stage``: ``NOT_SENT``
    only before that request is written, ``RESPONSE_RECEIVED`` after its
    response arrived (a token may already have been issued).
    """
    try:
        value = _transport._wall_clock_ms()
    except Exception:
        value = None
    if type(value) is not int or value < 0:
        raise TransportError("clock_unavailable", delivery=delivery, stage=stage)
    return value


def _check_symbol(symbol: object, broker: str) -> None:
    """ADR 0016: public grammar, then the per-broker rule; nothing is sent.

    ``broker`` is required so that no caller can skip the per-broker rule.
    """
    if type(symbol) is not str or not _is_public_symbol(symbol):
        raise InvalidSymbol("symbol_must_be_six_uppercase_alphanumerics")
    if not _symbol_evidenced_for(broker, symbol):
        raise UnsupportedCapability("alphanumeric_symbol_not_evidenced_for_broker")


def _check_venue(venue: object) -> None:
    if type(venue) is not str or venue not in _SPEC_VENUES:
        raise InvalidVenue("unknown_venue")
    if venue != "KRX":
        raise UnsupportedCapability("venue_not_supported")


def _check_params(params: object) -> None:
    if params is None:
        return
    if not isinstance(params, Mapping):
        raise InvalidParameter("params_must_be_a_mapping")
    if len(params) != 0:
        raise InvalidParameter("params_not_supported")


def _from_transport(error: _transport.TransportError, stage: str) -> KTradeLinkError:
    cls = _TRANSPORT_CLASSES.get(error.kind, TransportError)
    return cls(error.kind.value, delivery=_DELIVERY[error.delivery], stage=stage)


def _from_credential(error: CredentialError, stage: str) -> KTradeLinkError:
    if error.kind in (CredentialFailure.MISSING, CredentialFailure.STALE):
        return ClientClosed("client_closed", stage=stage)
    return TransportError(error.kind.value, stage=stage)


def _from_token(error: TokenError) -> KTradeLinkError:
    received = DeliveryState.RESPONSE_RECEIVED
    if error.kind is TokenFailure.BROKER_REJECTED and error.decision is not None:
        return error.decision.error_cls(error.decision.reason, delivery=received, stage="token")
    if error.kind is TokenFailure.STALE_CREDENTIAL:
        return ClientClosed("client_closed", delivery=received, stage="token")
    if error.kind is TokenFailure.EVIDENCE_MISSING:
        return InvalidParameter(error.kind.value, delivery=received, stage="token")
    if error.kind is TokenFailure.UNACKNOWLEDGED:
        return UnsupportedCapability(error.kind.value, delivery=received, stage="token")
    if error.kind is TokenFailure.SUPERSEDED:
        return TransportError(error.kind.value, delivery=received, stage="token")
    return ResponseSchemaError(error.kind.value, delivery=received, stage="token")


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    values: dict = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("duplicate JSON field")
        values[key] = value
    return values


def _no_constant(_value: str) -> None:
    raise ValueError("non-finite JSON number")


def _status_failure(
    broker: str, profile: _QuoteStatus, text: str, *, ticker_symbol: str | None,
    quote_api_matched: bool,
) -> tuple[KTradeLinkError, bool] | None:
    """Root status check plus pinned HTTP-200 body error mapping (ADR 0017)."""
    try:
        root = json.loads(text, object_pairs_hook=_no_duplicate_keys,
                          parse_constant=_no_constant)
    except (ValueError, TypeError, RecursionError):
        root = None
        malformed = True
    else:
        malformed = False
    received = DeliveryState.RESPONSE_RECEIVED
    if malformed or type(root) is not dict:
        return (ResponseSchemaError("quote_response_not_a_json_object",
                                    delivery=received, stage="quote"), False)
    if profile.status_field is None:
        # Toss success uses a typed result envelope with no status code
        # field and states ``result`` and ``error`` never co-occur (ADR 0018).
        if "error" in root:
            if "result" in root:
                return (ResponseSchemaError("quote_ambiguous_result_and_error",
                                            delivery=received, stage="quote"), False)
            return (BrokerRejected("quote_status_not_success",
                                   delivery=received, stage="quote"), False)
        if "result" not in root:
            return (ResponseSchemaError("quote_status_missing",
                                        delivery=received, stage="quote"), False)
        expected_shape = dict if profile is _FETCH_ORDER_BOOK["toss"] else list
        if type(root["result"]) is not expected_shape:
            return (ResponseSchemaError("quote_status_invalid",
                                        delivery=received, stage="quote"), False)
        return None
    if profile.status_field not in root:
        return (ResponseSchemaError("quote_status_missing", delivery=received, stage="quote"),
                False)
    value = root[profile.status_field]
    if type(value) is not type(profile.status_ok):  # includes an explicit null
        return (ResponseSchemaError("quote_status_invalid", delivery=received, stage="quote"),
                False)
    if value != profile.status_ok:
        decision = classify_quote_body_error(broker, root)
        return (decision.error_cls(decision.reason, delivery=received, stage="quote"),
                decision.drop_token)
    if ticker_symbol is not None and broker in ("kis", "kiwoom"):
        if broker == "kis":
            output = root.get("output")
            if type(output) is not dict:
                return None  # The native decoder rejects a missing or malformed block.
            echo = output.get("stck_shrn_iscd")
        else:
            echo = root.get("stk_cd")
        if type(echo) is not str or echo != ticker_symbol:
            return (ResponseSchemaError("quote_symbol_unverified", delivery=received,
                                        stage="quote"), False)
    if broker == "kiwoom" and quote_api_matched is True:
        # The field tables allow signed text but do not define its meaning.
        # Check the entire source depth, including levels beyond the output cap.
        fields: tuple[str, ...]
        if ticker_symbol is not None:
            fields = _KIWOOM_TICKER_PRICES
        elif profile is _FETCH_ORDER_BOOK["kiwoom"]:
            fields = _KIWOOM_BOOK_PRICES
        else:
            return None
        for field in fields:
            price = root.get(field)
            if (type(price) is str and price.startswith(("+", "-"))
                    and _SIGNED_PRICE.fullmatch(price)):
                reason = "quote_signed_zero" if _SIGNED_ZERO.fullmatch(price) else "quote_signed_price"
                return (ResponseSchemaError(reason, delivery=received, stage="quote",
                                            detail=f"{field}: InvalidPrice"), False)
    return None


def _decoder_preflight(broker: str) -> bool:
    """Decode a synthetic payload with the installed native module.

    A version check alone can pass an old or partial build (ADR 0012).
    """
    profile = _FETCH_TICKER[broker]
    try:
        from ktradelink._native import decode_ticker_candidate

        ticker = decode_ticker_candidate(broker, "005930", "KRX", profile.preflight)
        # Provenance too: a build that mislabels symbol or venue must fail
        # here, before any token is requested (ChatGPT review of PR #28, M2).
        if not (type(ticker) is Ticker and ticker.broker == broker
                and ticker.symbol == "005930" and ticker.venue == "KRX"
                and ticker.last == Decimal("72000")
                and ticker.volume == profile.preflight_volume):
            return False
    except Exception:
        return False
    if profile.negative_preflight is not None:
        # Reject older native builds that still accept a missing required status
        # (PR #35 L1, ADR 0018).
        try:
            decode_ticker_candidate(broker, "005930", "KRX", profile.negative_preflight)
        except ValueError:
            return True
        except Exception:
            return False
        return False
    return True


_TOSS_BOOK_SCOPE = "Toss domestic KRX + NXT price-aggregated book"


def _toss_book_ready() -> bool:
    try:
        from ktradelink._native import decode_order_book_candidate

        payload = '{"result":{"currency":"KRW","asks":[],"bids":[{"price":"99","volume":"0"}]}}'
        book = decode_order_book_candidate("toss", "005930", "BROKER_COMPOSITE", payload)
        if book != OrderBook("005930", "BROKER_COMPOSITE", "toss",
                             (OrderBookLevel(Decimal(99), 0),), (),
                             scope_description=_TOSS_BOOK_SCOPE):
            return False
    except Exception:
        return False
    try:
        decode_order_book_candidate("toss", "005930", "KRX", payload)
    except ValueError as error:
        return str(error) == "venue: UnsupportedVenue"
    except Exception:
        return False
    return False


def _book_decoder_preflight(broker: str) -> bool:
    """Probe both sides, the output cap and rejection beyond it before any send."""
    if broker not in _FETCH_ORDER_BOOK:
        return False
    if broker == "toss":
        return _toss_book_ready()
    levels: dict[str, object] = {}
    root: dict[str, object]
    if broker == "kis":
        root = {"rt_cd": "0", "output1": levels}
        for rank in range(1, ORDER_BOOK_DEPTH + 1):
            levels[f"askp{rank}"] = str(100 + rank)
            levels[f"bidp{rank}"] = str(100 - rank)
            levels[f"askp_rsqn{rank}"] = str(rank)
            levels[f"bidp_rsqn{rank}"] = str(rank - 1)
        last_price, last_size = f"bidp{ORDER_BOOK_DEPTH}", f"bidp_rsqn{ORDER_BOOK_DEPTH}"
    elif broker == "db":
        root = {"rsp_cd": "00000", "Out": levels}
        for rank in range(1, book_depth(broker) + 1):
            levels[f"Askp{rank}"] = str(100 + rank)
            levels[f"Bidp{rank}"] = str(100 - rank)
            levels[f"AskpRsqn{rank}"] = str(rank)
            levels[f"BidpRsqn{rank}"] = str(rank - 1)
        last_price, last_size = "Bidp5", "BidpRsqn5"
    elif broker == "kiwoom":
        levels["return_code"] = 0
        root = levels
        for rank in range(1, ORDER_BOOK_DEPTH + 1):
            part = "fpr" if rank == 1 else f"{rank}th_pre"
            levels[f"sel_{part}_bid"] = str(100 + rank)
            levels[f"buy_{part}_bid"] = str(100 - rank)
            levels[f"sel_{part}_req"] = str(rank)
            levels[f"buy_{part}_req"] = str(rank - 1)
        last_price = f"buy_{ORDER_BOOK_DEPTH}th_pre_bid"
        last_size = f"buy_{ORDER_BOOK_DEPTH}th_pre_req"
    else:
        return False
    try:
        from ktradelink._native import decode_order_book_candidate

        book = decode_order_book_candidate(broker, "005930", "KRX", json.dumps(root), limit=2)
        expected = OrderBook(
            symbol="005930", venue="KRX", broker=broker,
            bids=(OrderBookLevel(Decimal(99), 0), OrderBookLevel(Decimal(98), 1)),
            asks=(OrderBookLevel(Decimal(101), 1), OrderBookLevel(Decimal(102), 2)),
        )
        if type(book) is not OrderBook or book != expected:
            return False
    except Exception:
        return False
    # A decoder that truncates before validating the entire source book
    # would hide an unverified zero-price placeholder at the last rank.
    levels[last_price] = levels[last_size] = "0"
    try:
        decode_order_book_candidate(broker, "005930", "KRX", json.dumps(root), limit=2)
    except ValueError as error:
        return str(error) == f"{last_price}: UnverifiedEmptyLevel"
    except Exception:
        return False
    return False


def _daily_decoder_preflight() -> bool:
    """Check the actual ka11081 seam and its symbol binding before token issuance."""
    row = {
        "dt": "20261102", "open_pric": "10", "high_pric": "12", "low_pric": "9",
        "cur_prc": "11.0100", "trde_qty": "0",
    }
    root = {"return_code": 0, "stk_cd": "005930", "result_list": [row]}
    try:
        from ktradelink._native import decode_kiwoom_regular_daily_candidate as decode

        result = decode("005930", "KRX", "adjusted", json.dumps(root))
        expected = Candle(
            "005930", "KRX", "kiwoom", "1d", _session_anchor("2026-11-02"), "2026-11-02",
            Decimal(10), Decimal(12), Decimal(9), Decimal("11.0100"), 0, "adjusted", "regular",
        )
        if (type(result) is not tuple or result != (expected,) or type(result[0]) is not Candle
                or result[0].close.as_tuple() != expected.close.as_tuple()):
            return False
    except Exception:
        return False
    try:
        decode("000660", "KRX", "adjusted", json.dumps(root))
    except ValueError as error:
        return str(error) == "stk_cd: AmbiguousSymbol"
    except Exception:
        return False
    return False


_CONSTRUCT = object()


class BrokerClient:
    """One broker, one environment, one set of credentials. Use ``connect()``.

    Experimental: the capability is ``documented_candidate`` only. Thread
    safe within one process. Not coordinated across processes: two clients or
    processes using the same app key can invalidate each other's tokens.
    """

    __slots__ = ("_broker", "_environment", "_identity", "_provider", "_cache",
                 "_transport", "_deadline_ms", "_network", "_kis_tz", "_db_prod_ack", "_db_no_prior_ack",
                 "_token_owner_pid", "_token_lock", "_state_lock", "_closed", "_decoder_ready",
                 "_book_decoder_ready", "_daily_decoder_ready", "_market_cache", "_market_lock")

    def __init__(self, key: object, broker: str, environment: str, pair: CredentialPair,
                 *, allow_network: bool, timeout_ms: int,
                 kis_expiry_timezone: timezone | None, deadline_ms: int | None = None,
                 db_production_key_acknowledged: bool = False,
                 db_no_prior_token_acknowledged: bool = False, rate_limit: bool = False,
                 request_budget: SharedRequestBudget | None = None):
        if key is not _CONSTRUCT:
            raise TypeError("create clients with ktradelink.connect()")
        self._broker = broker
        self._environment = environment
        self._identity = CredentialIdentity(broker, environment, _PROFILE_ALIAS)
        self._provider = InMemoryCredentialProvider()
        self._provider.put(self._identity, pair)
        self._cache = InMemoryTokenCache(bound_elapsed=True)
        self._transport = HttpsTransport(network_enabled=allow_network, timeout_ms=timeout_ms,
                                         rate_limit=rate_limit, request_budget=request_budget)
        self._deadline_ms = deadline_ms
        self._network = allow_network
        self._kis_tz = kis_expiry_timezone
        self._db_prod_ack = db_production_key_acknowledged
        self._db_no_prior_ack = db_no_prior_token_acknowledged
        self._token_owner_pid = getpid()
        self._token_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._closed = False
        self._decoder_ready = False
        self._book_decoder_ready = False
        self._daily_decoder_ready = False
        self._market_cache: dict[str, tuple[int, tuple[Market, ...]]] = {}
        self._market_lock = threading.Lock()

    @property
    def broker(self) -> str:
        return self._broker

    @property
    def environment(self) -> str:
        return self._environment

    @property
    def network_enabled(self) -> bool:
        return self._network

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def capabilities(self) -> tuple[Capability, ...]:
        return tuple(_capability(self._broker, self._environment, method) for method in _METHODS)

    def __repr__(self) -> str:
        network = "enabled" if self._network else "disabled"
        state = ", closed" if self._closed else ""
        return (f"BrokerClient(broker={self._broker!r}, environment={self._environment!r}, "
                f"network={network}{state})")

    __str__ = __repr__

    def __reduce_ex__(self, protocol):
        raise TypeError("BrokerClient cannot be pickled or copied")

    def __enter__(self) -> "BrokerClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Drop the credentials and any cached token from this client.

        This removes references only; Python cannot erase strings from memory.
        A token already issued stays valid at the broker until it expires.
        """
        if self._token_owner_pid != getpid():
            # A fork can copy locks held by vanished threads. Detach this
            # child's private copies without entering any inherited locks.
            if not self._closed:
                self._closed = True
                self._market_cache = {}
                self._provider = InMemoryCredentialProvider()
                self._cache = InMemoryTokenCache(bound_elapsed=True)
            return
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
            self._market_cache.clear()
            # A concurrent put either completes before clear (then revoke drops
            # it) or sees a stale snapshot under the provider lock.
            self._provider.clear(self._identity)
            self._cache.revoke(self._provider, self._identity)

    def _deadline(self) -> int | None:
        if self._deadline_ms is None:
            return None
        return _transport._elapsed_ns() + self._deadline_ms * 1_000_000

    @staticmethod
    def _check_deadline(end: int | None, stage: str, delivery: DeliveryState) -> None:
        if end is not None and _transport._elapsed_ns() >= end:
            raise TransportError("deadline_exceeded", stage=stage, delivery=delivery)

    def load_markets(self, *, market: str, reload: bool = False) -> tuple[Market, ...]:
        """Active Toss listings for one explicit board. Cache for at most 24 hours.

        Supply market="KOSPI" or "KOSDAQ". A failed reload never replaces the
        previous snapshot. A concurrent miss fails without a second request.
        """
        end = self._deadline()
        if type(market) is not str or market not in ("KOSPI", "KOSDAQ") or type(reload) is not bool:
            raise InvalidParameter("invalid_market_options")
        if self._broker not in _METHODS["load_markets"]:
            raise UnsupportedCapability("market_list_not_enabled")
        self._require_network()
        with self._state_lock:
            if self._closed:
                raise ClientClosed("client_closed")
            cached = self._market_cache.get(market)
            if not reload and cached is not None and monotonic_ns() < cached[0]:
                return cached[1]
            if not self._market_lock.acquire(blocking=False):
                raise TransportError("market_list_in_flight", stage="quote")
        try:
            plan = plan_markets(self._broker, self._environment, market)
            if not markets_ready(plan):
                raise UnsupportedCapability("native_decoder_unavailable")
            self._ensure_token(plan, end)
            rows = self._fetch_quote(plan, end)
            with self._state_lock:
                if self._closed:
                    raise ClientClosed("client_closed", stage="quote",
                                       delivery=DeliveryState.RESPONSE_RECEIVED)
                self._market_cache[market] = (monotonic_ns() + 86_400_000_000_000, rows)
            return rows
        finally:
            self._market_lock.release()

    def fetch_ticker(self, symbol: str, *, venue: str = "KRX",
                     params: Mapping[str, object] | None = None) -> Ticker:
        """Current quote for one six-character KRX stock code, as a ``Ticker``.

        Sends at most one token request (only when no reusable token is
        cached) and one quote request. Never retries. ``params`` must be
        ``None`` or empty. ``retrieved_at``/``timestamp`` are ``None``.
        """
        end = self._deadline()
        _check_symbol(symbol, self._broker)
        _check_venue(venue)
        _check_params(params)
        self._require_network()
        if not self._decoder_ready:
            if not _decoder_preflight(self._broker):
                raise UnsupportedCapability("native_decoder_unavailable")
            self._decoder_ready = True
        plan = plan_ticker_request(self._broker, symbol, venue=venue,
                                   environment=self._environment)
        self._ensure_token(plan, end)
        return self._fetch_quote(plan, end)

    def fetch_order_book(self, symbol: str, *, venue: str = "KRX", limit: int | None = None,
                         params: Mapping[str, object] | None = None) -> OrderBook:
        """Experimental KIS/Kiwoom/DB KRX book, best level first on each side.

        Toss requires explicit venue="BROKER_COMPOSITE" and reports variable
        depth. Validate the full source before capping each side. No retries.
        """
        end = self._deadline()
        _check_symbol(symbol, self._broker)
        if self._broker == "toss":
            if type(venue) is not str or venue not in _SPEC_VENUES:
                raise InvalidVenue("unknown_venue")
            if venue != "BROKER_COMPOSITE":
                raise UnsupportedCapability("toss_requires_composite_book")
        else:
            _check_venue(venue)
        _check_params(params)
        if limit is not None and (type(limit) is not int or not 1 <= limit <= book_depth(self._broker)):
            raise InvalidParameter("order_book_limit_out_of_range")
        if self._broker not in _FETCH_ORDER_BOOK:
            raise UnsupportedCapability("order_book_not_enabled")
        self._require_network()
        if not self._book_decoder_ready:
            if not _book_decoder_preflight(self._broker):
                raise UnsupportedCapability("native_decoder_unavailable")
            self._book_decoder_ready = True
        plan = plan_order_book_request(self._broker, symbol, venue=venue,
                                       environment=self._environment, limit=limit)
        self._ensure_token(plan, end)
        return self._fetch_quote(plan, end)

    def fetch_ohlcv(
        self, symbol: str, timeframe: str = "1d", since: int | None = None,
        limit: int | None = None, *, until: int | None = None, venue: str = "KRX",
        adjustment: str, session: str = "regular", params: Mapping[str, object] | None = None,
    ) -> tuple[Candle, ...]:
        """Experimental Kiwoom adjusted KRX daily candles, oldest first.

        Supply both UTC millisecond bounds [since, until) and adjustment="adjusted".
        A label is Seoul midnight. The last label is the adjustment base date.
        Skip known KRX closures in 2020–2027. A window containing no
        required labels returns () without any network access. One page
        must prove the earliest requested bars or raise IncompleteMarketData.
        Dates outside the snapshot remain required, including weekends.
        """
        end = self._deadline()
        _check_symbol(symbol, self._broker)
        _check_venue(venue)
        _check_params(params)
        if any(type(value) is not str for value in (timeframe, adjustment, session)):
            raise InvalidParameter("invalid_daily_options")
        if self._broker not in _FETCH_OHLCV or (timeframe, adjustment, session) != (
            "1d", "adjusted", "regular"
        ):
            raise UnsupportedCapability("daily_route_not_enabled")
        try:
            plan = plan_regular_daily(
                self._broker, symbol, venue=venue, environment=self._environment,
                since_ms=since, until_ms=until, limit=limit,
            )
        except QuotePlanUnavailable:
            invalid = True
        else:
            invalid = False
        if invalid:
            raise InvalidParameter("invalid_daily_interval_or_limit")
        if self._closed:
            raise ClientClosed("client_closed")
        if plan is None:
            return ()
        self._require_network()
        if not self._daily_decoder_ready:
            if not _daily_decoder_preflight():
                raise UnsupportedCapability("native_decoder_unavailable")
            self._daily_decoder_ready = True
        self._ensure_token(plan, end)
        return self._fetch_quote(plan, end)

    def _require_network(self) -> None:
        # Includes load_markets before its cache lookup and state lock.
        if self._token_owner_pid != getpid():
            self.close()
            raise ClientClosed("client_inherited_from_another_process")
        if self._closed:
            raise ClientClosed("client_closed")
        if not self._network:
            raise NetworkDisabled("network_not_enabled")

    def _token_ready(self) -> bool:
        """Local status snapshot. Never refresh or mutate a lease here."""
        if self._closed or not self._network or self._token_owner_pid != getpid():
            return False
        lease = self._cache.peek(
            self._provider, self._identity, now_ms=_now_ms("token"),
            min_remaining_ms=TOKEN_REUSE_MARGIN_MS,
        )
        if lease is None:
            return False
        return self._broker != "toss" or _transport._toss_token_write_is_latest(
            lease.snapshot.pair, lease.issue_sequence,
        )

    def _reusable_token(self) -> bool:
        now = _now_ms("token")
        try:
            self._cache.get(self._provider, self._identity, now_ms=now,
                            min_remaining_ms=TOKEN_REUSE_MARGIN_MS)
        except CredentialError:
            return False
        return True

    def _ensure_token(self, plan, end: int | None) -> None:
        self._check_deadline(end, "quote", DeliveryState.NOT_SENT)
        if not self._transport.allows(plan, "quote"):
            raise RateLimitExceeded("local_rate_limit", stage="quote")
        if self._reusable_token():
            return
        # Never wait for another thread's token request and then send our own:
        # that would repeat a possibly delivered request. Fail fast instead.
        if not self._token_lock.acquire(blocking=False):
            raise TransportError("token_request_in_flight", stage="token")
        try:
            if not self._reusable_token():
                self._issue_token(end)
        finally:
            self._token_lock.release()

    def _issue_token(self, end: int | None = None) -> None:
        failure: KTradeLinkError | None = None
        try:
            request = build_token_request(self._identity, self._provider)
        except CredentialError as error:
            failure = _from_credential(error, "token")
        except _transport.TransportError as error:
            failure = _from_transport(error, "token")
        if failure is not None:
            raise failure
        # DB can return the same token with its original expiry. Consume the
        # no-prior-token assertion under _token_lock before attempting I/O,
        # including when the caller is interrupted or a late body is discarded.
        prior_ack = self._db_no_prior_ack
        if self._broker == "db":
            if not self._transport.allows(request.source, "token"):
                raise RateLimitExceeded("local_rate_limit", stage="token")
            if not prior_ack:
                raise AuthenticationError("db_prior_token_uncertain", stage="token")
            self._db_no_prior_ack = False
        try:
            response = self._transport.send(request, deadline_ns=end)
        except _transport.TransportError as error:
            if error.delivery is _transport.DeliveryState.NOT_SENT:
                self._db_no_prior_ack = prior_ack
            failure = _from_transport(error, "token")
        if failure is not None:
            raise failure
        self._check_deadline(end, "token", DeliveryState.RESPONSE_RECEIVED)
        # The token response has arrived: a clock failure here must not claim
        # the token request was never sent (ChatGPT review of PR #28, M1).
        now = _now_ms("token", DeliveryState.RESPONSE_RECEIVED)
        try:
            save_example_token_response(
                response, self._identity, self._provider, self._cache, now_ms=now,
                kis_expiry_timezone=self._kis_tz,
                db_production_key_acknowledged=self._db_prod_ack,
                db_no_prior_token_acknowledged=prior_ack,
            )
        except TokenError as error:
            failure = _from_token(error)
        if failure is not None:
            raise failure
        # Known leases have process-level duplicate-token tracking (ADR 0015).
        self._db_no_prior_ack = prior_ack

    def _drop_token(self, rejected: object) -> None:
        """After a quote 401 or in-body token rejection, stop reusing that token."""
        self._cache.revoke_if_current(self._provider, self._identity, rejected)

    @overload
    def _fetch_quote(self, plan: QuoteRequestPlan, end: int | None = None) -> Ticker: ...

    @overload
    def _fetch_quote(self, plan: OrderBookRequestPlan, end: int | None = None) -> OrderBook: ...

    @overload
    def _fetch_quote(self, plan: RegularDailyPlan, end: int | None = None) -> tuple[Candle, ...]: ...

    @overload
    def _fetch_quote(self, plan: MarketPlan, end: int | None = None) -> tuple[Market, ...]: ...

    def _fetch_quote(
        self, plan: QuoteRequestPlan | OrderBookRequestPlan | RegularDailyPlan | MarketPlan,
        end: int | None = None,
    ) -> Ticker | OrderBook | tuple[Candle, ...] | tuple[Market, ...]:
        failure: KTradeLinkError | None = None
        now = _now_ms("quote")
        try:
            request = build_quote_request(plan, self._identity, self._provider, self._cache,
                                          now_ms=now)
        except CredentialError as error:
            if error.kind is CredentialFailure.TOKEN_MISSING:
                failure = TransportError(error.kind.value, stage="quote")
            else:
                failure = _from_credential(error, "quote")
        except _transport.TransportError as error:
            failure = _from_transport(error, "quote")
        if failure is not None:
            raise failure
        unauthorized = False
        try:
            response = self._transport.send(request, deadline_ns=end)
        except _transport.TransportError as error:
            failure = _from_transport(error, "quote")
            unauthorized = error.unauthorized
        if failure is not None:
            if unauthorized:
                self._drop_token(request.bearer_lease)
            raise failure
        result = self._decode(plan, request, response)
        self._check_deadline(end, "quote", DeliveryState.RESPONSE_RECEIVED)
        return result

    def _decode(
        self, plan: QuoteRequestPlan | OrderBookRequestPlan | RegularDailyPlan | MarketPlan,
        request: _transport.WireRequest, response: _transport.WireResponse,
    ) -> Ticker | OrderBook | tuple[Candle, ...] | tuple[Market, ...]:
        received = DeliveryState.RESPONSE_RECEIVED
        if response.request is not request or response.status != 200:
            raise ResponseSchemaError("quote_response_unbound", delivery=received, stage="quote")
        try:
            text = response.json_text
        except _transport.TransportError:
            text = None
        if text is None:
            raise ResponseSchemaError("quote_response_not_utf8", delivery=received,
                                      stage="quote")
        if type(plan) is RegularDailyPlan:
            if response.regular_daily_api_matched is not True:
                raise ResponseSchemaError("daily_api_id_mismatch", delivery=received, stage="quote")
            profile = _FETCH_OHLCV[self._broker]
        elif type(plan) is MarketPlan:
            profile = _METHODS["load_markets"][self._broker]
        elif type(plan) is OrderBookRequestPlan:
            profile = _FETCH_ORDER_BOOK[self._broker]
        else:
            profile = _FETCH_TICKER[self._broker]
        status_result = _status_failure(
            self._broker, profile, text,
            ticker_symbol=plan.symbol if type(plan) is QuoteRequestPlan else None,
            quote_api_matched=response.quote_api_matched,
        )
        if status_result is not None:
            failure, drop_token = status_result
            if drop_token:
                self._drop_token(request.bearer_lease)
            raise failure
        if (type(plan) in (QuoteRequestPlan, OrderBookRequestPlan)
                and self._broker in ("kis", "kiwoom") and response.quote_api_matched is not True):
            raise ResponseSchemaError("quote_api_id_mismatch", delivery=received, stage="quote")
        result: Ticker | OrderBook | tuple[Candle, ...] | tuple[Market, ...] | None = None
        detail = None
        try:
            if type(plan) is RegularDailyPlan:
                from ktradelink._native import decode_kiwoom_regular_daily_candidate

                result = decode_kiwoom_regular_daily_candidate(
                    plan.symbol, plan.venue, "adjusted", text
                )
            elif type(plan) is MarketPlan:
                result = decode_markets(plan, text)
            elif type(plan) is OrderBookRequestPlan:
                result = decode_offline_order_book_response(
                    plan, http_status=response.status, json_text=text
                )
            elif type(plan) is QuoteRequestPlan:
                result = decode_offline_quote_response(plan, http_status=response.status,
                                                       json_text=text)
        except Exception as error:
            # The Rust decoder's ValueError text is a static "<field>: <Kind>".
            message = str(error) if type(error) is ValueError else ""
            detail = message if _DECODER_DETAIL.fullmatch(message) else None
        if result is None:
            raise ResponseSchemaError("quote_rejected_by_decoder", delivery=received,
                                      stage="quote", detail=detail)
        if type(plan) is RegularDailyPlan:
            return select_daily(plan, cast(tuple[Candle, ...], result),
                                continuation=response.daily_continuation)
        if type(plan) is MarketPlan:
            return cast(tuple[Market, ...], result)
        expected_type = OrderBook if type(plan) is OrderBookRequestPlan else Ticker
        if (not isinstance(result, (Ticker, OrderBook)) or type(result) is not expected_type
                or not isinstance(plan, (QuoteRequestPlan, OrderBookRequestPlan))
                or result.symbol != plan.symbol
                or result.venue != plan.venue or result.broker != self._broker):
            raise ResponseSchemaError("quote_provenance_mismatch", delivery=received,
                                      stage="quote")
        if type(plan) is OrderBookRequestPlan and type(result) is OrderBook:
            depth = book_depth(self._broker) if plan.limit is None else plan.limit
            if plan.broker == "toss":
                if result.scope_description != _TOSS_BOOK_SCOPE or (
                    plan.limit is not None and max(len(result.bids), len(result.asks)) > depth
                ):
                    raise ResponseSchemaError("composite_book_mismatch", delivery=received,
                                              stage="quote")
            elif len(result.bids) != depth or len(result.asks) != depth:
                raise ResponseSchemaError("order_book_depth_mismatch", delivery=received,
                                          stage="quote")
        return result


def connect(
    broker: str, *, environment: str, credentials: Credentials,
    allow_network: bool = False, accept_unverified: bool = False,
    kis_expiry_timezone: timezone | None = None, timeout_ms: int = 5_000,
    deadline_ms: int | None = None,
    db_production_key_acknowledged: bool = False,
    db_no_prior_token_acknowledged: bool = False, rate_limit: bool = False,
    request_budget: SharedRequestBudget | None = None,
) -> BrokerClient:
    """Create an experimental client. Nothing is sent by this call.

    - ``environment`` is required (``"live"`` or ``"paper"``); there is no
      fallback between them.
    - ``allow_network=True`` is required before a market-data method sends
      anything, and then ``accept_unverified=True`` must acknowledge that the
      capability is only ``documented_candidate``.
    - KIS requires ``kis_expiry_timezone`` (a ``datetime.timezone``): the KIS
      token expiry is a naive timestamp whose time zone the publisher sample
      does not confirm. Other brokers reject it.
    - Meritz requires a caller-supplied ``Credentials(..., meritz_mac_address=...)``
      before network opt-in. No device information is collected by the SDK.
    - ``rate_limit=True`` enables local, non-blocking pacing per client.
    - Optional ``request_budget`` coordinates paced writes with other clients
      that explicitly use the same budget. Requires ``rate_limit=True``.
    - ``timeout_ms`` is a per-socket-operation timeout (1-60000), not a
      deadline for the whole call.
    - Optional ``deadline_ms`` (1-60000) shares one elapsed budget across
      token and data I/O. Late results are rejected. Local CPU work is
      checked at boundaries and cannot be interrupted.
    """
    if type(broker) is not str or broker not in KNOWN_BROKERS:
        raise InvalidParameter("unknown_broker")
    if type(environment) is not str or environment not in ENVIRONMENTS:
        raise InvalidParameter("unknown_environment")
    if _capability(broker, environment, "fetch_ticker").state != DOCUMENTED_CANDIDATE:
        raise UnsupportedCapability("broker_or_environment_not_enabled")
    if type(credentials) is not Credentials:
        raise InvalidParameter("credentials_required")
    if (type(allow_network) is not bool or type(accept_unverified) is not bool
            or type(db_production_key_acknowledged) is not bool
            or type(db_no_prior_token_acknowledged) is not bool or type(rate_limit) is not bool):
        raise InvalidParameter("flags_must_be_bool")
    if request_budget is not None and (
        type(request_budget) is not SharedRequestBudget or not rate_limit
    ):
        raise InvalidParameter("invalid_shared_request_budget")
    if credentials._pair.meritz_mac_address is not None and broker != "meritz":
        raise InvalidParameter("device_only_for_meritz")
    if allow_network and broker == "meritz" and credentials._pair.meritz_mac_address is None:
        raise UnsupportedCapability("meritz_explicit_device_required")
    if broker != "db" and (db_production_key_acknowledged or db_no_prior_token_acknowledged):
        raise InvalidParameter("db_acknowledgements_only_for_db")
    if allow_network and not accept_unverified:
        raise UnsupportedCapability("unverified_capability_not_acknowledged")
    if broker == "db" and allow_network and not (
            db_production_key_acknowledged and db_no_prior_token_acknowledged):
        raise UnsupportedCapability("db_acknowledgements_required")
    if deadline_ms is not None and (type(deadline_ms) is not int or not 1 <= deadline_ms <= 60_000):
        raise InvalidParameter("invalid_deadline_ms")
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 60_000:
        raise InvalidParameter("invalid_timeout_ms")
    if broker == "kis":
        if kis_expiry_timezone is None:
            raise InvalidParameter("kis_expiry_timezone_required")
        if type(kis_expiry_timezone) is not timezone:
            raise InvalidParameter("kis_expiry_timezone_must_be_datetime_timezone")
    elif kis_expiry_timezone is not None:
        raise InvalidParameter("kis_expiry_timezone_only_for_kis")
    return BrokerClient(
        _CONSTRUCT, broker, environment, credentials._pair, allow_network=allow_network,
        timeout_ms=timeout_ms, kis_expiry_timezone=kis_expiry_timezone, deadline_ms=deadline_ms,
        db_production_key_acknowledged=db_production_key_acknowledged,
        db_no_prior_token_acknowledged=db_no_prior_token_acknowledged, rate_limit=rate_limit,
        request_budget=request_budget,
    )
