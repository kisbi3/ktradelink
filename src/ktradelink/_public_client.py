"""Experimental market data and account reads (ADRs 0013, 0021-0023, 0034, 0038).

This module only composes the existing private pieces:

    request planner -> in-memory credential provider and token cache
    -> HttpsTransport token send -> save_example_token_response
    -> HttpsTransport quote send -> root status check -> native decoder -> typed model

Nothing is sent unless the caller created the client with
``allow_network=True`` and ``accept_unverified=True``. Account reads also need
``allow_account=True``. Each call sends at most one token request and at most
one data request, reported as stage ``quote``. Nothing is retried or
refreshed in the background. Errors carry static reasons only (see ``ktradelink.errors``).
"""

import json
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import getpid
from time import monotonic_ns, sleep
from typing import Any, Literal, cast, overload

from ktradelink import _https_transport as _transport
from ktradelink._account import (
    AccountPlan,
    AccountResult,
    decode_account,
    meritz_account_continuation,
    plan_account,
)
from ktradelink._bars import UNITS, BarPlan, decode_krx_bars, plan_bars
from ktradelink._credential_runtime import (
    CredentialError,
    CredentialFailure,
    CredentialIdentity,
    CredentialPair,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
    valid_client_name,
)
from ktradelink._daily_history import (
    DailyContinuation,
    RegularDailyPlan,
    plan_regular_daily,
    select_daily,
)
from ktradelink._error_codes import KIWOOM_REFUSALS, kiwoom_refusal_codes, refusal_detail
from ktradelink._extended_daily import (
    ExtendedDailyPlan,
    decode_extended_daily,
    extended_continuation,
    plan_extended_daily,
)
from ktradelink._https_transport import (
    HttpsTransport,
    build_quote_request,
    build_token_request,
)
from ktradelink._krx_markets import KRX_MARKETS, sent_code, takes_market
from ktradelink._markets import MarketPlan, decode_markets, markets_ready, plan_markets
from ktradelink._order import (
    MAX_AMOUNT,
    OrderLimits,
    OrderNotAccepted,
    OrderPlan,
    decode_receipt,
    dollars,
    names_an_order,
    order_id_known,
    order_limits,
    plan_order,
    whole_won,
)
from ktradelink._order_book_plan import (
    ORDER_BOOK_DEPTH,
    OrderBookRequestPlan,
    book_depth,
    decode_offline_order_book_response,
    plan_order_book_request,
)
from ktradelink._pacing import SharedRequestBudget
from ktradelink._quote_status import QuoteStatus, status_failure
from ktradelink._request_plan import (
    QuotePlanUnavailable,
    QuoteRequestPlan,
    _is_public_symbol,
    _symbol_evidenced_for,
    authentication_requirements,
    decode_offline_quote_response,
    plan_ticker_request,
)
from ktradelink._stream import Opening, QuoteStream
from ktradelink._stream_wire import (
    CHANNELS,
    MAX_STREAMS,
    MAX_SUBSCRIPTIONS,
    plan_stream,
    subscriptions,
)
from ktradelink._token_codec import TokenError, TokenFailure, save_example_token_response
from ktradelink._trades import decode_krx_trades
from ktradelink._transport_status import RequestFailure, ResponseReceipt, TransportFailure
from ktradelink._us_equity import (
    ANY_US,
    BOOK_DEPTH,
    FIND_VENUE,
    UsPlan,
    decode_us,
    is_us_symbol,
    plan_us,
    select_us_daily,
    us_continuation,
    us_documented,
    us_lookups,
    us_spelling_known,
)
from ktradelink._us_sources import unknown_symbol
from ktradelink._wanted import check_wanted, until
from ktradelink._wire_json import parse_wire_json
from ktradelink.errors import (
    AuthenticationError,
    BrokerRejected,
    BrokerUnavailable,
    ClientClosed,
    DeliveryState,
    IncompleteAccountData,
    IncompleteMarketData,
    InvalidParameter,
    InvalidSymbol,
    InvalidVenue,
    KTradeLinkError,
    NetworkDisabled,
    OrderOutcomeUnknown,
    PermissionDenied,
    RateLimitExceeded,
    ResponseSchemaError,
    TransportError,
    UnsupportedCapability,
)
from ktradelink.models import (
    Balance,
    Candle,
    Fill,
    Market,
    MinuteCandle,
    OpenOrder,
    OrderBook,
    OrderBookLevel,
    OrderReceipt,
    Position,
    TickCandle,
    Ticker,
    Trade,
)
from ktradelink.models._validation import US_VENUES
from ktradelink.models.candle import _session_anchor

KNOWN_BROKERS = ("kis", "kiwoom", "ls", "db", "toss", "meritz")
ENVIRONMENTS = ("live", "paper")
DOCUMENTED_CANDIDATE = "documented_candidate"
UNSUPPORTED = "unsupported"
# Library policy, not publisher evidence: a cached token with this little
# lifetime left is not reused, so it does not expire while a quote is in flight.
TOKEN_REUSE_MARGIN_MS = 60_000
_PROFILE_ALIAS = "public"
_SEOUL = timezone(timedelta(hours=9))
_SPEC_VENUES = ("KRX", "NXT", "BROKER_COMPOSITE", "NASDAQ", "NYSE", "AMEX", ANY_US)
_DECODER_DETAIL = re.compile(r"[A-Za-z0-9_.]{1,64}: [A-Za-z]{1,32}")


@dataclass(frozen=True, slots=True)
class _FetchTickerProfile(QuoteStatus):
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
        '{"return_code":0,"stk_cd":"005930","cur_prc":"-72000","trde_qty":"0",'
        '"open_pric":"-0","high_pric":"+72100","low_pric":"-71900"}',
        negative_preflight='{"return_code":0,"stk_cd":"005930","cur_prc":"0"}'),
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
        # A NUL in the code: refuse a build without ADR 0037.
        '{"rsp_cd":"00\\u0000","data":{"shrn_iscd":"005930","stck_prpr":72000,"acml_vol":0}}',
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
    "kis": QuoteStatus("rt_cd", "0"),
    "kiwoom": QuoteStatus("return_code", 0),
    "db": QuoteStatus("rsp_cd", "00000"),
    "toss": QuoteStatus(None, None),
    "meritz": QuoteStatus("rsp_cd", "0000"),
}
_FETCH_OHLCV = {"kiwoom": QuoteStatus("return_code", 0), "meritz": QuoteStatus("rsp_cd", "0000")}
# Both have the bars with later trades. Only Kiwoom has those of the regular session.
_DAILY_SESSIONS = {"kiwoom": ("regular", "extended"), "meritz": ("extended",)}
_ACCOUNT = {"kiwoom": QuoteStatus("return_code", 0)}
_ACCOUNT_READS = {
    **_ACCOUNT,
    "meritz": QuoteStatus("rsp_cd", "5766", also_ok=("0000", "5762", "5820", "5822")),
}
_ORDERS = {**_ACCOUNT, "meritz": QuoteStatus("rsp_cd", "0001")}
_METHODS: Mapping[str, Mapping[str, QuoteStatus]] = {
    "fetch_ticker": _FETCH_TICKER,
    "fetch_order_book": _FETCH_ORDER_BOOK,
    "fetch_ohlcv": _FETCH_OHLCV,
    "fetch_minute_ohlcv": _FETCH_OHLCV,
    "fetch_tick_ohlcv": {"kiwoom": _FETCH_OHLCV["kiwoom"]},
    "fetch_trades": _FETCH_OHLCV,
    "load_markets": {"toss": QuoteStatus(None, None), "kiwoom": QuoteStatus("return_code", 0)},
    "fetch_balance": _ACCOUNT_READS,
    "fetch_positions": _ACCOUNT_READS,
    "fetch_open_orders": _ACCOUNT_READS,
    "fetch_fills": _ACCOUNT_READS,
    "create_order": _ORDERS,
    "amend_order": _ORDERS,
    "cancel_order": _ORDERS,
}

