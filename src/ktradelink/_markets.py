"""Toss stock-list request metadata. Never fetch data here."""

from dataclasses import dataclass

from ktradelink._request_plan import QuotePlanUnavailable, _origin
from ktradelink.models import Market


@dataclass(frozen=True, slots=True)
class MarketPlan:
    broker: str
    environment: str
    market: str
    origin: str
    query: tuple[tuple[str, str], ...]
    method: str = "GET"
    path: str = "/api/v1/stocks/all"
    public_headers: tuple[tuple[str, str], ...] = ()
    json_body: None = None


def plan_markets(broker: str, environment: str, market: str) -> MarketPlan:
    if ((broker, environment) != ("toss", "live") or type(market) is not str
            or market not in ("KOSPI", "KOSDAQ")):
        raise QuotePlanUnavailable("market snapshot not enabled")
    return MarketPlan(broker, environment, market, _origin(broker, environment),
                      (("market", market), ("status", "ACTIVE")))


def decode_markets(plan: MarketPlan, text: str) -> tuple[Market, ...]:
    from ktradelink._native import _load_native

    rows = _load_native()._decode_toss_markets(plan.market, text)
    if type(rows) is not tuple or any(
        type(row) is not Market or row.market != plan.market or row.broker != plan.broker
        for row in rows
    ) or any(a.symbol >= b.symbol for a, b in zip(rows, rows[1:], strict=False)):
        raise ValueError("invalid listing provenance")
    return rows


def markets_ready(plan: MarketPlan) -> bool:
    sample = ('{"result":[{"symbol":"0101N0","name":"가상","securityType":"ETF",'
              '"isCommonShare":false,"isinCode":"KR0000000000"}]}')
    try:
        if decode_markets(plan, sample) != (
            Market("toss", plan.market, "0101N0", "가상", "ETF", False, "KR0000000000"),
        ):
            return False
    except Exception:
        return False
    try:
        decode_markets(plan, sample.replace("false", "0"))
    except ValueError:
        return True
    except Exception:
        return False
    return False
