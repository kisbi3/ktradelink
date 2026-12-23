"""Lets a cancelled stream opening stop its requests before they are written (ADR 0051).

The opening of a stream sends ordinary quote and token requests. They cross several
layers and sometimes another thread, so the signal travels with the context.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from ktradelink.errors import ClientClosed

_GIVEN_UP: ContextVar[Callable[[], bool] | None] = ContextVar("ktradelink_given_up", default=None)


@contextmanager
def until(given_up: Callable[[], bool] | None) -> Iterator[None]:
    """Requests made inside are not written any more once ``given_up()`` is true."""
    before = _GIVEN_UP.set(given_up)
    try:
        yield
    finally:
        _GIVEN_UP.reset(before)


def signal() -> Callable[[], bool] | None:
    """What a helper thread passes to ``until()``."""
    return _GIVEN_UP.get()


def given_up() -> bool:
    signal = _GIVEN_UP.get()
    return signal is not None and signal()


def check_wanted() -> None:
    if given_up():
        raise ClientClosed("stream_closed", stage="stream")
