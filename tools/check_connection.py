"""Standalone, synthetic broker-engine preflight. No credentials or live mode."""

import argparse
import json
import ssl
import sys
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import NamedTuple
from urllib.parse import urlencode
from uuid import uuid4

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink.diagnostics import diagnose
from ktradelink.engine import BrokerEngine
from ktradelink.models import Ticker

# This matrix is independent of discovery. A newly admitted route must
# acquire an explicit synthetic case before it can pass this check.
_ROUTES: dict[str, dict[str, tuple[str, int | None]]] = {
    "kis": {"paper": ("openapivts.koreainvestment.com", 29443),
            "live": ("openapi.koreainvestment.com", 9443)},
    "kiwoom": {"paper": ("mockapi.kiwoom.com", None), "live": ("api.kiwoom.com", None)},
    "ls": {"live": ("openapi.ls-sec.co.kr", 8080)},
    "db": {"live": ("openapi.dbsec.co.kr", 8443)},
    "toss": {"live": ("openapi.tossinvest.com", None)},
    "meritz": {"live": ("openapi.imeritz.com", 9443)},
}
_OFFSET = timezone(timedelta(hours=9))  # synthetic KIS clock only
_TOKENS: dict[str, dict[str, object]] = {
    "kis": {},
    "kiwoom": dict(return_code=0),
    "ls": dict(expires_in=86400, scope="oob"),
    "db": dict(expires_in=86400, scope="oob"),
    "toss": dict(expires_in=86400),
    "meritz": dict(scope="login", expires_in="3600"),
}
_QUOTES = {
    "kis": dict(rt_cd="0", output=dict(stck_shrn_iscd="005930", stck_prpr="71000", acml_vol="0")),
    "kiwoom": dict(return_code=0, stk_cd="005930", cur_prc="71000", trde_qty="0"),
    "ls": dict(rsp_cd="00000", t1102OutBlock=dict(shcode="005930", price=71000, volume=0)),
    "db": dict(rsp_cd="00000", Out=dict(Prpr="71000")),
    "meritz": dict(rsp_cd="0000", data=dict(shrn_iscd="005930", stck_prpr=71000, acml_vol=0)),
    "toss": dict(result=[dict(symbol="005930", lastPrice="71000", currency="KRW")]),
}


class _Expected(NamedTuple):
    method: str
    target: str
    headers: dict[str, str]
    body: bytes | None


# Every broker but Kiwoom gets these (ADR 0044).
_NAMED = {"accept": "*/*", "user-agent": "python-http-client/3"}


def _token_request(broker: str, key: str, secret: str) -> _Expected:
    # Independent fixture values. Do not derive the expected wire from the planner.
    fields = {"grant_type": "client_credentials"}
    if broker in ("kis", "kiwoom"):
        fields["appkey"] = key
        fields["appsecret" if broker == "kis" else "secretkey"] = secret
        path = "/oauth2/tokenP" if broker == "kis" else "/oauth2/token"
        return _Expected("POST", path, {"content-type": "application/json;charset=UTF-8"} | (
                             _NAMED if broker == "kis" else {}),
                         json.dumps(fields, separators=(",", ":")).encode())
    if broker in ("ls", "db"):
        fields.update(appkey=key, appsecretkey=secret, scope="oob")
    elif broker in ("toss", "meritz"):
        fields.update(client_id=key, client_secret=secret)
        if broker == "meritz":
            fields["scope"] = "login"
    else:
        raise ValueError
    headers = {"content-type": "application/x-www-form-urlencoded"} | _NAMED
    return _Expected("POST", "/oauth2/token", headers, urlencode(fields).encode("ascii"))


def _quote_request(broker: str, key: str, secret: str, token: str) -> _Expected:
    headers = {"authorization": f"Bearer {token}"} | ({} if broker == "kiwoom" else _NAMED)
    if broker == "kis":
        headers.update(tr_id="FHKST01010100", custtype="P", tr_cont="", appkey=key, appsecret=secret)
        return _Expected("GET", "/uapi/domestic-stock/v1/quotations/inquire-price"
                         "?FID_COND_MRKT_DIV_CODE=J&FID_INPUT_ISCD=005930", headers, None)
    if broker == "kiwoom":
        headers.update({"api-id": "ka10001", "content-type": "application/json;charset=UTF-8"})
        return _Expected("POST", "/api/dostk/stkinfo", headers, b'{"stk_cd":"005930"}')
    if broker == "ls":
        headers["content-type"] = "application/json; charset=utf-8"
        headers.update(tr_cd="t1102", tr_cont="N", tr_cont_key="", mac_address="")
        return _Expected("POST", "/stock/market-data", headers,
                         b'{"t1102InBlock":{"shcode":"005930","exchgubun":"K"}}')
    if broker == "db":
        headers["content-type"] = "application/json; charset=utf-8"
        headers.update(cont_yn="N", cont_key="")
        return _Expected("POST", "/api/v1/quote/kr-stock/inquiry/price", headers,
                         b'{"In":{"InputCondMrktDivCode":"J","InputIscd1":"005930"}}')
    if broker == "toss":
        return _Expected("GET", "/api/v1/prices?symbols=005930", headers, None)
    if broker == "meritz":
        headers["mac_address"] = "0" * 12
        return _Expected("GET", "/market/v1/prices?mrkt_div_code=J&iscd=005930", headers, None)
    raise ValueError


