"""Private, entirely offline daily (``1d``) candle request planning (ADR 0019).

Only Kiwoom REST (``ka10081``), LS (``t8451``) and DB (``CHARTDAY``) are
planned for ``timeframe="1d"``, ``venue="KRX"``, ``session="regular"``:

- KIS ``FHKST03010100`` is refused while ``FID_ORG_ADJ_PRC`` ``0`` vs ``1``
  contradicts across publisher examples (candle-evidence-2026-11-05.md §2.8).
- Toss ``/api/v1/candles`` has no venue selector and its FAQ describes REST
  candles as KRX+NXT integrated (G-V1).
- Meritz ``/market/v1/candles/days`` ``J`` includes the after-market (G-V3).

Only caller-supplied JSON reaches the optional Rust decoder (ADR 0020).
There is no authentication, HTTP, pagination or public ``fetch_ohlcv``.
"""

import json
from dataclasses import dataclass

from ktradelink._request_plan import (
    AuthRequirements,
    OfflineResponseRejected,
    QuotePlanUnavailable,
    _checked_symbol,
    _origin,
    authentication_requirements,
)
from ktradelink.models import Candle
from ktradelink.models.candle import _session_day

#: Uncompressed maximum row count documented by LS OpenAPI t8451.
LS_DAILY_CANDLE_MAX_LIMIT = 500

_PLANNED = ("kiwoom", "ls", "db")
_ADJUSTMENTS = ("raw", "adjusted")


@dataclass(frozen=True, slots=True)
class DailyCandleRequestPlan:
    """Immutable fixed-origin single-page daily candle template, never a request."""

    broker: str
    environment: str
    symbol: str
    venue: str
    timeframe: str
    session: str
    adjustment: str
    since: str | None
    until: str
    limit: int | None
    method: str
    origin: str
    path: str
    query: tuple[tuple[str, str], ...]
    public_headers: tuple[tuple[str, str], ...]
    json_body: str
    auth: AuthRequirements
    evidence_level: str
    transport_implemented: bool = False


def _checked_iso_date(name: str, value: object) -> tuple[str, str]:
    """Validate canonical ``YYYY-MM-DD`` and return ``(YYYY-MM-DD, YYYYMMDD)``."""
    if type(value) is not str:
        raise QuotePlanUnavailable(f"{name} must be a canonical YYYY-MM-DD string")
    try:
        _session_day(value)
    except ValueError as exc:
        raise QuotePlanUnavailable(f"{name} must be YYYY-MM-DD on or after 1970-01-02") from exc
    return value, value.replace("-", "")


