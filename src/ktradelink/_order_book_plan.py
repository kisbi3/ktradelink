"""Private, entirely offline order-book (호가) request planning.

KIS (``FHKST01010200``), Kiwoom REST (``ka10004``) and DB HOGA are planned. Their
publisher examples select the KRX book explicitly. LS ``t1101`` can be decoded
offline but is NOT planned, because its request documents no exchange
selector (see docs/brokers/order-book-evidence-2026-11-05.md). Meritz
``ohhts_1001_005r`` is planned for its production server only (ADR 0037).
Toss requires explicit BROKER_COMPOSITE and provides variable depth.

Plans contain only public, non-secret values. This module never sends a
request. The opt-in quote transport revalidates a plan before using it.
"""

import json
from dataclasses import dataclass
from functools import partial

from ktradelink._krx_markets import KRX_MARKETS, decode_market_quote, sent_code, takes_market
from ktradelink._request_plan import (
    AuthRequirements,
    OfflineResponseRejected,
    QuotePlanUnavailable,
    _checked_symbol,
    _origin,
    authentication_requirements,
)
from ktradelink.models import OrderBook

#: Default depth of the ten-rank routes.
ORDER_BOOK_DEPTH = 10

_PLANNED = ("kis", "kiwoom", "db", "toss", "meritz")


def book_depth(broker: str) -> int:
    return 5 if broker == "db" else ORDER_BOOK_DEPTH


@dataclass(frozen=True, slots=True)
class OrderBookRequestPlan:
    """Immutable fixed-origin order-book request metadata, never a request.

    ``limit`` is the per-side output cap applied by the offline decoder
    (``None`` = all documented levels). The caller's venue is the selector
    sent to the publisher, NOT proof of the venue of the returned book.
    """

    broker: str
    environment: str
    symbol: str
    venue: str
    limit: int | None
    method: str
    origin: str
    path: str
    query: tuple[tuple[str, str], ...]
    public_headers: tuple[tuple[str, str], ...]
    json_body: str | None
    auth: AuthRequirements
    evidence_level: str
    transport_implemented: bool = False

    @property
    def sent_symbol(self) -> str:
        return sent_code(self.broker, self.symbol, self.venue)


def _checked_limit(limit: object, broker: str) -> int | None:
    if limit is None:
        return None
    if type(limit) is not int or limit < 1:
        raise QuotePlanUnavailable("Order-book limit must be a positive int or None")
    if limit > book_depth(broker):
        raise QuotePlanUnavailable("Order-book limit exceeds the documented source depth")
    return limit


def plan_order_book_request(
    broker: str, symbol: str, *, venue: str, environment: str, limit: int | None = None
) -> OrderBookRequestPlan:
    """Construct an offline publisher-example order-book TEMPLATE for one KR symbol.

    No network sending or authentication is performed. ``limit`` beyond the
    configured per-side cap is rejected. Toss has variable source depth.
    """
    origin = _origin(broker, environment)
    if broker == "ls":
        raise QuotePlanUnavailable(
            "LS t1101 documents no exchange selector; a KRX book cannot be requested"
        )
    if broker not in _PLANNED:
        raise QuotePlanUnavailable("No evidenced order-book route for this broker")
    if not takes_market(broker, venue) and venue != ("BROKER_COMPOSITE" if broker == "toss" else "KRX"):
        raise QuotePlanUnavailable("Venue not verified for this offline route")
    code = _checked_symbol(broker, symbol)
    checked_limit = _checked_limit(limit, broker)
    auth = authentication_requirements(broker, environment=environment)

    query: tuple[tuple[str, str], ...] = ()
    json_body: str | None = None
    if broker == "kis":
        # KIS open-trading-api 3a9be59 inquire_asking_price_exp_ccn.py: the
        # same tr_id for real and demo; J = KRX. kis_auth._url_fetch adds
        # custtype "P" (individual/corporate customer) and an empty tr_cont.
        method = "GET"
        path = "/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn"
        query = (("FID_COND_MRKT_DIV_CODE", "J"), ("FID_INPUT_ISCD", code))
        public_headers: tuple[tuple[str, str], ...] = (
            ("tr_id", "FHKST01010200"),
            ("custtype", "P"),
            ("tr_cont", ""),
        )
    elif broker == "toss":
        method = "GET"
        path = "/api/v1/orderbook"
        query = (("symbol", code),)
        public_headers = ()
    elif broker == "meritz":
        # The device header is added with the credentials, never here.
        method = "GET"
        path = "/market/v1/orderbook"
        query = (("mrkt_div_code", KRX_MARKETS[venue][broker]), ("iscd", code))
        public_headers = ()
    elif broker == "db":
        method = "POST"
        path = "/api/v1/quote/kr-stock/inquiry/orderbook"
        public_headers = (
            ("content-type", "application/json; charset=utf-8"),
            ("cont_yn", "N"),
            ("cont_key", ""),
        )
        json_body = json.dumps({"In": {"InputCondMrktDivCode": "J", "InputIscd1": code}},
                               separators=(",", ":"))
    else:
        # Kiwoom REST-API 953e5db ka10004: a bare 6-digit stk_cd is the KRX
        # code, NXT is "_NX" and SOR "_AL".
        method = "POST"
        path = "/api/dostk/mrkcond"
        public_headers = (
            ("api-id", "ka10004"),
            ("content-type", "application/json;charset=UTF-8"),
        )
        json_body = json.dumps({"stk_cd": sent_code(broker, code, venue)}, separators=(",", ":"))

    return OrderBookRequestPlan(
        broker=broker,
        environment=environment,
        symbol=code,
        venue=venue,
        limit=checked_limit,
        method=method,
        origin=origin,
        path=path,
        query=query,
        public_headers=public_headers,
        json_body=json_body,
        auth=auth,
        evidence_level="publisher_order_book_example",
    )


def decode_offline_order_book_response(
    plan: OrderBookRequestPlan, *, http_status: int, json_text: str
) -> OrderBook:
    """Status gate -> native order-book decoder -> Python OrderBook.

    Nothing is sent. The HTTP status and JSON are caller-supplied, NOT a
    vouched broker response. Never log the body; it may hold sensitive data.
    """
    if type(plan) is not OrderBookRequestPlan:
        raise QuotePlanUnavailable("Invalid offline order-book plan")
    expected = plan_order_book_request(
        plan.broker, plan.symbol, venue=plan.venue, environment=plan.environment,
        limit=plan.limit,
    )
    if plan != expected:
        raise QuotePlanUnavailable("Unrecognized or modified offline order-book plan")
    # Exactly 200, as the offline quote path (ADR 0008): a 204 has no body.
    if type(http_status) is not int or http_status != 200:
        raise OfflineResponseRejected("Offline HTTP response is not successful")
    if type(json_text) is not str:
        raise OfflineResponseRejected("Offline response body must be JSON text")
    from ktradelink._native import decode_order_book_candidate

    return decode_market_quote(partial(decode_order_book_candidate, limit=plan.limit),
                               plan.broker, plan.symbol, plan.venue, json_text)
