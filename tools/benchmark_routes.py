"""Offline session route benchmark. No sockets, token issuance or market reads."""

import json
import platform
import statistics
import sys
from datetime import UTC
from timeit import Timer

import ktradelink as kt
from ktradelink.engine import BrokerEngine


def _deny_io(event: str, args: object) -> None:
    if event.startswith("socket."):
        raise RuntimeError("unexpected network")


def run(*, repeats: int = 7, calls: int = 2000) -> dict[str, object]:
    """Median ns per complete selection. Include the engine's lock and checks."""
    rows: dict[str, float] = {}
    for environment, brokers in (
        ("paper", ("kis", "kiwoom")),
        ("live", ("kis", "kiwoom", "ls", "db", "toss", "meritz")),
    ):
        with BrokerEngine(environment=environment) as engine:
            for broker in brokers:
                engine.add_broker(
                    broker, credentials=kt.Credentials("SYNTHETIC", "SYNTHETIC"),
                    kis_expiry_timezone=UTC if broker == "kis" else None,
                )

            def select(brokers=brokers, environment=environment, engine=engine) -> None:
                for name in brokers:
                    client = engine._client(name, "fetch_ticker")
                    if (client.broker != name or client.environment != environment
                            or client.network_enabled):
                        raise RuntimeError("wrong route")

            benchmark = Timer(select)
            benchmark.timeit(50)
            times = benchmark.repeat(repeats, calls)
            rows[environment] = round(statistics.median(times) * 1e9 / calls, 1)
    return {"python": platform.python_version(), "repeats": repeats, "calls": calls,
            "median_ns_per_group": rows}


if __name__ == "__main__":
    sys.addaudithook(_deny_io)
    print(json.dumps(run(), sort_keys=True))
