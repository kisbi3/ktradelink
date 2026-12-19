"""Run synthetic ticker scenarios in memory. No network mode or credential input."""

import argparse
import json
import sys
from typing import Never

from ktradelink._offline_session import FailureKind
from ktradelink._request_plan import QuotePlanUnavailable
from ktradelink._simulator import BROKERS, Fault, QuoteSimulator, Step

# Each tuple specifies an explicit read, expected outcome and number of
# synthetic issuance attempts. Each scenario starts with an empty cache.
_COLD = (Step(), "ok", 1)
_SCRIPTS = {
    "reuse": (_COLD, (Step(), "ok", 0), (Step(advance_ms=60_000), "ok", 1)),
    "auth-denied": ((Step(Fault.AUTH_DENIED), "auth_denied", 1),),
    "auth-disconnect": ((Step(Fault.AUTH_DISCONNECT), "disconnect", 1),),
    "auth-timeout": ((Step(auth_ms=5000), FailureKind.TIMEOUT.value, 1),),
    "quote-timeout": ((Step(auth_ms=3000, quote_ms=2000), FailureKind.TIMEOUT.value, 1),),
    "disconnect": ((Step(Fault.DISCONNECT), "disconnect", 1),),
    "malformed": ((Step(Fault.MALFORMED), FailureKind.DECODER.value, 1),),
    "mismatch": ((Step(Fault.MISMATCH), FailureKind.CONTEXT_MISMATCH.value, 1),),
    "unauthorized": (_COLD, (Step(Fault.UNAUTHORIZED), FailureKind.UNAUTHORIZED.value, 0), _COLD),
    "throttled": ((Step(Fault.THROTTLED), FailureKind.RATE_LIMITED.value, 1),),
    "unavailable": ((Step(Fault.UNAVAILABLE), FailureKind.SERVER.value, 1),),
}


def _check(broker: str, template: str, scenario: str) -> dict[str, str | int]:
    record: dict[str, str | int] = {
        "mode": "offline", "broker": broker, "template": template, "scenario": scenario,
    }
    try:
        simulator = QuoteSimulator(broker, environment=template)
    except QuotePlanUnavailable:
        record["status"] = "blocked" if _blocked(broker, template) else "failed"
        return record
    if _blocked(broker, template):
        record["status"] = "failed"
        return record
    auth = quotes = elapsed = 0
    outcomes = []
    stages = []
    delivery = []
    status = "pass"
    for step, expected, issuances in _SCRIPTS[scenario]:
        event = simulator.read(step)
        outcomes.append(event.outcome)
        stages.append(event.stage)
        delivery.append(event.delivery.value)
        elapsed += event.elapsed_ms
        auth += event.auth_attempts
        quotes += event.quote_attempts
        if (event.outcome != expected or event.auth_attempts != issuances
                or event.quote_attempts != int(not scenario.startswith("auth-"))
                or (event.quote is not None) != (expected == "ok")):
            status = "failed"
            break
    record.update(status=status, outcomes=",".join(outcomes), auth_attempts=auth,
                  stages=",".join(stages), delivery=",".join(delivery),
                  quote_attempts=quotes, elapsed_ms=elapsed)
    return record


def _blocked(broker: str, template: str) -> bool:
    return template == "paper" and broker not in ("kis", "kiwoom")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.exit(2, "Invalid simulation options. Use --help. Do not provide keys.\n")


def _deny_sockets(event: str, args: tuple[object, ...]) -> None:
    if event.startswith("socket."):
        raise RuntimeError("simulation is offline")


def main() -> int:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--broker", choices=BROKERS)
    parser.add_argument("--template", choices=("live", "paper"), default="live",
                        help="offline request shape only")
    parser.add_argument("--scenario", choices=(*_SCRIPTS, "all"), default="reuse")
    parser.add_argument("--json", action="store_true", help="emit JSON Lines")
    args = parser.parse_args()
    statuses = set()
    for broker in (args.broker,) if args.broker else BROKERS:
        for scenario in _SCRIPTS if args.scenario == "all" else (args.scenario,):
            try:
                record = _check(broker, args.template, scenario)
            except Exception:
                print("Simulation failed. Check the local installation.", file=sys.stderr)
                return 1
            statuses.add(record["status"])
            if args.json:
                print(json.dumps(record, sort_keys=True))
            else:
                print(" ".join(f"{k}={v}" for k, v in record.items()))
    return 1 if "failed" in statuses else (0 if "pass" in statuses else 2)


if __name__ == "__main__":
    sys.addaudithook(_deny_sockets)
    sys.exit(main())
