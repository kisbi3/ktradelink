"""Non-blocking, per-client write admission. Intervals are SDK policy."""

import threading
from contextlib import ExitStack
from time import monotonic_ns

# See docs/brokers/market-data-controls-2026-12-19.md. No global quota claim.
_QUOTE_MS = {"kis": 56, "kiwoom": 334, "ls": 100, "db": 200, "toss": 67, "meritz": 100}


def _policy(broker: str, environment: str, purpose: str, path: str) -> tuple[str, int]:
    if purpose == "token":
        # Prevent immediate repeat issuance even after an ambiguous token write.
        return "token", {"kis": 60_000, "db": 60_000, "toss": 200}.get(broker, 1_000)
    if broker == "toss" and path == "/api/v1/stocks/all":
        return "stocks", 1_000
    if broker == "kiwoom" and path == "/api/dostk/ordr":
        return "order", 334  # An order must not be refused because a quote was just read.
    if broker == "kiwoom" and path.startswith("/api/us/"):
        return {"/api/us/chart": "us_chart", "/api/us/acnt": "us_account",
                "/api/us/ordr": "us_order"}.get(path, "us_quote"), 1_200
    if broker == "ls" and path == "/overseas-stock/chart":
        return "us_chart", 1_000
    if broker == "db" and path.startswith("/api/v1/quote/overseas-stock/"):
        return ("us_chart", 250) if "/chart/" in path else ("us_quote", 500)
    if broker == "toss" and path in ("/api/v1/stocks", "/api/v1/candles"):
        return ("stock", 200) if path.endswith("/stocks") else ("chart", 50)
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


class SharedRequestBudget:
    """Optional admission clock shared by cooperating engines on the same host.

    Create once in the parent and pass it when starting child processes. Only
    monotonic deadlines and locks are shared, never a client, key or token.
    One budget covers all participating keys per broker/environment/group.
    A token write holds its slot until the transport finishes, even when
    the interval expires or the caller stops waiting first.
    """

    __slots__ = ("_slots",)

    def __init__(self) -> None:
        # Spawn-context locks also work with fork. Creating a default engine
        # allocates no IPC objects and does not choose a global start method.
        from multiprocessing import get_context

        context = get_context("spawn")
        extra_groups: dict[str, tuple[str, ...]] = {
            "db": ("hoga", "us_quote", "us_chart"), "toss": ("stocks", "stock", "chart"),
            "ls": ("us_chart",), "kiwoom": ("order", "us_quote", "us_chart", "us_account", "us_order")}
        self._slots = {
            (broker, environment, group): (context.Lock(), context.RawValue("q", 0))
            for broker in _QUOTE_MS
            for environment in ("live", "paper")
            for group in ("token", "quote", *extra_groups.get(broker, ()))
        }

    def allows(self, broker: str, environment: str, purpose: str, path: str,
               *, reserve: bool = False) -> bool:
        with ExitStack() as scope:
            return self._try_admit(scope, broker, environment, purpose, path, reserve=reserve)

    def _try_admit(self, scope: ExitStack, broker: str, environment: str,
                   purpose: str, path: str, *, reserve: bool) -> bool:
        """Try once inside a cleanup scope that the caller has already entered."""
        group, interval = _policy(broker, environment, purpose, path)
        lock, deadline = self._slots[broker, environment, group]
        acquired = False

        def release() -> None:
            if acquired:
                lock.release()

        # Register before acquiring. An interrupted context entry can otherwise
        # keep the lock alive for as long as the caller retains the traceback.
        scope.callback(release)
        acquired = lock.acquire(False)
        if not acquired:
            return False
        now = monotonic_ns()
        if now < deadline.value:
            return False
        if reserve:
            deadline.value = now + interval * 1_000_000
        return True
