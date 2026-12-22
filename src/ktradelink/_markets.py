"""Toss and Kiwoom stock-list request metadata. Never fetch data here."""

import json
from dataclasses import dataclass

from ktradelink._request_plan import QuotePlanUnavailable, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.models import Market

# ka10099 marketCode to the matching product. "0" and "10" mix common shares,
# preferred shares and foreign companies, so they get no security type.
_KIWOOM_TYPES = {"2": "INFRASTRUCTURE_FUND", "6": "REIT", "8": "ETF", "60": "ETN", "70": "ETN",
                 "90": "ETN"}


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
    json_body: str | None = None


def plan_markets(broker: str, environment: str, market: str) -> MarketPlan:
    if (((broker, environment) != ("toss", "live") and broker != "kiwoom")
            or type(market) is not str or market not in ("KOSPI", "KOSDAQ")):
        raise QuotePlanUnavailable("market snapshot not enabled")
    if broker == "kiwoom":
        return MarketPlan(
            broker, environment, market, _origin(broker, environment), (),
            "POST", "/api/dostk/stkinfo",
            (("content-type", "application/json;charset=UTF-8"), ("api-id", "ka10099"),
             ("cont-yn", "N"), ("next-key", "")),
            json.dumps({"mrkt_tp": "0" if market == "KOSPI" else "10"}, separators=(",", ":")),
        )
    return MarketPlan(broker, environment, market, _origin(broker, environment),
                      (("market", market), ("status", "ACTIVE")))


def _kiwoom_markets(plan: MarketPlan, text: str) -> tuple[Market, ...]:
    root = parse_wire_json(text)
    rows = root.get("list") if type(root) is dict else None
    if type(rows) is not list:
        raise ValueError("list: MissingField")
    listed = []
    for row in rows:
        if type(row) is not dict:
            raise ValueError("list: InvalidRow")
        listing = None
        try:
            code = row.get("marketCode")
            listing = Market(
                plan.broker, plan.market, row["code"], row["name"],
                _KIWOOM_TYPES.get(code) if type(code) is str else None, None, None,
                row.get("marketName") or None, row.get("auditInfo") or None,
            )
        except (KeyError, TypeError, ValueError):
            pass
        if listing is None:
            raise ValueError("list: InvalidRow")
        listed.append(listing)
    listed.sort(key=lambda row: row.symbol)
    if any(a.symbol == b.symbol for a, b in zip(listed, listed[1:], strict=False)):
        raise ValueError("code: DuplicateSymbol")
    return tuple(listed)


def decode_markets(plan: MarketPlan, text: str) -> tuple[Market, ...]:
    if plan.broker == "kiwoom":
        return _kiwoom_markets(plan, text)
    from ktradelink._native import _load_native

    rows = _load_native()._decode_toss_markets(plan.market, text)
    if type(rows) is not tuple or any(
        type(row) is not Market or row.market != plan.market or row.broker != plan.broker
        for row in rows
    ) or any(a.symbol >= b.symbol for a, b in zip(rows, rows[1:], strict=False)):
        raise ValueError("invalid listing provenance")
    return rows


def markets_ready(plan: MarketPlan) -> bool:
    if plan.broker == "kiwoom":
        return True  # Decoded in Python, no native build to probe.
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
