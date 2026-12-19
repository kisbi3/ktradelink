"""Standalone, synthetic broker-engine preflight. No credentials or live mode."""

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink._request_plan import plan_ticker_request
from ktradelink.diagnostics import diagnose
from ktradelink.engine import BrokerEngine
from ktradelink.models import Ticker

# This matrix is independent of discovery. A newly admitted route must
# acquire an explicit synthetic case before it can pass this check.
_ROUTES = {
    "kis": ("paper", "live"), "kiwoom": ("paper", "live"),
    "ls": ("live",), "db": ("live",), "toss": ("live",), "meritz": ("live",),
}
_OFFSET = timezone(timedelta(hours=9))  # synthetic KIS clock only
_NOW = int(datetime(2026, 12, 1, tzinfo=_OFFSET).timestamp() * 1000)
_TOKENS: dict[str, dict[str, object]] = {
    "kis": dict(access_token="SYNTHETIC", access_token_token_expired="2026-12-01 12:00:00"),
    "kiwoom": dict(token="SYNTHETIC", expires_dt="20261201120000", return_code=0),
    "ls": dict(access_token="SYNTHETIC", expires_in=86400, scope="oob"),
    "db": dict(access_token="SYNTHETIC_DB_PROBE", expires_in=86400, scope="oob"),
    "toss": dict(access_token="SYNTHETIC", expires_in=86400),
    "meritz": dict(access_token="SYNTHETIC", scope="login", expires_in="3600"),
}
_QUOTES = {
    "kis": dict(rt_cd="0", output=dict(stck_shrn_iscd="005930", stck_prpr="71000", acml_vol="0")),
    "kiwoom": dict(return_code=0, stk_cd="005930", cur_prc="71000", trde_qty="0"),
    "ls": dict(rsp_cd="00000", t1102OutBlock=dict(shcode="005930", price=71000, volume=0)),
    "db": dict(rsp_cd="00000", Out=dict(Prpr="71000")),
    "meritz": dict(rsp_cd="0000", data=dict(shrn_iscd="005930", stck_prpr=71000, acml_vol=0)),
    "toss": dict(result=[dict(symbol="005930", lastPrice="71000", currency="KRW")]),
}


class _Replay:
    """Validate the two expected requests without retaining headers or bodies."""

    def __init__(self, broker: str, environment: str):
        plan = plan_ticker_request(broker, "005930", venue="KRX", environment=environment)
        self.echo = dict(plan.public_headers)
        self.expected = [
            (plan.auth.token_origin, "POST", plan.auth.token_path,
             dict(_TOKENS[broker], token_type="Bearer")),
            (plan.origin, plan.method, plan.path, _QUOTES[broker]),
        ]
        self.writes = 0

    def connection(self, host, *, port, timeout, context):
        origin, method, path, payload = self.expected.pop(0)
        expected = urlsplit(origin)
        if (host, port) != (expected.hostname, expected.port) or not context.check_hostname:
            raise ValueError

        def request(verb, target, **kwargs):
            if (verb, urlsplit(target).path) != (method, path):
                raise ValueError
            self.writes += 1

        response = SimpleNamespace(status=200, length=None, getheader=self.echo.get,
                                   read=lambda limit: json.dumps(payload).encode()[:limit])
        return SimpleNamespace(connect=lambda: None, close=lambda: None, sock=None,
                               request=request, getresponse=lambda: response)


def _check(broker: str, environment: str) -> str:
    cap, = (c for c in kt.capabilities(broker)
            if c.method == "fetch_ticker" and c.environment == environment)
    if environment not in _ROUTES[broker]:
        if cap.state != "unsupported":
            raise ValueError
        return "blocked"
    if cap.state != "documented_candidate" or cap.venue != "KRX":
        raise ValueError
    replay = _Replay(broker, environment)
    http = SimpleNamespace(client=SimpleNamespace(HTTPSConnection=replay.connection))
    with (
        patch.object(wire, "http", http),
        patch.object(wire, "_wall_clock_ms", lambda: _NOW),
        BrokerEngine(environment=environment) as engine,
    ):
        engine.add_broker(
            broker, credentials=kt.Credentials(
                "SYNTHETIC", "SYNTHETIC",
                meritz_mac_address="0" * 12 if broker == "meritz" else None,
            ),
            allow_network=True, accept_unverified=True,
            kis_expiry_timezone=_OFFSET if broker == "kis" else None,
            db_production_key_acknowledged=broker == "db",
            db_no_prior_token_acknowledged=broker == "db",
        )
        quote = engine.fetch_ticker(broker, "005930")
    if (replay.expected or replay.writes != 2 or type(quote) is not Ticker
            or (quote.broker, quote.symbol, quote.venue) != (broker, "005930", "KRX")
            or type(quote.last) is not Decimal or quote.last != Decimal("71000")
            or quote.volume != (None if broker in ("db", "toss") else 0)):
        raise ValueError
    return "pass"


def _deny_sockets(event, args):
    if event.startswith("socket."):
        raise RuntimeError("socket access disabled")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid options. See --help. Never supply credentials.\n")


def main() -> int:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--broker", choices=tuple(_ROUTES))
    parser.add_argument("--environment", choices=("paper", "live"),
                        help="fixture environment only")
    parser.add_argument("--json", action="store_true", help="emit JSON Lines on stdout")
    args = parser.parse_args()
    statuses = []
    for broker in (args.broker,) if args.broker else _ROUTES:
        for environment in (args.environment,) if args.environment else ("paper", "live"):
            record = dict(mode="offline", broker=broker, environment=environment)
            try:
                status = _check(broker, environment)
            except Exception as exc:
                status = "failed"
                record.update(asdict(diagnose(exc)))
            statuses.append(status)
            record["status"] = status
            if args.json:
                print(json.dumps(record, sort_keys=True))
            else:
                print(" ".join(f"{k}={v}" for k, v in record.items() if v is not None))
    return 1 if "failed" in statuses else (0 if "pass" in statuses else 2)


if __name__ == "__main__":
    sys.addaudithook(_deny_sockets)
    sys.exit(main())
