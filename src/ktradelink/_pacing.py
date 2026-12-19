"""Non-blocking, per-client write admission. Intervals are SDK policy."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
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
        extra_groups: dict[str, tuple[str, ...]] = {"db": ("hoga",), "toss": ("stocks",)}
        self._slots = {
            (broker, environment, group): (context.Lock(), context.RawValue("q", 0))
            for broker in _QUOTE_MS
            for environment in ("live", "paper")
            for group in ("token", "quote", *extra_groups.get(broker, ()))
        }

    def allows(self, broker: str, environment: str, purpose: str, path: str,
               *, reserve: bool = False) -> bool:
        with self._admission(broker, environment, purpose, path, reserve=reserve) as allowed:
            return allowed

    @contextmanager
    def _admission(self, broker: str, environment: str, purpose: str, path: str,
                   *, reserve: bool) -> Iterator[bool]:
        """Try once. The caller chooses how long to retain an admitted slot."""
        group, interval = _policy(broker, environment, purpose, path)
        lock, deadline = self._slots[broker, environment, group]
        # Fail closed even if another process exits while owning a slot.
        acquired = False
        try:
            acquired = lock.acquire(False)
            if acquired:
                now = monotonic_ns()
                if now >= deadline.value:
                    if reserve:
                        deadline.value = now + interval * 1_000_000
                    yield True
                    return
        finally:
            if acquired:
                lock.release()
        # A refusal must not extend an earlier reservation through socket cleanup.
        yield False