class _Replay(wire.HttpsTransport):
    """Check the two HTTPS calls against fixtures without recording actual request data."""

    def __init__(self, broker: str, environment: str):
        super().__init__(network_enabled=True, rate_limit=True)
        self.origin = _ROUTES[broker][environment]
        # Different markers catch transposed fields and exercise form escaping.
        marker = f"SYNTHETIC_{broker}_{environment}"
        self.key, self.secret, token = marker + "+K", marker + "&S=", marker + "_T"
        grant = dict(_TOKENS[broker], token_type="Bearer")
        if broker == "db":
            # A repeated local check must not collide with the process-wide DB
            # reissue history. Never reset or bypass that history for a probe.
            token += uuid4().hex
        if broker in ("kis", "kiwoom"):
            expires = datetime.now(_OFFSET) + timedelta(hours=12)
            if broker == "kis":
                grant["access_token_token_expired"] = expires.strftime("%Y-%m-%d %H:%M:%S")
            else:
                grant["expires_dt"] = expires.strftime("%Y%m%d%H%M%S")
        grant["token" if broker == "kiwoom" else "access_token"] = token
        self.expected = [
            (_token_request(broker, self.key, self.secret), grant),
            (_quote_request(broker, self.key, self.secret, token), _QUOTES[broker]),
        ]
        self.writes = 0
        self.mismatch: tuple[str, str] | None = None

    def _open_https(self, host, *, port, timeout, context):
        stage = "token" if len(self.expected) == 2 else "quote"

        def require(condition: bool, code: str) -> None:
            if not condition:
                if self.mismatch is None:
                    self.mismatch = (stage, code)
                raise ValueError

        require(bool(self.expected), "unexpected_connection")
        require((host, port) == self.origin, "origin_mismatch")
        require(context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname,
                "tls_policy_mismatch")
        expected, payload = self.expected.pop(0)
        written = False

        def request(verb, target, *, body, headers):
            nonlocal written
            require(not written, "unexpected_write")
            require((verb, target) == (expected.method, expected.target), "target_mismatch")
            require(headers == expected.headers, "headers_mismatch")
            require(body == expected.body, "body_mismatch")
            written = True
            self.writes += 1

        def response():
            require(written, "response_before_write")
            echo = {k: v for k, v in expected.headers.items() if k in ("tr_id", "api-id")}
            data = json.dumps(payload).encode()
            echo["content-length"] = str(len(data))
            return SimpleNamespace(status=200, length=None, getheader=echo.get,
                                   getheaders=lambda: list(echo.items()),
                                   read=lambda limit: data[:limit])

        return SimpleNamespace(connect=lambda: None, close=lambda: None, sock=None,
                               request=request, getresponse=response)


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
    with BrokerEngine(environment=environment) as engine:
        engine.add_broker(
            broker, credentials=kt.Credentials(
                replay.key, replay.secret,
                meritz_mac_address="0" * 12 if broker == "meritz" else None,
            ),
            allow_network=True, accept_unverified=True,
            kis_expiry_timezone=_OFFSET if broker == "kis" else None,
            db_production_key_acknowledged=broker == "db",
            db_no_prior_token_acknowledged=broker == "db",
        )
        # Bind the mock to this client for its entire lifetime. A worker can
        # outlive a timeout, so a temporary module patch cannot isolate it.
        engine._client(broker, "fetch_ticker")._transport = replay
        try:
            quote = engine.fetch_ticker(broker, "005930")
        except kt.KTradeLinkError:
            if replay.mismatch is None:
                raise
        if replay.mismatch is not None:
            # Even a later successful write cannot erase an earlier mismatch.
            raise _Mismatch(*replay.mismatch)
    if (replay.expected or replay.writes != 2 or type(quote) is not Ticker
            or (quote.broker, quote.symbol, quote.venue) != (broker, "005930", "KRX")
            or type(quote.last) is not Decimal or quote.last != Decimal("71000")
            or quote.volume != (None if broker in ("db", "toss") else 0)):
        raise ValueError
    return "pass"


class _Mismatch(Exception):
    def __init__(self, stage: str | None, code: str):
        self.stage = stage
        self.code = code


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
            except _Mismatch as exc:
                status = "failed"
                record.update(category="contract", stage=exc.stage, delivery="not_sent", code=exc.code)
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
