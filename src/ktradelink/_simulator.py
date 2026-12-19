"""In-process ticker scenarios. Synthetic leases and time, no sockets or keys."""

import json
from dataclasses import dataclass, field
from enum import Enum

from ktradelink._offline_session import (
    CredentialScope,
    FailureKind,
    FakeCredentialProvider,
    FakeResponse,
    FakeTransport,
    FixtureOutcome,
    OfflineSessionError,
    TransportPolicy,
    execute_offline_quote,
)
from ktradelink._request_plan import plan_ticker_request
from ktradelink.errors import DeliveryState
from ktradelink.models import Ticker

BROKERS = ("kis", "kiwoom", "ls", "db", "toss", "meritz")


def _quote_body(broker: str, symbol: str) -> str:
    """Synthetic decoder inputs following the six-broker ticker evidence ledger."""
    payload: dict[str, object]
    if broker == "kis":
        payload = {"rt_cd": "0", "output": {
            "stck_shrn_iscd": symbol, "stck_prpr": "71000", "acml_vol": "0",
        }}
    elif broker == "kiwoom":
        payload = {"return_code": 0, "stk_cd": symbol, "cur_prc": "71000", "trde_qty": "0"}
    elif broker == "ls":
        payload = {"rsp_cd": "00000", "t1102OutBlock": {
            "shcode": symbol, "price": 71000, "volume": 0,
        }}
    elif broker == "db":
        payload = {"rsp_cd": "00000", "Out": {"Prpr": "71000"}}
    elif broker == "toss":
        payload = {"result": [{"symbol": symbol, "lastPrice": "71000", "currency": "KRW"}]}
    elif broker == "meritz":
        payload = {"rsp_cd": "0000", "data": {
            "shrn_iscd": symbol, "stck_prpr": "71000", "acml_vol": "0",
        }}
    else:
        raise ValueError("unknown simulator broker")
    return json.dumps(payload, separators=(",", ":"))


class Fault(Enum):
    NONE = "none"
    AUTH_DENIED = "auth_denied"
    AUTH_DISCONNECT = "auth_disconnect"
    DISCONNECT = "disconnect"
    MALFORMED = "malformed"
    MISMATCH = "mismatch"
    UNAUTHORIZED = "unauthorized"
    THROTTLED = "throttled"
    UNAVAILABLE = "unavailable"


# Generic injected HTTP outcomes. No claim that a particular gateway emits them.
_HTTP = {Fault.UNAUTHORIZED: 401, Fault.THROTTLED: 429, Fault.UNAVAILABLE: 503}


@dataclass(frozen=True, slots=True)
class Step:
    """One explicit read after a gap. Delays are integer virtual milliseconds."""

    fault: Fault = Fault.NONE
    advance_ms: int = 0
    auth_ms: int = 1
    quote_ms: int = 1

    def __post_init__(self) -> None:
        if type(self.fault) is not Fault or any(
            type(ms) is not int or ms < 0 for ms in (self.advance_ms, self.auth_ms, self.quote_ms)
        ):
            raise ValueError("invalid simulation step")


@dataclass(frozen=True, slots=True)
class Observation:
    """Delivery describes the simulated final stage only. No actual bytes are sent."""

    stage: str
    outcome: str
    delivery: DeliveryState
    auth_attempts: int
    quote_attempts: int
    elapsed_ms: int
    quote: Ticker | None = field(default=None, repr=False)


class QuoteSimulator:
    """One isolated synthetic fixture scope. Call read once per scripted step."""

    def __init__(self, broker: str, *, environment: str, symbol: str = "005930",
                 timeout_ms: int = 5000, lifetime_ms: int = 60_000):
        if type(lifetime_ms) is not int or lifetime_ms <= 0:
            raise ValueError("invalid simulation lifetime")
        self._plan = plan_ticker_request(broker, symbol, venue="KRX", environment=environment)
        self._scope = CredentialScope(broker, environment, 0)
        self._provider = FakeCredentialProvider()
        self._budget = TransportPolicy(timeout_ms=timeout_ms).timeout_ms
        self._lifetime = lifetime_ms
        self._now = 0

    def read(self, step: Step = Step()) -> Observation:
        """Spend one shared budget on at most one issuance and one quote. No retries."""
        if type(step) is not Step:
            raise ValueError("invalid simulation step")
        start = self._now + step.advance_ms
        try:
            lease = self._provider.get(self._scope, now_ms=start)
        except OfflineSessionError as error:
            if error.kind is not FailureKind.CREDENTIAL_UNAVAILABLE:
                raise
            lease = None
        issued = int(lease is None)
        if lease is None:
            self._now = start + min(step.auth_ms, self._budget)
            if step.auth_ms >= self._budget:
                return Observation("token", FailureKind.TIMEOUT.value, DeliveryState.UNKNOWN,
                                   1, 0, self._budget)
            if step.fault is Fault.AUTH_DISCONNECT:
                return Observation("token", "disconnect", DeliveryState.UNKNOWN, 1, 0, step.auth_ms)
            if step.fault is Fault.AUTH_DENIED:
                return Observation("token", "auth_denied", DeliveryState.RESPONSE_RECEIVED,
                                   1, 0, step.auth_ms)
            lease = self._provider.issue(self._scope, now_ms=self._now, lifetime_ms=self._lifetime)
        else:
            if step.fault in (Fault.AUTH_DENIED, Fault.AUTH_DISCONNECT):
                raise ValueError("auth fault requires a cold lease")
            self._now = start

        quote_start = self._now
        remaining = self._budget - (quote_start - start)
        self._now += min(remaining, step.quote_ms)
        elapsed = self._now - start
        if step.quote_ms >= remaining or step.fault is Fault.DISCONNECT:
            reason = FailureKind.TIMEOUT.value if step.quote_ms >= remaining else "disconnect"
            return Observation("quote", reason, DeliveryState.UNKNOWN, issued, 1, elapsed)

        plan = self._plan
        if step.fault is Fault.MISMATCH:
            # Bind the fixture to a different request, even on routes without
            # a documented echo. This never invents a broker response field.
            other = "000660" if plan.symbol == "005930" else "005930"
            plan = plan_ticker_request(plan.broker, other, venue=plan.venue,
                                       environment=plan.environment)
        body = "{" if step.fault is Fault.MALFORMED else _quote_body(plan.broker, plan.symbol)
        response = FakeResponse(plan, lease, _HTTP.get(step.fault, 200), body,
                                FixtureOutcome.SUCCESS, step.quote_ms)
        transport = FakeTransport((response,))
        try:
            quote = execute_offline_quote(
                self._plan, self._scope, self._provider, transport, now_ms=quote_start,
                policy=TransportPolicy(timeout_ms=remaining),
            )
        except OfflineSessionError as error:
            return Observation("quote", error.kind.value, DeliveryState.RESPONSE_RECEIVED,
                               issued, transport.calls, elapsed)
        return Observation("quote", "ok", DeliveryState.RESPONSE_RECEIVED, issued,
                           transport.calls, elapsed, quote)
