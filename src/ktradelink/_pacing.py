"""Non-blocking, per-client write admission. Intervals are SDK policy."""

import threading
from time import monotonic_ns

# See docs/brokers/market-data-controls-2026-12-19.md. No global quota claim.
_QUOTE_MS = {"kis": 56, "kiwoom": 334, "ls": 100, "db": 200, "toss": 67, "meritz": 100}


def _policy(broker: str, environment: str, purpose: str, path: str) -> tuple[str, int]:
    if purpose == "token":
        # Prevent immediate repeat issuance even after an ambiguous token write.
        return "token", {"kis": 60_000, "db": 60_000, "toss": 200}.get(broker, 1_000)
    if broker == "toss" and path == "/api/v1/stocks/all":
        return "stocks", 1_000
    if broker == "db" and path == "/api/v1/quote/kr-stock/inquiry/orderbook":
        return "hoga", 334
    if broker == "kis" and environment == "paper":
        return "quote", 1_000
    return "quote", _QUOTE_MS[broker]


class WritePacer:
    """Peek before auth/TLS. Atomically reserve at the final write boundary."""

    def __init__(self):
        self._lock = threading.Lock()
        self._next_ns: dict[str, int] = {}

    def allows(self, broker: str, environment: str, purpose: str, path: str,
               *, reserve: bool = False) -> bool:
        group, interval = _policy(broker, environment, purpose, path)
        with self._lock:
            now = monotonic_ns()
            if now < self._next_ns.get(group, 0):
                return False
            if reserve:
                self._next_ns[group] = now + interval * 1_000_000
            return True