def plan_daily_candle_request(
    broker: str,
    symbol: str,
    *,
    venue: str = "KRX",
    environment: str,
    timeframe: str = "1d",
    session: str = "regular",
    adjustment: str,
    until: str,
    since: str | None = None,
    limit: int | None = None,
) -> DailyCandleRequestPlan:
    """Construct an offline single-page daily candle TEMPLATE (ADR 0019).

    No network sending, authentication or auto-pagination is performed.
    Parameters not supported by the target broker's route fail closed rather
    than being silently ignored.
    """
    origin = _origin(broker, environment)
    if timeframe != "1d":
        raise QuotePlanUnavailable("Only timeframe='1d' is planned in ADR 0019")
    if venue != "KRX":
        raise QuotePlanUnavailable("Only venue='KRX' is planned in ADR 0019")
    if session != "regular":
        raise QuotePlanUnavailable("Only session='regular' is planned in ADR 0019")
    if type(adjustment) is not str or adjustment not in _ADJUSTMENTS:
        raise QuotePlanUnavailable("adjustment must be explicitly 'raw' or 'adjusted'")

    if broker == "kis":
        raise QuotePlanUnavailable(
            "KIS FHKST03010100 adjustment flag (0 vs 1) conflicts across publisher sources"
        )
    if broker == "toss":
        raise QuotePlanUnavailable(
            "Toss candles have no venue selector and are documented as KRX+NXT integrated"
        )
    if broker == "meritz":
        raise QuotePlanUnavailable(
            "Meritz daily J route includes after-market; KRX regular session is unsupported"
        )
    if broker not in _PLANNED:
        raise QuotePlanUnavailable("No evidenced daily candle route for this broker")

    code = _checked_symbol(broker, symbol)
    until_iso, until_compact = _checked_iso_date("until", until)
    since_iso: str | None = None
    since_compact: str | None = None
    if since is not None:
        since_iso, since_compact = _checked_iso_date("since", since)
        if since_iso > until_iso:
            raise QuotePlanUnavailable("since must not be later than until")

    auth = authentication_requirements(broker, environment=environment)

    if broker == "kiwoom":
        if adjustment != "adjusted":
            raise QuotePlanUnavailable(
                "Kiwoom ka10081 only documents upd_stkpc_tp='1' (adjusted); '0' is unverified"
            )
        if since_iso is not None:
            raise QuotePlanUnavailable("Kiwoom ka10081 has no start-date (since) parameter")
        if limit is not None:
            raise QuotePlanUnavailable("Kiwoom ka10081 has no page-size (limit) parameter")
        checked_limit = None
        path = "/api/dostk/chart"
        public_headers: tuple[tuple[str, str], ...] = (
            ("api-id", "ka10081"),
            ("content-type", "application/json;charset=UTF-8"),
        )
        json_body = json.dumps(
            {"stk_cd": code, "base_dt": until_compact, "upd_stkpc_tp": "1"},
            separators=(",", ":"),
        )
        evidence_level = "publisher_field_table_and_example"
    elif broker == "ls":
        if since_compact is None:
            raise QuotePlanUnavailable("LS t8451 requires an explicit since date")
        if limit is None:
            checked_limit = LS_DAILY_CANDLE_MAX_LIMIT
        elif type(limit) is not int or not 1 <= limit <= LS_DAILY_CANDLE_MAX_LIMIT:
            raise QuotePlanUnavailable(
                f"LS t8451 limit must be an int between 1 and {LS_DAILY_CANDLE_MAX_LIMIT}"
            )
        else:
            checked_limit = limit
        sujung = "Y" if adjustment == "adjusted" else "N"
        path = "/stock/chart"
        public_headers = (
            ("content-type", "application/json; charset=utf-8"),
            ("tr_cd", "t8451"),
            ("tr_cont", "N"),
            ("tr_cont_key", ""),
        )
        json_body = json.dumps(
            {
                "t8451InBlock": {
                    "shcode": code,
                    "gubun": "2",
                    "qrycnt": str(checked_limit),
                    "sdate": since_compact,
                    "edate": until_compact,
                    "cts_date": "",
                    "comp_yn": "N",
                    "sujung": sujung,
                    "exchgubun": "K",
                }
            },
            separators=(",", ":"),
        )
        evidence_level = "publisher_field_table_and_example"
    else:  # db
        if since_compact is None:
            raise QuotePlanUnavailable("DB CHARTDAY requires an explicit since date")
        if limit is not None:
            raise QuotePlanUnavailable("DB CHARTDAY has no page-size (limit) parameter")
        checked_limit = None
        adj_code = "1" if adjustment == "adjusted" else "0"
        path = "/api/v1/quote/kr-chart/day"
        public_headers = (
            ("content-type", "application/json; charset=utf-8"),
            ("cont_yn", "N"),
            ("cont_key", ""),
        )
        json_body = json.dumps(
            {
                "In": {
                    "InputCondMrktDivCode": "J",
                    "InputIscd1": code,
                    "InputDate1": since_compact,
                    "InputDate2": until_compact,
                    "InputOrgAdjPrc": adj_code,
                }
            },
            separators=(",", ":"),
        )
        evidence_level = "publisher_field_table_and_example"

    return DailyCandleRequestPlan(
        broker=broker,
        environment=environment,
        symbol=code,
        venue=venue,
        timeframe=timeframe,
        session=session,
        adjustment=adjustment,
        since=since_iso,
        until=until_iso,
        limit=checked_limit,
        method="POST",
        origin=origin,
        path=path,
        query=(),
        public_headers=public_headers,
        json_body=json_body,
        auth=auth,
        evidence_level=evidence_level,
    )


def decode_offline_daily_candle_response(
    plan: DailyCandleRequestPlan, *, http_status: int, json_text: str,
) -> tuple[Candle, ...]:
    """Decode one synthetic page and reject any row outside the supplied plan.

    Boundary dates are admissible. An empty page does not establish that
    the interval is complete. Nothing is sent and no rows are filtered.
    """
    if type(plan) is not DailyCandleRequestPlan:
        raise QuotePlanUnavailable("Invalid offline daily candle plan")
    expected = plan_daily_candle_request(
        plan.broker,
        plan.symbol,
        venue=plan.venue,
        environment=plan.environment,
        timeframe=plan.timeframe,
        session=plan.session,
        adjustment=plan.adjustment,
        until=plan.until,
        since=plan.since,
        limit=plan.limit,
    )
    if plan != expected:
        raise QuotePlanUnavailable("Unrecognized or modified offline daily candle plan")
    if type(http_status) is not int or http_status != 200:
        raise OfflineResponseRejected("Offline HTTP response is not successful")
    if type(json_text) is not str:
        raise OfflineResponseRejected("Offline response body must be JSON text")
    from ktradelink._native import decode_daily_candles_candidate

    bars = decode_daily_candles_candidate(
        plan.broker, plan.symbol, plan.venue, plan.adjustment, json_text
    )
    # The native decoder has no since/until/limit arguments. Enforce those
    # constraints here without turning a mismatched page into partial data.
    if plan.limit is not None and len(bars) > plan.limit:
        raise OfflineResponseRejected("Daily candle page exceeds requested limit")
    previous_date = None
    for bar in bars:
        if (type(bar) is not Candle or bar.symbol != plan.symbol or bar.broker != plan.broker
                or bar.venue != plan.venue or bar.timeframe != plan.timeframe
                or bar.session != plan.session or bar.adjustment != plan.adjustment):
            raise OfflineResponseRejected("Daily candle does not match request context")
        # Both sides are validated canonical YYYY-MM-DD session labels.
        if (bar.session_date > plan.until
                or (plan.since is not None and bar.session_date < plan.since)):
            raise OfflineResponseRejected("Daily candle outside requested date range")
        if previous_date is not None and bar.session_date <= previous_date:
            raise OfflineResponseRejected("Daily candle dates must be strictly increasing")
        previous_date = bar.session_date
    return bars
