"""Private offline paper readiness checks, scoped to KR equity market data
and the Kiwoom paper account.

See docs/brokers/paper-readiness-2026-12-19.md and ADR 0034 to 0036.
No credential, token or transport operations. A candidate is neither verification nor permission.
"""

import json
from dataclasses import dataclass, field
from typing import Literal

from ktradelink._candle_plan import _checked_iso_date
from ktradelink._public_client import DOCUMENTED_CANDIDATE, KNOWN_BROKERS, _capability
from ktradelink._request_plan import (
    QuotePlanUnavailable,
    _checked_symbol,
    authentication_requirements,
)

# Independent pins: adding a public method or changing a planner origin must
# never widen this private readiness check without a fresh evidence review.
_CANDIDATES = {
    "kis": ("https://openapivts.koreainvestment.com:29443", ("fetch_ticker", "fetch_order_book")),
    "kiwoom": ("https://mockapi.kiwoom.com", (
        "fetch_ticker", "fetch_order_book", "fetch_ohlcv", "fetch_balance", "fetch_positions",
        "fetch_minute_ohlcv", "fetch_tick_ohlcv", "fetch_trades", "load_markets", "fetch_open_orders", "fetch_fills",
        "create_order", "amend_order", "cancel_order",
    )),
}
_BLOCKERS = {
    "ls": "paper_rest_routing_unverified",
    "toss": "paper_server_undocumented",
    "meritz": "publisher_excludes_paper",
}
_DB_ROUTES = {
    "fetch_ticker": ("PRICE", "/api/v1/quote/kr-stock/inquiry/price"),
    "fetch_order_book": ("HOGA", "/api/v1/quote/kr-stock/inquiry/orderbook"),
    "fetch_ohlcv": ("CHARTDAY", "/api/v1/quote/kr-chart/day"),
}


@dataclass(frozen=True, slots=True)
class PaperProfile:
    broker: str
    method: str
    state: Literal["documented_candidate", "metadata_only", "blocked"]
    reason: str
    origin: str | None = None
    environment: str = field(init=False, default="paper")


def paper_profile(broker: str, method: str = "fetch_ticker") -> PaperProfile:
    """Check the reviewed paper matrix against current SDK capabilities offline."""
    if type(broker) is not str or broker not in KNOWN_BROKERS:
        raise QuotePlanUnavailable("Unknown broker")
    if type(method) is not str or method not in (
        "fetch_ticker", "fetch_order_book", "fetch_ohlcv", "load_markets",
        "fetch_balance", "fetch_positions", "fetch_minute_ohlcv", "fetch_tick_ohlcv", "fetch_trades",
        "fetch_open_orders", "fetch_fills", "create_order", "amend_order", "cancel_order",
    ):
        raise QuotePlanUnavailable("Unknown method")
    if broker in _BLOCKERS:
        return PaperProfile(broker, method, "blocked", _BLOCKERS[broker])
    if broker == "db" and method in _DB_ROUTES:
        return PaperProfile(broker, method, "metadata_only", "shared_origin_key_routing_unverified")
    if broker not in _CANDIDATES or method not in _CANDIDATES[broker][1]:
        return PaperProfile(broker, method, "blocked", "paper_method_not_reviewed")

    expected, _ = _CANDIDATES[broker]
    item = _capability(broker, "paper", method)
    if (item.broker, item.environment, item.method, item.venue, item.state) != (
        broker, "paper", method, "KRX", DOCUMENTED_CANDIDATE
    ):
        return PaperProfile(broker, method, "blocked", "paper_capability_unavailable")
    auth = authentication_requirements(broker, environment="paper")
    if (auth.broker, auth.environment, auth.token_origin) != (broker, "paper", expected):
        return PaperProfile(broker, method, "blocked", "paper_origin_mismatch")
    return PaperProfile(
        broker, method, "documented_candidate", "publisher_documented_not_gateway_verified", expected
    )


@dataclass(frozen=True, slots=True)
class DbPaperRequest:
    """Unbound DB input example. No origin, auth, transport or response contract."""

    tr_code: str
    symbol: str
    path: str
    json_body: str
    broker: str = field(init=False, default="db")
    environment: str = field(init=False, default="paper")
    venue: str = field(init=False, default="KRX")
    method: str = field(init=False, default="POST")


def plan_db_paper_request(
    method: str,
    symbol: str,
    *,
    environment: str,
    venue: str = "KRX",
    since: str | None = None,
    until: str | None = None,
    adjustment: str | None = None,
) -> DbPaperRequest:
    """Prepare DB price, book or daily input fields without resolving a server.

    DB's shared REST origin cannot establish which environment a key selects.
    Do not build a live plan and relabel it. J records the requested selector
    only. CHARTDAY makes no regular-session or range completeness assertion.
    """
    if type(environment) is not str or environment != "paper":
        raise QuotePlanUnavailable("Explicit paper environment required")
    if type(venue) is not str or venue != "KRX":
        raise QuotePlanUnavailable("Only the KRX selector is reviewed")
    if type(method) is not str or method not in _DB_ROUTES:
        raise QuotePlanUnavailable("No reviewed DB paper metadata for this method")
    tr_code, path = _DB_ROUTES[method]
    code = _checked_symbol("db", symbol)
    inputs = {"InputCondMrktDivCode": "J", "InputIscd1": code}
    if tr_code == "CHARTDAY":
        start, first = _checked_iso_date("since", since)
        end, last = _checked_iso_date("until", until)
        if start > end:
            raise QuotePlanUnavailable("since must not exceed until")
        if type(adjustment) is not str or adjustment not in ("raw", "adjusted"):
            raise QuotePlanUnavailable("Explicit raw or adjusted prices required")
        inputs.update(
            InputDate1=first, InputDate2=last, InputOrgAdjPrc="1" if adjustment == "adjusted" else "0"
        )
    elif since is not None or until is not None or adjustment is not None:
        raise QuotePlanUnavailable("Only CHARTDAY accepts dates and adjustment")
    return DbPaperRequest(tr_code, code, path, json.dumps({"In": inputs}, separators=(",", ":")))