_TRANSPORT_CLASSES: dict[TransportFailure, type[KTradeLinkError]] = {
    TransportFailure.UNAUTHORIZED: AuthenticationError,
    TransportFailure.FORBIDDEN: PermissionDenied,
    TransportFailure.LOCAL_LIMIT: RateLimitExceeded,
    TransportFailure.RATE_LIMITED: RateLimitExceeded,
    TransportFailure.SERVER: BrokerUnavailable,
    TransportFailure.TOKEN_REJECTED: AuthenticationError,
    TransportFailure.TOKEN_EXPIRED: AuthenticationError,
    TransportFailure.BROKER_LIMIT: RateLimitExceeded,
    TransportFailure.REFUSED: BrokerRejected,
    TransportFailure.WEB_PAGE: BrokerRejected,
    TransportFailure.CREDENTIALS: AuthenticationError,
    TransportFailure.ENVIRONMENT: AuthenticationError,
    TransportFailure.ADDRESS: PermissionDenied,
    TransportFailure.PERMISSION: PermissionDenied,
    TransportFailure.NOT_ENABLED: NetworkDisabled,
    TransportFailure.EVIDENCE_MISSING: UnsupportedCapability,
    # Only close() changes this client's credentials.
    TransportFailure.STALE_CREDENTIAL: ClientClosed,
    TransportFailure.GIVEN_UP: ClientClosed,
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
    One row per method and environment describes Korean venues. US tickers,
    order books, bars and trades (ADR 0042, 0043, 0047, 0050, 0053) have no row,
    nor have the reads of NXT and of both Korean markets combined (ADR 0052 to 0054).
    """
    if type(broker) is not str or broker not in KNOWN_BROKERS:
        raise InvalidParameter("unknown_broker")
    return tuple(_capability(broker, env, method) for method in _METHODS for env in ENVIRONMENTS)


class Credentials:
    """App key and secret, supplied explicitly by the caller.

    Only ``load_credentials()`` and ``open_broker()`` read key files, when called.
    Nothing is read from the environment or a keychain.
    ``repr``/``str`` are redacted and the object cannot be pickled or copied.
    Python memory stays introspectable: do not dump private attributes.

    ``meritz_client_name`` is the program name Meritz sees, such as
    ``my-app/1.0``. It is not secret, so never put personal data in it.
    Without it a generic Python name is sent.
    """

    __slots__ = ("_pair", "_declared")

    def __init__(self, app_key: str, app_secret: str, *,
                 meritz_mac_address: str | None = None,
                 meritz_client_name: str | None = None):
        if meritz_client_name is not None and not valid_client_name(meritz_client_name):
            raise InvalidParameter("invalid_meritz_client_name")
        try:
            pair = CredentialPair(app_key, app_secret, meritz_mac_address=meritz_mac_address,
                                  meritz_client_name=meritz_client_name)
        except CredentialError:
            pair = None
        if pair is None:  # raised outside the handler: no chained context
            raise InvalidParameter("invalid_credentials")
        self._pair = pair
        # (broker, environment) when load_credentials() read the keys, else None.
        self._declared: tuple[str, str] | None = None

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


def _check_read_request(broker: str, symbol: object, venue: object, params: object,
                        *, composite_book: bool = False) -> None:
    _check_symbol(symbol, broker)
    if composite_book:
        if type(venue) is not str or venue not in _SPEC_VENUES:
            raise InvalidVenue("unknown_venue")
        if venue != "BROKER_COMPOSITE":
            raise UnsupportedCapability("toss_requires_composite_book")
    else:
        _check_venue(venue)
    _check_params(params)


def _require_bound_response(request: _transport.WireRequest,
                            response: _transport.WireResponse) -> None:
    """Even a transport-attested response can belong to a different send."""
    if (type(response) is not _transport.WireResponse or response.request is not request
            or type(response.status) is not int or response.status != 200):
        stage = "token" if request.purpose == "token" else "quote"
        raise ResponseSchemaError(f"{stage}_response_unbound",
                                  delivery=DeliveryState.RESPONSE_RECEIVED, stage=stage)


def _from_transport(error: _transport.TransportError, stage: str,
                    request: _transport.WireRequest | None = None) -> RequestFailure:
    if request is not None and error.unauthorized and not error.rejects(request):
        return RequestFailure(ResponseSchemaError, "quote_response_unbound",
                              "quote", DeliveryState.UNKNOWN)
    cls = _TRANSPORT_CLASSES.get(error.kind, TransportError)
    return RequestFailure(cls, error.kind.value, stage, error.delivery, error.detail)


# Reasons that only a non-zero Kiwoom ``return_code`` produces: a clear refusal.
_ORDER_REFUSED = KIWOOM_REFUSALS | {"quote_status_not_success"}


def _order_failure(error: KTradeLinkError, broker: str) -> RequestFailure:
    """Outcome of one order send. Anything unproven stays unknown, including HTTP errors.

    Meritz answers every error with HTTP 500, also ones that prove nothing. Only
    its published warning says that an order was not accepted.
    """
    refused = {"order_held_by_warning"} if broker == "meritz" else _ORDER_REFUSED
    if error.delivery is DeliveryState.NOT_SENT:
        return RequestFailure(type(error), error.reason, "order", DeliveryState.NOT_SENT)
    if error.delivery is DeliveryState.RESPONSE_RECEIVED and error.reason in refused:
        reason = "order_refused_by_broker" if error.reason == "quote_status_not_success" else error.reason
        return RequestFailure(type(error), reason, "order", error.delivery, error.detail)
    return RequestFailure(OrderOutcomeUnknown, error.reason, "order", error.delivery, error.detail)


def _from_credential(error: CredentialError, stage: str) -> RequestFailure:
    if error.kind in (CredentialFailure.MISSING, CredentialFailure.STALE):
        return RequestFailure(ClientClosed, "client_closed", stage)
    return RequestFailure(TransportError, error.kind.value, stage)


def _from_token(error: TokenError) -> RequestFailure:
    received = DeliveryState.RESPONSE_RECEIVED
    if error.kind is TokenFailure.BROKER_REJECTED and error.decision is not None:
        return RequestFailure(error.decision.error_cls, error.decision.reason, "token", received,
                              error.detail)
    if error.kind is TokenFailure.STALE_CREDENTIAL:
        return RequestFailure(ClientClosed, "client_closed", "token", received)
    classes: dict[TokenFailure, type[KTradeLinkError]] = {
        TokenFailure.EVIDENCE_MISSING: InvalidParameter,
        TokenFailure.UNACKNOWLEDGED: UnsupportedCapability,
        TokenFailure.SUPERSEDED: TransportError,
    }
    return RequestFailure(classes.get(error.kind, ResponseSchemaError),
                           error.kind.value, "token", received, error.detail)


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
        if broker == "kiwoom":
            if ticker.open is not None or ticker.high != 72100 or ticker.low != 71900:
                return False
            # Refuse an older build that dropped this volume (ADR 0033).
            root = json.loads(profile.preflight) | {"trde_qty": "4294967295"}
            probe = decode_ticker_candidate(broker, "005930", "KRX", json.dumps(root))
            if type(probe) is not Ticker or probe != replace(ticker, volume=4_294_967_295):
                return False
    except Exception:
        return False
    if profile.negative_preflight is not None:
        # Probe missing status (ADR 0018) or a zero Kiwoom last price (ADR 0031).
        try:
            decode_ticker_candidate(broker, "005930", "KRX", profile.negative_preflight)
        except ValueError as error:
            return broker != "kiwoom" or str(error) == "cur_prc: InvalidPrice"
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
        last_price, last_size = "askp9", "askp_rsqn9"
    elif broker == "db":
        root = {"rsp_cd": "00000", "Out": levels}
        for rank in range(1, book_depth(broker) + 1):
            levels[f"Askp{rank}"] = str(100 + rank)
            levels[f"Bidp{rank}"] = str(100 - rank)
            levels[f"AskpRsqn{rank}"] = str(rank)
            levels[f"BidpRsqn{rank}"] = str(rank - 1)
        last_price, last_size = "Askp4", "AskpRsqn4"
    elif broker == "kiwoom":
        levels["return_code"] = 0
        root = levels
        for rank in range(1, ORDER_BOOK_DEPTH + 1):
            part = "fpr" if rank == 1 else f"{rank}th_pre"
            levels[f"sel_{part}_bid"] = f"+{100 + rank}"
            levels[f"buy_{part}_bid"] = f"-{100 - rank}"
            levels[f"sel_{part}_req"] = str(rank)
            levels[f"buy_{part}_req"] = str(rank - 1)
        last_price, last_size = "sel_9th_pre_bid", "sel_9th_pre_req"
    elif broker == "meritz":
        root = {"rsp_cd": "00\0", "data": levels}  # Refuse a build without ADR 0037.
        levels["shrn_iscd"] = "005930"
        for rank in range(1, ORDER_BOOK_DEPTH + 1):
            suffix = "" if rank == 1 else str(rank)
            levels[f"askp{suffix}"] = 100 + rank
            levels[f"bidp{suffix}"] = 100 - rank
            levels[f"askp_rsqn{rank}"] = rank
            levels[f"bidp_rsqn{rank}"] = rank - 1
        last_price, last_size = "askp9", "askp_rsqn9"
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
    # A valid empty suffix must shorten only the affected side. A gap on
    # the other side must still fail beyond the output cap.
    price, size = {
        "kis": ("bidp{}", "bidp_rsqn{}"), "db": ("Bidp{}", "BidpRsqn{}"),
        "kiwoom": ("buy_{}th_pre_bid", "buy_{}th_pre_req"), "meritz": ("bidp{}", "bidp_rsqn{}"),
    }[broker]
    zero = 0 if broker == "meritz" else "0"
    for rank in range(2, book_depth(broker) + 1):
        levels[price.format(rank)] = levels[size.format(rank)] = zero
    try:
        thin = decode_order_book_candidate(broker, "005930", "KRX", json.dumps(root), limit=2)
        if type(thin) is not OrderBook or thin != OrderBook(
            "005930", "KRX", broker, expected.bids[:1], expected.asks,
        ):
            return False
    except Exception:
        return False
    levels[last_price] = levels[last_size] = zero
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
        if str(error) != "stk_cd: AmbiguousSymbol":
            return False
    except Exception:
        return False
    else:
        return False
    # Refuse an older build that rejected a page with this volume (ADR 0033).
    row["trde_qty"] = "4294967295"
    try:
        result = decode("005930", "KRX", "adjusted", json.dumps(root))
    except Exception:
        return False
    return type(result) is tuple and result == (replace(expected, volume=4_294_967_295),)


_CONSTRUCT = object()
_Result = (Ticker | OrderBook | tuple[Candle, ...] | tuple[MinuteCandle, ...] | tuple[TickCandle, ...]
           | tuple[Trade, ...]
           | tuple[Market, ...] | AccountResult | OrderReceipt)


class BrokerClient:
    """One broker, one environment, one set of credentials. Use ``connect()``.

    Experimental: the capability is ``documented_candidate`` only. Thread
    safe within one process. Not coordinated across processes: two clients or
    processes using the same app key can invalidate each other's tokens.
    """

    __slots__ = ("_broker", "_environment", "_identity", "_provider", "_cache",
                 "_transport", "_deadline_ms", "_network", "_account", "_orders", "_order_limits",
                 "_kis_tz", "_db_prod_ack", "_db_no_prior_ack",
                 "_token_owner_pid", "_token_lock", "_state_lock", "_clearing", "_cleared", "_decoder_ready",
                 "_book_decoder_ready", "_daily_decoder_ready", "_market_cache", "_market_lock",
                 "_us_listings", "_streams")

    def __init__(self, key: object, broker: str, environment: str, pair: CredentialPair,
                 *, allow_network: bool, timeout_ms: int,
                 kis_expiry_timezone: timezone | None, deadline_ms: int | None = None,
                 db_production_key_acknowledged: bool = False,
                 db_no_prior_token_acknowledged: bool = False, rate_limit: bool = False,
                 request_budget: SharedRequestBudget | None = None, allow_account: bool = False,
                 allow_orders: bool = False, order_limits: OrderLimits | None = None):
        if key is not _CONSTRUCT:
            raise TypeError("create clients with ktradelink.connect()")
        self._broker = broker
        self._environment = environment
        self._identity = CredentialIdentity(broker, environment, _PROFILE_ALIAS)
        self._init_stores()
        self._provider.put(self._identity, pair)
        self._transport = HttpsTransport(network_enabled=allow_network, timeout_ms=timeout_ms,
                                         rate_limit=rate_limit, request_budget=request_budget)
        self._deadline_ms = deadline_ms
        self._network = allow_network
        self._account = allow_account
        self._orders = allow_orders
        self._order_limits = order_limits or OrderLimits()
        self._kis_tz = kis_expiry_timezone
        self._db_prod_ack = db_production_key_acknowledged
        self._db_no_prior_ack = db_no_prior_token_acknowledged
        self._token_owner_pid = getpid()
        self._token_lock = threading.Lock()
        self._clearing = False
        self._cleared = False
        self._decoder_ready = False
        self._book_decoder_ready = False
        self._daily_decoder_ready = False
        self._market_lock = threading.Lock()

    def _init_stores(self) -> None:
        # One reentrant lock per client. A nested close can enter through
        # any of the three stores without reversing the acquisition order.
        self._provider = InMemoryCredentialProvider()
        self._state_lock = self._provider._lock
        self._cache = InMemoryTokenCache(bound_elapsed=True, client_provider=self._provider)
        self._market_cache: dict[str, tuple[int, tuple[Market, ...]]] = {}
        self._us_listings: dict[str, tuple[int, str, str]] = {}
        self._streams: list[QuoteStream | None] = []  # None: one is being opened.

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
        return self._provider.retired or self._token_owner_pid != getpid()

    @property
    def capabilities(self) -> tuple[Capability, ...]:
        return tuple(_capability(self._broker, self._environment, method) for method in _METHODS)

    def __repr__(self) -> str:
        network = "enabled" if self._network else "disabled"
        state = ", closed" if self.closed else ""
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
        Waits up to five seconds for the thread of each open stream.
        """
        streams = self._stop_streams()
        try:
            for stream in streams:
                stream.close()  # ``stream.closed`` tells whether it has ended.
        finally:
            self._close_now()

    def _stop_streams(self) -> list[QuoteStream]:
        """Refuse new work and ask the open streams to end. Does not wait."""
        self._provider.retire()
        if self._token_owner_pid != getpid():
            return []
        with self._state_lock:
            streams = [stream for stream in self._streams if stream is not None]
        for stream in streams:
            stream.request_stop()
        return streams

    def _close_now(self) -> None:
        """The part of ``close()`` that does not wait."""
        self._stop_streams()
        if self._token_owner_pid != getpid():
            # A fork can copy locks held by vanished threads. Detach this
            # child's private copies without entering any inherited locks.
            if not self._cleared:
                self._init_stores()
                self._provider.retire()
                self._cleared = True
            return
        with self._state_lock:
            if self._cleared or self._clearing:
                return
            try:
                self._clearing = True
                self._market_cache = {}
                self._us_listings = {}
                try:
                    self._provider.clear(self._identity)
                finally:
                    self._cache.revoke(self._provider, self._identity)
                self._cleared = True
            finally:
                self._clearing = False

    def _deadline(self) -> int | None:
        if self._deadline_ms is None:
            return None
        return _transport._elapsed_ns() + self._deadline_ms * 1_000_000

    @staticmethod
    def _check_deadline(end: int | None, stage: str, delivery: DeliveryState) -> None:
        if end is not None and _transport._elapsed_ns() >= end:
            raise TransportError("deadline_exceeded", stage=stage, delivery=delivery)

    def load_markets(self, *, market: str, reload: bool = False) -> tuple[Market, ...]:
        """Toss (live) or Kiwoom listings for one explicit board. Cached for 24 hours.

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
            if self.closed:
                raise ClientClosed("client_closed")
            cached = self._market_cache.get(market)
            if not reload and cached is not None and monotonic_ns() < cached[0]:
                self._require_open()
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
                cache = self._market_cache
                if not self.closed:
                    cache[market] = (monotonic_ns() + 86_400_000_000_000, rows)
                if self.closed:
                    cache.pop(market, None)
                    raise ClientClosed("client_closed", stage="quote",
                                       delivery=DeliveryState.RESPONSE_RECEIVED)
            return rows
        finally:
            self._market_lock.release()

    def fetch_ticker(self, symbol: str, *, venue: str = "KRX",
                     params: Mapping[str, object] | None = None) -> Ticker:
        """Current quote for one six-character Korean stock code, as a ``Ticker``.

        At Kiwoom and Meritz ``venue`` is ``"KRX"``, ``"NXT"`` or
        ``"BROKER_COMPOSITE"``, which is both markets combined by the broker.

        US shares are read in dollars: ``fetch_ticker("NVDA", venue="US")``.
        The first call for a symbol then finds its exchange with up to three
        more requests and remembers it for 24 hours. ``BRK.B`` works on Kiwoom,
        Meritz and KIS. LS, DB and Toss take plain tickers only.
        ``"NASDAQ"``, ``"NYSE"`` and ``"AMEX"`` send symbol and exchange as given.
        US reads were checked with a server at Kiwoom and Meritz only.

        Sends at most one token request (only when no reusable token is
        cached) and one quote request. Never retries. ``params`` must be
        ``None`` or empty. ``retrieved_at``/``timestamp`` are ``None``.
        """
        if type(venue) is str and (venue == ANY_US or venue in US_VENUES):
            return cast(Ticker, self._us_quote("fetch_ticker", symbol, venue, params))
        end = self._deadline()
        _check_read_request(self._broker, symbol, "KRX" if takes_market(self._broker, venue) else venue, params)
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
        """Experimental KIS/Kiwoom/DB/Meritz book, best level first on each side.

        Kiwoom and Meritz also take ``venue="NXT"`` and ``"BROKER_COMPOSITE"``,
        which is both markets combined by the broker.

        Toss requires explicit venue="BROKER_COMPOSITE" and reports variable
        depth. Validate the full source before capping each side. No retries.
        US books take ``venue="US"`` or an exchange. KIS has none on paper.
        """
        if type(venue) is str and (venue == ANY_US or venue in US_VENUES):
            if limit is not None and (type(limit) is not int or not 1 <= limit <= BOOK_DEPTH):
                raise InvalidParameter("order_book_limit_out_of_range")
            return cast(OrderBook, self._us_quote("fetch_order_book", symbol, venue, params,
                                                  limit=limit))
        end = self._deadline()
        _check_read_request(self._broker, symbol, "KRX" if takes_market(self._broker, venue) else venue,
                            params, composite_book=self._broker == "toss")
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
        """Experimental Kiwoom or Meritz adjusted Korean daily candles, oldest first.

        ``session="extended"`` includes trades after the regular session and works
        the same at both, at Meritz for at most one year per call. The default
        ``session="regular"`` leaves them out and exists only at Kiwoom.
        With ``session="extended"``, ``venue`` is ``"KRX"``, ``"NXT"`` or
        ``"BROKER_COMPOSITE"``, which is both markets combined by the broker.
        A share can lack days on NXT, so missing NXT days are not an error.
        Supply both UTC millisecond bounds [since, until) and adjustment="adjusted".
        A label is Seoul midnight. The last label is the adjustment base date.
        Skip known KRX closures in 2020–2027. A window containing no
        required labels returns () without any network access. One page
        must prove the earliest requested bars or raise IncompleteMarketData.
        Dates outside the snapshot remain required, including weekends.

        Every broker reads US shares with ``venue="US"`` or an exchange.
        Labels are then New York midnight, only ``session="extended"`` is
        accepted, and missing days are not detected: there is no US calendar.
        """
        if type(venue) is str and (venue == ANY_US or venue in US_VENUES):
            if (timeframe, adjustment, session) != (
                    "1d", "adjusted", "extended"):
                raise UnsupportedCapability("daily_route_not_enabled")
            return cast(tuple[Candle, ...], self._us_quote(
                "fetch_ohlcv", symbol, venue, params, limit=limit, since_ms=since, until_ms=until))
        end = self._deadline()
        chosen = (self._broker in _DAILY_SESSIONS and type(session) is str and session == "extended"
                  and type(venue) is str and venue in KRX_MARKETS)
        _check_read_request(self._broker, symbol, "KRX" if chosen else venue, params)
        if any(type(value) is not str for value in (timeframe, adjustment, session)):
            raise InvalidParameter("invalid_daily_options")
        if (session not in _DAILY_SESSIONS.get(self._broker, ())
                or (timeframe, adjustment) != ("1d", "adjusted")):
            raise UnsupportedCapability("daily_route_not_enabled")
        try:
            plan: RegularDailyPlan | ExtendedDailyPlan | None
            if session == "extended":
                plan = plan_extended_daily(
                    self._broker, symbol, venue=venue, environment=self._environment,
                    since_ms=since, until_ms=until, limit=limit,
                )
            else:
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
        if plan is None:
            self._require_open()
            return ()
        self._require_network()
        if type(plan) is RegularDailyPlan and not self._daily_decoder_ready:
            if not _daily_decoder_preflight():
                raise UnsupportedCapability("native_decoder_unavailable")
            self._daily_decoder_ready = True
        self._ensure_token(plan, end)
        return self._fetch_quote(plan, end)

    def fetch_minute_ohlcv(
        self, symbol: str, minutes: int = 1, *, until_date: str | None = None,
        limit: int | None = None, venue: str = "KRX",
    ) -> tuple[MinuteCandle, ...]:
        """The newest page of minute bars at Kiwoom or Meritz, oldest first.

        ``venue`` is ``"KRX"``, ``"NXT"``, ``"BROKER_COMPOSITE"`` (both combined by the
        broker), ``"US"`` or a US exchange. A share that is not on NXT gives ``()`` there,
        but so can a wrong code. ``minutes`` is 1, 3, 5, 10,
        15, 30, 45 or 60; Meritz has no 45. ``limit`` keeps only the newest bars of the
        page, which has 900 (KRX) or 100 (US) at Kiwoom and 40 at Meritz. Nothing
        promises that the page reaches back to a given time.

        ``until_date`` (``YYYY-MM-DD``, on the exchange's calendar) moves a Kiwoom page
        back so that it ends on that day. Meritz has no such option. See ``MinuteCandle``
        for gaps, extended hours and unfinished bars.
        """
        return cast(tuple[MinuteCandle, ...], self._bars(
            "fetch_minute_ohlcv", symbol, minutes, until_date, limit, venue))

    def fetch_tick_ohlcv(
        self, symbol: str, ticks: int = 1, *, limit: int | None = None, venue: str = "KRX",
    ) -> tuple[TickCandle, ...]:
        """The newest page of tick bars, oldest first. Only Kiwoom has them.

        One bar holds ``ticks`` trades: 1, 3, 5, 10 or 30. ``venue`` and ``limit`` are
        those of ``fetch_minute_ohlcv``. See ``TickCandle`` for times and unfinished bars.
        ``fetch_trades`` lists single trades at both brokers.
        """
        return cast(tuple[TickCandle, ...], self._bars(
            "fetch_tick_ohlcv", symbol, ticks, None, limit, venue))

    def fetch_trades(self, symbol: str, *, limit: int | None = None,
                     venue: str = "KRX") -> tuple[Trade, ...]:
        """The newest trades of one share at Kiwoom or Meritz, oldest first.

        One page has 100 (Korea) or 50 (US) trades at Kiwoom and 40 at Meritz, which can be
        a few seconds of a busy share. ``limit`` keeps only the newest of them. ``venue`` is
        that of ``fetch_minute_ohlcv``. See ``Trade`` for what the brokers send.
        """
        return cast(tuple[Trade, ...], self._bars("fetch_trades", symbol, None, None, limit, venue))

    def _bars(self, method: str, symbol: str, size: int | None, until_date: str | None,
              limit: int | None, venue: str) -> object:
        if type(venue) is str and (venue == ANY_US or venue in US_VENUES):
            return self._us_quote(method, symbol, venue, None, limit=limit, size=size,
                                  until_date=until_date)
        end = self._deadline()
        unit = UNITS[method]
        enabled = self._broker in _METHODS[method]
        market = enabled and type(venue) is str and venue in KRX_MARKETS
        _check_read_request(self._broker, symbol, "KRX" if market else venue, None)
        if not enabled:
            raise UnsupportedCapability(f"{unit}_route_not_enabled")
        try:
            plan = plan_bars(self._broker, self._environment, unit, symbol, size,
                             until_date=until_date, limit=limit, venue=venue)
        except QuotePlanUnavailable:
            plan = None
        if plan is None:
            raise InvalidParameter(f"invalid_{unit}_options")
        self._require_network()
        self._ensure_token(plan, end)
        return self._fetch_quote(plan, end)

    def _us_quote(self, method: str, symbol: object, venue: str, params: object,
                  **window: Any) -> object:
        end = self._deadline()
        if not us_documented(self._broker, self._environment, method):
            raise UnsupportedCapability(f"{UNITS[method]}_route_not_enabled" if method in UNITS
                                        else "venue_not_supported")
        if not is_us_symbol(symbol):
            raise InvalidSymbol("invalid_us_symbol")
        _check_params(params)
        asked = cast(str, symbol)
        if not us_spelling_known(self._broker, asked, venue):
            raise InvalidSymbol("us_symbol_spelling_unverified")
        try:
            # With "US" the exchange is not known yet. Any one checks the arguments.
            plan = plan_us(self._broker, self._environment, method, asked,
                           "NASDAQ" if venue == ANY_US else venue, **window)
        except QuotePlanUnavailable:
            invalid = True
        else:
            invalid = False
        if invalid:
            raise InvalidParameter(f"invalid_{UNITS[method]}_options" if method in UNITS
                                   else "invalid_daily_interval_or_limit")
        if plan is None:
            self._require_open()
            return ()
        self._require_network()
        # Toss takes no exchange, so a named one is compared with its stock lookup.
        if venue == ANY_US or self._broker == "toss":
            sent, exchange, looked_up = self._us_listing(asked, end)
            if venue not in (ANY_US, exchange):
                raise InvalidSymbol("us_symbol_not_found", stage="quote",
                                    delivery=DeliveryState.RESPONSE_RECEIVED if looked_up
                                    else DeliveryState.NOT_SENT)
            plan = cast(UsPlan, plan_us(self._broker, self._environment, method, sent, exchange,
                                        **window))
            if looked_up:  # A repeated call keeps the usual local_rate_limit answer.
                self._wait_turn(plan, end)
        self._ensure_token(plan, end)
        result = cast(object, self._fetch_quote(plan, end))
        if plan.symbol == asked:
            return result
        if isinstance(result, tuple):
            return tuple(replace(bar, symbol=asked) for bar in cast(tuple[Candle | MinuteCandle | TickCandle | Trade, ...], result))
        return replace(cast(Ticker | OrderBook, result), symbol=asked)

    def _us_listing(self, asked: str, end: int | None) -> tuple[str, str, bool]:
        """The broker's symbol and exchange, and whether a request was needed for them."""
        with self._state_lock:
            expires, *known = self._us_listings.get(asked, (0,))
        looked_up = monotonic_ns() >= expires
        sent, exchange = self._find_us_listing(asked, end) if looked_up else known
        return cast(str, sent), cast(str, exchange), looked_up

    def _find_us_listing(self, asked: str, end: int | None) -> tuple[str, str]:
        """The broker's own symbol and exchange. Kept for 24 hours.

        Only an answer without this symbol leads to the next request. A refusal, a
        limit or an answer that is not understood ends the search.
        """
        for index, (symbol, venue) in enumerate(us_lookups(self._broker, asked)):
            plan = cast(UsPlan, plan_us(self._broker, self._environment, FIND_VENUE, symbol, venue))
            if index:
                self._wait_turn(plan, end)
            self._ensure_token(plan, end)
            found = cast(str, self._fetch_quote(plan, end))
            if found:
                with self._state_lock:
                    if not self.closed:
                        self._us_listings[asked] = (
                            monotonic_ns() + 86_400_000_000_000, symbol, found)
                return symbol, found
        raise InvalidSymbol("us_symbol_not_found", stage="quote",
                            delivery=DeliveryState.RESPONSE_RECEIVED)

    def _wait_turn(self, plan: QuoteRequestPlan | UsPlan | OrderPlan, end: int | None) -> None:
        """Space the requests of one call. A slot still taken is refused by the next check."""
        stage = "order" if type(plan) is OrderPlan else "quote"
        stop = monotonic_ns() + 2_000_000_000
        while not self._transport.allows(plan, "quote") and monotonic_ns() < stop:
            self._require_open()
            check_wanted()
            self._check_deadline(end, stage, DeliveryState.NOT_SENT)
            sleep(0.01)

    def stream(self, symbols: list[str] | tuple[str, ...], *,
               channels: tuple[str, ...] = CHANNELS, venue: str = "KRX",
               buffer: int = 10_000) -> QuoteStream:
        """Trades and ten-level order books as they happen, at Kiwoom and Meritz (ADR 0051).

            with broker.stream(["005930", "000660"]) as stream:
                for event in stream:
                    ...

        An event is a ``StreamTrade``, ``StreamBook`` or ``StreamGap``. ``channels`` is
        ``("trades",)``, ``("order_book",)`` or both. ``venue="US"`` finds the exchange of
        each share, as in ``fetch_ticker``. ``"NXT"`` and ``"BROKER_COMPOSITE"`` (KRX and NXT) work
        too, at Meritz for trades only (ADR 0055). The selection of a stream cannot be changed.

        First sends one ordinary quote request per share, because Meritz accepts a
        subscription for a share that does not exist. ``venue="US"`` uses its lookup for that.
        Kiwoom gets one of them every 1.2 seconds.

        Kiwoom keeps **one connection per account**: a second one, also of another
        program, ends the first. Meritz allows two, with 20 subscriptions each. A US share
        needs three there for trades and one for the book, a Korean one needs one each.

        A lost connection is made again up to three times and always shows as a
        ``StreamGap``. ``buffer`` events wait for a slow reader, then the oldest are dropped.
        """
        return self._open_stream(Opening(), symbols, channels, venue, buffer)

    def _open_stream(self, opening: Opening, symbols: list[str] | tuple[str, ...],
                     channels: tuple[str, ...], venue: str, buffer: int) -> QuoteStream:
        if type(symbols) is list:
            symbols = tuple(symbols)  # The caller may change the list while requests are sent.
        us = type(venue) is str and (venue == ANY_US or venue in US_VENUES)
        if not us and (type(venue) is not str or venue not in KRX_MARKETS):
            raise InvalidVenue("venue_not_supported")
        if (type(symbols) is not tuple or not symbols
                or any(type(symbol) is not str for symbol in symbols)
                or len(set(symbols)) != len(symbols)
                or type(channels) is not tuple or not channels
                or any(type(channel) is not str or channel not in CHANNELS for channel in channels)
                or len(set(channels)) != len(channels)
                or type(buffer) is not int or not 1 <= buffer <= 1_000_000):
            raise InvalidParameter("invalid_stream_options")
        if self._broker not in MAX_STREAMS:
            raise UnsupportedCapability("stream_not_enabled")
        for symbol in symbols:
            if us and not is_us_symbol(symbol):
                raise InvalidSymbol("invalid_us_symbol")
            if not us:
                _check_read_request(self._broker, symbol, "KRX", None)
        needed = subscriptions(self._broker, venue, channels)
        if not needed:
            raise UnsupportedCapability("stream_channel_not_enabled")
        if len(symbols) * needed > MAX_SUBSCRIPTIONS[self._broker]:
            raise InvalidParameter("too_many_stream_subscriptions")
        self._require_network()
        with self._state_lock:
            if len(self._streams) >= MAX_STREAMS[self._broker]:
                raise InvalidParameter("stream_already_open")
            self._streams.append(None)
        stream = None
        try:
            found = []
            with until(opening.cancelled):
                for index, symbol in enumerate(symbols):
                    if index and self._broker == "kiwoom":
                        self._rest(1.2)  # The paper server refused six checks at the usual spacing.
                    check_wanted()
                    found.append(self._stream_listing(symbol, venue))
                check_wanted()
            listings = tuple(found)
            if len({listing[1:] for listing in listings}) != len(listings):
                raise InvalidParameter("invalid_stream_options")  # Two spellings of one share.
            stream = QuoteStream(plan_stream(self._broker, self._environment, listings, channels),
                                 self._stream_token, buffer=buffer, on_end=self._forget_stream)
        finally:
            with self._state_lock:
                self._streams.remove(None)
                if stream is not None:
                    self._streams.append(stream)
        opening.attach(stream)
        stream._start()
        if self.closed:  # The client was closed while the stream was being opened.
            stream.close()
            self._require_open()
        return stream

    def _rest(self, seconds: float) -> None:
        stop = monotonic_ns() + int(seconds * 1_000_000_000)
        while monotonic_ns() < stop:
            self._require_open()
            check_wanted()
            sleep(0.01)

    def _stream_listing(self, symbol: str, venue: str) -> tuple[str, str, str]:
        """The caller's symbol, the broker's symbol and the exchange, once the broker knows the share."""
        # KRX, US quotes and US lookups can have separate spacing.
        if venue == ANY_US:
            sent, exchange = us_lookups(self._broker, symbol)[0]
            self._wait_turn(cast(UsPlan, plan_us(
                self._broker, self._environment, FIND_VENUE, sent, exchange)), None)
            sent, exchange, _ = self._us_listing(symbol, self._deadline())
            return symbol, sent, exchange
        self._wait_turn(self._any_quote_plan() if venue in KRX_MARKETS else cast(UsPlan, plan_us(
            self._broker, self._environment, "fetch_ticker", symbol, venue)), None)
        self.fetch_ticker(symbol, venue=venue)
        return symbol, sent_code(self._broker, symbol, venue) if venue in KRX_MARKETS else symbol, venue

    def _any_quote_plan(self) -> QuoteRequestPlan:
        """Pacing and sign-in depend on the broker only."""
        return plan_ticker_request(self._broker, "005930", venue="KRX", environment=self._environment)

    def _stream_token(self) -> str:
        """The usual token, renewed once if it has run out."""
        self._require_network()
        if not self._reusable_token():
            plan = self._any_quote_plan()
            self._wait_turn(plan, None)
            self._ensure_token(plan, self._deadline())
        lease = None
        try:
            lease = self._cache.get(self._provider, self._identity, now_ms=_now_ms("token"),
                                    min_remaining_ms=TOKEN_REUSE_MARGIN_MS)
        except CredentialError:
            pass
        if lease is None:
            raise AuthenticationError("token_invalid_before_send", stage="stream")
        return lease.access_token

    def _forget_stream(self, stream: QuoteStream) -> None:
        with self._state_lock:
            if stream in self._streams:
                self._streams.remove(stream)

    def _account_plan(self, method: str, symbol: object = None,
                      venue: object = "KRX") -> AccountPlan:
        if _capability(self._broker, self._environment, method).state != DOCUMENTED_CANDIDATE:
            raise UnsupportedCapability("account_route_not_enabled")
        if not self._account:
            raise UnsupportedCapability("account_access_not_enabled")
        if venue == ANY_US:
            if self._broker != "meritz":
                self._require_us_account()
            if symbol is not None:
                raise InvalidParameter("us_account_read_takes_no_symbol")
        else:
            _check_venue(venue)
        if symbol is not None:
            _check_symbol(symbol, self._broker)
        self._require_network()
        day = None
        if self._broker == "meritz" and venue == "KRX" and method in ("fetch_open_orders", "fetch_fills"):
            day = datetime.fromtimestamp(_now_ms("quote") / 1000, _SEOUL).strftime("%Y%m%d")
        return plan_account(self._broker, self._environment, method, cast(str | None, symbol),
                            venue=cast(str, venue), day=day)

    def _require_us_account(self) -> None:
        if self._broker != "kiwoom":
            raise UnsupportedCapability("venue_not_supported")
        if self._environment != "paper":
            raise UnsupportedCapability("us_account_and_orders_paper_only")

    def fetch_balance(self, *, venue: str = "KRX") -> Balance:
        """Cash of the Kiwoom or Meritz account that issued the key.

        Requires ``allow_account=True``. Sends at most one token request and
        one account request. Never retries. ``venue="US"`` reads the dollars of
        a Meritz account or a Kiwoom paper account.
        """
        end = self._deadline()
        plan = self._account_plan("fetch_balance", venue=venue)
        self._ensure_token(plan, end)
        return cast(Balance, self._fetch_quote(plan, end))

    def fetch_positions(self, *, venue: str = "KRX") -> tuple[Position, ...]:
        """Holdings of the Kiwoom or Meritz account that issued the key.

        Same conditions as ``fetch_balance``. An empty account gives ``()``.
        Raises ``IncompleteAccountData`` when the broker indicates more pages
        and never returns part of the holdings. Meritz also lists overseas
        shares. Those rows are left out, because their prices are not in KRW.
        ``venue="US"`` reads the shares priced in dollars of a Meritz account or
        a Kiwoom paper account.
        """
        end = self._deadline()
        plan = self._account_plan("fetch_positions", venue=venue)
        self._ensure_token(plan, end)
        return cast(tuple[Position, ...], self._fetch_quote(plan, end))

    def fetch_open_orders(self, symbol: str | None = None, *,
                          venue: str = "KRX") -> tuple[OpenOrder, ...]:
        """KRX orders of the account that are not completely filled. Meritz: today's, in Korea.

        Same conditions as ``fetch_positions``. Pass a symbol to narrow it.
        ``venue="US"`` takes no symbol and lists the orders of the broker's
        current day. Kiwoom does not say when that day ends.
        """
        end = self._deadline()
        plan = self._account_plan("fetch_open_orders", symbol, venue)
        self._ensure_token(plan, end)
        return cast(tuple[OpenOrder, ...], self._fetch_quote(plan, end))

    def fetch_fills(self, symbol: str | None = None, *,
                    venue: str = "KRX") -> tuple[Fill, ...]:
        """KRX fills of the account, in the broker's order. Meritz: one row per order, today's.

        Same conditions as ``fetch_open_orders``. The publisher does not
        state which period the list covers. ``venue="US"`` takes no symbol.
        """
        end = self._deadline()
        plan = self._account_plan("fetch_fills", symbol, venue)
        self._ensure_token(plan, end)
        return cast(tuple[Fill, ...], self._fetch_quote(plan, end))

    def create_order(
        self, symbol: str, side: Literal["buy", "sell"], quantity: int, *,
        order_type: Literal["limit", "market"], price: int | Decimal | None = None,
        venue: str = "KRX",
    ) -> OrderReceipt:
        """Send one KRX cash order to the Kiwoom or Meritz account that issued the key.

        Requires ``allow_orders=True``, and ``allow_live_orders=True`` for a live
        account, where it trades with real money. ``price`` is in whole won: required
        for a limit order, refused for a market order. A receipt means
        accepted, not filled.

        The order is written at most once and never repeated. If the answer
        does not prove acceptance or refusal, ``OrderOutcomeUnknown`` is
        raised: check ``fetch_open_orders`` and ``fetch_fills`` before
        sending anything again. Interrupting the call leaves the same doubt.

        ``venue="US"`` or a named US exchange sends a limit order in dollars,
        with up to four decimals, to a Kiwoom paper or Meritz live account. ``"US"``
        may first ask for the exchange. If that fails, no order was sent.

        Meritz has no paper server and takes limit orders only here. It answers
        every error with HTTP 500, so a refusal there is ``OrderOutcomeUnknown``
        with the broker's code in ``detail``.
        """
        if type(side) is not str or side not in ("buy", "sell"):
            raise InvalidParameter("invalid_order_side")
        if type(order_type) is not str or order_type not in ("limit", "market"):
            raise InvalidParameter("explicit_order_type_required")
        if order_type == "market" and price is not None:
            raise InvalidParameter("unexpected_order_price")
        return self._send_order("create_order", side, symbol, quantity, price, order_type, None, venue)

    def amend_order(self, order_id: str, symbol: str, quantity: int | None = None, *,
                    price: int | Decimal, venue: str = "KRX") -> OrderReceipt:
        """Change ``quantity`` shares of one open order to a new limit price.

        Same send rules as ``create_order``. The receipt carries a new
        ``order_id``. Use that number for the next instruction.
        KRX needs ``quantity``. A US order refuses it and changes all that is left.
        At Meritz that first reads the open US orders, for the count and the date.
        """
        return self._send_order("amend_order", "amend", symbol, quantity, price, None, order_id, venue)

    def cancel_order(self, order_id: str, symbol: str, quantity: int | None = None, *,
                     venue: str = "KRX") -> OrderReceipt:
        """Cancel ``quantity`` shares of one open order.

        Same send rules as ``create_order``. The share count is explicit.
        Take it from ``OpenOrder.remaining`` to cancel everything left.
        A US order refuses a count and cancels all that is left. Without a count
        a KRX order at Meritz is cancelled whole.
        """
        return self._send_order("cancel_order", "cancel", symbol, quantity, None, None, order_id, venue)

    def _us_order_plan(self, action: str, symbol: object, quantity: object, price: object,
                       order_type: str | None, order_id: object, venue: str,
                       end: int | None) -> OrderPlan:
        if self._broker != "meritz":
            self._require_us_account()
        if not is_us_symbol(symbol):
            raise InvalidSymbol("invalid_us_symbol")
        if order_type == "market":
            raise UnsupportedCapability("us_orders_are_limit_only")
        if order_type is None:
            if quantity is not None:
                raise InvalidParameter("us_order_change_takes_no_share_count")
            if not order_id_known(self._broker, venue, order_id):
                raise InvalidParameter("invalid_order_id")
        elif type(quantity) is not int or not 0 < quantity <= MAX_AMOUNT:
            raise InvalidParameter("explicit_share_count_required")
        if action != "cancel" and dollars(price) is None:
            raise InvalidParameter("positive_dollar_price_required")
        self._require_network()
        sent, exchange, looked_up = cast(str, symbol), venue, False
        day, change = None, self._broker == "meritz" and order_type is None
        if not change:  # Otherwise the open list supplies the count first.
            self._check_limits(action, venue, cast(int | None, quantity),
                               cast(int | Decimal | None, price))
        if change or venue == ANY_US:
            failure: RequestFailure | None = None
            try:
                if change:
                    quantity, day = self._open_us_order(cast(str, order_id), sent, venue, end)
                    looked_up = True
                else:
                    sent, exchange, looked_up = self._us_listing(sent, end)
            except KTradeLinkError as error:
                # The lookup may have been answered or not. The order was not sent.
                failure = RequestFailure(type(error), error.reason,
                                         "token" if error.stage == "token" else "order",
                                         error.delivery if error.stage == "token"
                                         else DeliveryState.NOT_SENT, error.detail)
            if failure is not None:
                raise failure.exception()
        plan = plan_order(self._broker, self._environment, action, sent,
                          quantity=cast(int | None, quantity), price=cast(int | Decimal | None, price),
                          order_type=order_type, order_id=cast(str | None, order_id),
                          venue=exchange, day=day)
        if looked_up:
            self._wait_turn(plan, end)
        return plan

    def _open_us_order(self, order_id: str, symbol: str, venue: str,
                       end: int | None) -> tuple[int, str]:
        """Shares left and order date, which Meritz wants with every change of a US order.

        Meritz takes no symbol or exchange there, so both are compared here.
        """
        plan = replace(self._account_plan("fetch_open_orders", venue=ANY_US),
                       target=(order_id, symbol, venue))
        self._ensure_token(plan, end)
        found = cast(tuple[int, str] | tuple[()], self._fetch_quote(plan, end))
        if not found:
            raise InvalidParameter("order_not_in_open_list", stage="order")
        return found

    def _send_order(self, method: str, action: str, symbol: object, quantity: object,
                    price: object, order_type: str | None, order_id: object,
                    venue: object) -> OrderReceipt:
        end = self._deadline()
        if _capability(self._broker, self._environment, method).state != DOCUMENTED_CANDIDATE:
            raise UnsupportedCapability("order_route_not_enabled")
        if not self._orders:
            raise UnsupportedCapability("order_access_not_enabled")
        if type(venue) is str and (venue == ANY_US or venue in US_VENUES):
            plan = self._us_order_plan(action, symbol, quantity, price, order_type, order_id, venue,
                                       end)
            receipt = self._write_order(plan, end)
            return replace(receipt, symbol=cast(str, symbol))
        _check_venue(venue)
        _check_symbol(symbol, self._broker)
        if self._broker == "meritz" and order_type == "market":
            raise UnsupportedCapability("meritz_orders_are_limit_only")
        everything = self._broker == "meritz" and action == "cancel" and quantity is None
        if not everything and (type(quantity) is not int or not 0 < quantity <= MAX_AMOUNT):
            raise InvalidParameter("explicit_share_count_required")
        won = None
        if order_type == "limit" or action == "amend":
            won = whole_won(price)
            if won is None:
                raise InvalidParameter("positive_whole_won_price_required")
        if order_type is None and not order_id_known(self._broker, "KRX", order_id):
            raise InvalidParameter("invalid_order_id")
        self._require_network()
        plan = plan_order(self._broker, self._environment, action, cast(str, symbol),
                          quantity=cast(int | None, quantity), price=won, order_type=order_type,
                          order_id=cast(str | None, order_id))
        return self._write_order(plan, end)

    def _check_limits(self, action: str, venue: str, quantity: int | None,
                      price: int | Decimal | None) -> None:
        reason = self._order_limits.refusal(action, venue, quantity, price)
        if reason is not None:
            raise InvalidParameter(reason)

    def _write_order(self, plan: OrderPlan, end: int | None) -> OrderReceipt:
        # Every order passes here, whatever route built it.
        self._check_limits(plan.action, plan.venue, plan.quantity, plan.price)
        # A failure here is a token or pacing one: no part of the order was written.
        self._ensure_token(plan, end)
        try:
            return cast(OrderReceipt, self._fetch_quote(plan, end))
        except KTradeLinkError as error:
            failure = _order_failure(error, self._broker)
        except Exception:
            failure = RequestFailure(OrderOutcomeUnknown, "order_result_unavailable", "order",
                                     DeliveryState.UNKNOWN)
        raise failure.exception()

    def _require_open(self) -> None:
        # Also guard local results that bypass authentication and the network.
        if self._token_owner_pid != getpid():
            self.close()
            raise ClientClosed("client_inherited_from_another_process")
        if self.closed:
            raise ClientClosed("client_closed")

    def _require_network(self) -> None:
        self._require_open()
        if not self._network:
            raise NetworkDisabled("network_not_enabled")

    def _token_ready(self) -> bool:
        """Local status snapshot. Never refresh or mutate a lease here."""
        if self.closed or not self._network:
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
        stage = "order" if type(plan) is OrderPlan else "quote"
        self._check_deadline(end, stage, DeliveryState.NOT_SENT)
        if not self._transport.allows(plan, "quote"):
            raise RateLimitExceeded("local_rate_limit", stage=stage)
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
        failure: RequestFailure | None = None
        try:
            request = build_token_request(self._identity, self._provider)
        except CredentialError as error:
            failure = _from_credential(error, "token")
        except _transport.TransportError as error:
            failure = _from_transport(error, "token")
        if failure is not None:
            raise failure.exception()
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
        check_wanted()
        try:
            response = self._transport.send(request, deadline_ns=end)
        except _transport.TransportError as error:
            if error.delivery is DeliveryState.NOT_SENT:
                self._db_no_prior_ack = prior_ack
            failure = _from_transport(error, "token")
        if failure is not None:
            raise failure.exception()
        self._check_deadline(end, "token", DeliveryState.RESPONSE_RECEIVED)
        _require_bound_response(request, response)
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
            raise failure.exception()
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
    def _fetch_quote(self, plan: RegularDailyPlan | ExtendedDailyPlan,
                     end: int | None = None) -> tuple[Candle, ...]: ...

    @overload
    def _fetch_quote(self, plan: MarketPlan, end: int | None = None) -> tuple[Market, ...]: ...

    @overload
    def _fetch_quote(self, plan: AccountPlan | BarPlan | OrderPlan | UsPlan,
                     end: int | None = None) -> _Result: ...

    def _fetch_quote(self, plan: _transport._QuotePlan, end: int | None = None) -> _Result:
        failure: RequestFailure | None = None
        now = _now_ms("quote")
        try:
            request = build_quote_request(plan, self._identity, self._provider, self._cache,
                                          now_ms=now)
        except CredentialError as error:
            failure = _from_credential(error, "quote")
        except _transport.TransportError as error:
            failure = _from_transport(error, "quote")
        if failure is not None:
            raise failure.exception()
        check_wanted()
        receipt = ResponseReceipt()
        try:
            response = self._transport.send(request, deadline_ns=end, receipt=receipt)
        except _transport.TransportError as error:
            failure = _from_transport(error, "quote", request)
        finally:
            # A known rejection survives interruption during diagnostics or
            # close. Only the caller can discard its own exact lease.
            if receipt.rejects(request):
                self._drop_token(request.bearer_lease)
        if failure is not None:
            raise failure.exception()
        result = self._decode(plan, request, response)
        if type(plan) is OrderPlan:
            return result  # A late receipt still proves that the order was accepted.
        self._check_deadline(end, "quote", DeliveryState.RESPONSE_RECEIVED)
        return result

    def _decode(
        self, plan: _transport._QuotePlan,
        request: _transport.WireRequest, response: _transport.WireResponse,
    ) -> _Result:
        received = DeliveryState.RESPONSE_RECEIVED
        _require_bound_response(request, response)
        # A mismatched transaction cannot authorize a cache change, even if
        # its HTTP 200 body looks like a documented authentication failure.
        if (type(plan) is not RegularDailyPlan
                and self._broker in ("kis", "kiwoom") and response.quote_api_matched is not True):
            raise ResponseSchemaError("quote_api_id_mismatch", delivery=received, stage="quote")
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
        elif type(plan) is ExtendedDailyPlan:
            profile = _FETCH_OHLCV[self._broker]
        elif type(plan) is MarketPlan:
            profile = _METHODS["load_markets"][self._broker]
        elif type(plan) is BarPlan:
            profile = _FETCH_OHLCV[self._broker]
        elif type(plan) is AccountPlan:
            profile = _METHODS[plan.account_method][self._broker]
        elif type(plan) is UsPlan:
            profile = _FETCH_TICKER[self._broker]
        elif type(plan) is OrderPlan:
            profile = _ORDERS[self._broker]
        elif type(plan) is OrderBookRequestPlan:
            profile = _FETCH_ORDER_BOOK[self._broker]
        else:
            profile = _FETCH_TICKER[self._broker]
        status_result = status_failure(
            self._broker, profile, text,
            # US daily bars carry no symbol, so only the request ID binds them. An
            # exchange lookup checks its own rows.
            # A page of bars is checked by its decoder, and a trade list names no symbol.
            symbol=None if isinstance(plan, (MarketPlan, AccountPlan, OrderPlan, BarPlan)) or (
                type(plan) is UsPlan and (
                    self._broker == "kis" or plan.quote_method in (
                        "fetch_ohlcv", *UNITS, FIND_VENUE))
            ) else plan.symbol if isinstance(plan, (UsPlan, RegularDailyPlan)) else plan.sent_symbol,
            order_book=type(plan) is OrderBookRequestPlan or (
                type(plan) is UsPlan and self._broker == "toss"
                and plan.quote_method in ("fetch_order_book", "fetch_ohlcv")),
            damaged_code_ok=type(plan) is not UsPlan,
        )
        if status_result is not None:
            if status_result.drop_token:
                self._drop_token(request.bearer_lease)
            if type(plan) is OrderPlan and names_an_order(text):
                raise ResponseSchemaError("order_answer_contradictory", delivery=received,
                                          stage="quote")
            # Only a refusal was parsed. A malformed body keeps its schema error.
            if (type(plan) is UsPlan and plan.quote_method == FIND_VENUE
                    and status_result.error_cls is BrokerRejected
                    and unknown_symbol(self._broker, parse_wire_json(text))):
                return cast(_Result, "")
            raise status_result.error_cls(
                status_result.reason, delivery=received, stage="quote",
                detail=(kiwoom_refusal_codes(text)
                        if self._broker == "kiwoom" and type(plan) in (AccountPlan, OrderPlan, UsPlan)
                        else refusal_detail(self._broker, parse_wire_json(text))
                        if status_result.error_cls is not ResponseSchemaError else None),
            )
        if type(plan) is AccountPlan and (
                self._broker == "meritz" or plan.account_method != "fetch_balance"
                or plan.venue != "KRX"):  # US cash is a list with one row per currency.
            more = (meritz_account_continuation(text) if self._broker == "meritz"
                    else response.daily_continuation)
            if more is DailyContinuation.MORE:
                raise IncompleteAccountData("account_more_pages_indicated", delivery=received,
                                            stage="quote")
            if more is not DailyContinuation.NONE:
                raise ResponseSchemaError("account_continuation_invalid", delivery=received,
                                          stage="quote")
        if (type(plan) is MarketPlan and self._broker == "kiwoom"
                and response.daily_continuation is not DailyContinuation.NONE):
            raise IncompleteMarketData("market_more_pages_indicated", delivery=received,
                                       stage="quote")
        if type(plan) is UsPlan and self._broker == "kiwoom" and plan.quote_method == FIND_VENUE:
            # Another page could name another exchange, also when this one is empty.
            if response.daily_continuation is DailyContinuation.MORE:
                raise IncompleteMarketData("us_lookup_more_pages_indicated", delivery=received,
                                           stage="quote")
            if response.daily_continuation is not DailyContinuation.NONE:
                raise ResponseSchemaError("us_lookup_continuation_invalid", delivery=received,
                                          stage="quote")
        result: _Result | None = None
        detail = held = None
        try:
            if type(plan) is RegularDailyPlan:
                from ktradelink._native import decode_kiwoom_regular_daily_candidate

                result = decode_kiwoom_regular_daily_candidate(
                    plan.symbol, plan.venue, "adjusted", text
                )
            elif type(plan) is ExtendedDailyPlan:
                result = decode_extended_daily(plan, text)
            elif type(plan) is MarketPlan:
                result = decode_markets(plan, text)
            elif type(plan) is AccountPlan:
                result = decode_account(plan, text)
            elif type(plan) is BarPlan:
                result = (decode_krx_trades if plan.unit == "trade" else decode_krx_bars)(plan, text)
            elif type(plan) is OrderPlan:
                result = decode_receipt(plan, text)
            elif type(plan) is UsPlan:
                result = cast(_Result, decode_us(plan, text))
            elif type(plan) is OrderBookRequestPlan:
                result = decode_offline_order_book_response(
                    plan, http_status=response.status, json_text=text
                )
            elif type(plan) is QuoteRequestPlan:
                result = decode_offline_quote_response(plan, http_status=response.status,
                                                       json_text=text)
        except OrderNotAccepted as error:
            held = str(error)
        except Exception as error:
            # The Rust decoder's ValueError text is a static "<field>: <Kind>".
            message = str(error) if type(error) is ValueError else ""
            detail = message if _DECODER_DETAIL.fullmatch(message) else None
        if held is not None:
            raise BrokerRejected("order_held_by_warning", delivery=received, stage="order", detail=held)
        if result is None:
            raise ResponseSchemaError("quote_rejected_by_decoder", delivery=received,
                                      stage="quote", detail=detail)
        if type(plan) is RegularDailyPlan:
            return select_daily(plan, cast(tuple[Candle, ...], result),
                                continuation=response.daily_continuation)
        if type(plan) is ExtendedDailyPlan:
            return select_daily(plan, cast(tuple[Candle, ...], result), session=plan.session, scope=plan.scope,
                                continuation=response.daily_continuation if self._broker == "kiwoom"
                                else extended_continuation(text))
        if type(plan) is MarketPlan:
            return cast(tuple[Market, ...], result)
        if type(plan) is UsPlan and plan.quote_method == "fetch_ohlcv":
            return select_us_daily(plan, cast(tuple[Candle, ...], result),
                                   us_continuation(plan, text, response.daily_continuation))
        if type(plan) in (AccountPlan, BarPlan, OrderPlan, UsPlan):
            return result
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
            elif max(len(result.bids), len(result.asks)) > depth:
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
    request_budget: SharedRequestBudget | None = None, allow_account: bool = False,
    allow_orders: bool = False, allow_live_orders: bool = False,
    max_order_quantity: int | None = None, max_order_value: int | Decimal | None = None,
    max_order_value_usd: int | Decimal | None = None,
) -> BrokerClient:
    """Create an experimental client. Nothing is sent by this call.

    - ``environment`` is required (``"live"`` or ``"paper"``); there is no
      fallback between them.
    - ``allow_network=True`` is required before a market-data method sends
      anything, and then ``accept_unverified=True`` must acknowledge that the
      capability is only ``documented_candidate``.
    - ``allow_account=True`` additionally enables ``fetch_balance``,
      ``fetch_positions``, ``fetch_open_orders`` and ``fetch_fills`` for a
      Kiwoom account or a Meritz live account.
    - ``allow_orders=True`` additionally enables ``create_order``,
      ``amend_order`` and ``cancel_order``, for Kiwoom and Meritz. It requires
      ``allow_account=True``, because an unclear outcome can only be settled
      by reading the account.
    - ``allow_live_orders=True`` is required in addition to send orders to a live
      account, with real money. It is refused for ``"paper"``, so changing only
      the environment of a paper program never sends a live order.
    - ``max_order_quantity`` (shares), ``max_order_value`` (won) and
      ``max_order_value_usd`` are optional caps on **one** order. A new or
      amended order above them, or one that cannot be compared with them, is
      refused before it is sent. They count neither fees nor earlier orders.
      Cancels are never refused.
    - KIS requires ``kis_expiry_timezone`` (a ``datetime.timezone``): the KIS
      token expiry is a naive timestamp whose time zone the publisher sample
      does not confirm. Other brokers reject it.
    - Meritz requires a caller-supplied ``Credentials(..., meritz_mac_address=...)``
      before network opt-in. This call never looks it up.
      Only ``load_credentials()`` and ``open_broker()`` do, for Meritz.
      An optional ``meritz_client_name`` replaces the generic program name.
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
    if credentials._declared not in (None, (broker, environment)):
        raise InvalidParameter("credentials_for_another_connection")
    if (type(allow_network) is not bool or type(accept_unverified) is not bool
            or type(db_production_key_acknowledged) is not bool
            or type(db_no_prior_token_acknowledged) is not bool or type(rate_limit) is not bool
            or type(allow_account) is not bool or type(allow_orders) is not bool
            or type(allow_live_orders) is not bool):
        raise InvalidParameter("flags_must_be_bool")
    if allow_account and (
        _capability(broker, environment, "fetch_balance").state != DOCUMENTED_CANDIDATE
    ):
        raise UnsupportedCapability("account_route_not_enabled")
    if allow_orders and (
        _capability(broker, environment, "create_order").state != DOCUMENTED_CANDIDATE
    ):
        raise UnsupportedCapability("order_route_not_enabled")
    if allow_orders and not allow_account:
        raise InvalidParameter("orders_require_account_access")
    if allow_live_orders and not (allow_orders and environment == "live"):
        raise InvalidParameter("live_orders_opt_in_without_live_orders")
    if allow_orders and environment == "live" and not allow_live_orders:
        raise InvalidParameter("live_orders_not_acknowledged")
    limits = order_limits(max_order_quantity, max_order_value, max_order_value_usd)
    if limits is None:
        raise InvalidParameter("invalid_order_limit")
    if limits != OrderLimits() and not allow_orders:
        raise InvalidParameter("order_limits_without_orders")
    if request_budget is not None and (
        type(request_budget) is not SharedRequestBudget or not rate_limit
    ):
        raise InvalidParameter("invalid_shared_request_budget")
    if credentials._pair.meritz_mac_address is not None and broker != "meritz":
        raise InvalidParameter("device_only_for_meritz")
    if credentials._pair.meritz_client_name is not None and broker != "meritz":
        raise InvalidParameter("client_name_only_for_meritz")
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
        request_budget=request_budget, allow_account=allow_account,
        allow_orders=allow_orders, order_limits=limits,
    )
