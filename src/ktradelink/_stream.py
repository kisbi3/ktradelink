"""One read-only connection to a real-time quote server (ADR 0051).

A thread with its own event loop owns the connection, answers the server's pings
and puts events into a bounded buffer. Only the same subscriptions are ever sent
again. The asyncio client of ``websockets`` is used on purpose: over TLS, its
threaded client sometimes never saw an answer (ADR 0051).
"""

import asyncio
import json
import logging
import re
import socket
import ssl
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from typing import Any, Never, Self, SupportsIndex

from ktradelink._stream_wire import (
    Answer,
    StreamPlan,
    is_ping,
    read_kiwoom,
    read_meritz,
    requests,
)
from ktradelink._wire_json import parse_wire_json
from ktradelink.errors import (
    AuthenticationError,
    BrokerRejected,
    BrokerUnavailable,
    ClientClosed,
    DeliveryState,
    KTradeLinkError,
    RateLimitExceeded,
    ResponseSchemaError,
    TransportError,
    UnsupportedCapability,
)
from ktradelink.models.stream import StreamEvent, StreamGap

BACKOFF_S = (2.0, 4.0, 8.0)
STEADY_S = 60.0  # A connection that lasted this long earns new attempts.
ANSWER_S = 10.0
CONNECT_S = 10.0
_WAIT_SLICE_S = 0.5  # An endless wait cannot be interrupted with Ctrl+C on Windows.
_DETAIL = re.compile(r"[A-Za-z0-9_]{1,40}: [A-Za-z]{1,40}")
# Messages contain the token, so the library's own log stays off.
_SILENT = logging.Logger("ktradelink.stream", logging.CRITICAL + 1)
_SILENT.disabled = True
_RETRYABLE = (TransportError, BrokerUnavailable)


class _Lost(Exception):
    """The connection ended. ``code`` is the server's closing code, if it sent one."""

    def __init__(self, code: int | None):
        self.code = code
        super().__init__("connection lost")


def _tls() -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs(ssl.Purpose.SERVER_AUTH)
    return context


def _keep_alive(sock: Any) -> None:
    """Notice a dead line without judging a quiet one."""
    if sock is None:
        return
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for name, seconds in (("TCP_KEEPIDLE", 30), ("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 3)):
        option = getattr(socket, name, None)
        if option is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, option, seconds)
            except OSError:
                pass  # The system's own interval stays.


class Link:
    """A thin cover over a ``websockets`` connection that lets no message text out."""

    def __init__(self, connection: Any, closed_error: type[Exception]):
        self._ws = connection
        self._closed_error = closed_error

    async def send(self, text: str) -> None:
        try:
            await self._ws.send(text)
        except self._closed_error as error:
            code = _code(error)
        except Exception:
            code = None
        else:
            return
        raise _Lost(code)

    async def receive(self) -> str:
        try:
            message = await self._ws.recv()
        except self._closed_error as error:
            code = _code(error)
        except Exception:
            code = None
        else:
            if type(message) is not str:
                raise ValueError("root: InvalidEnvelope")
            return message
        raise _Lost(code)

    async def close(self) -> None:
        try:
            await self._ws.close()
        except Exception:
            pass


async def open_link(host: str, port: int, path: str) -> Link:
    """Connect once, without a proxy from the environment and without following a redirect."""
    try:
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed, InvalidStatus
    except ImportError:
        raise UnsupportedCapability("websockets_not_installed", stage="stream") from None

    class Once(connect):
        def process_redirect(self, exc: Exception) -> Exception:
            return exc

    reason, detail = "stream_connect_failed", None
    try:
        connection = await Once(
            f"wss://{host}:{port}{path}", ssl=_tls(), server_hostname=host, proxy=None,
            compression=None, ping_interval=None, open_timeout=CONNECT_S, close_timeout=2,
            max_size=2**20, logger=_SILENT)
        _keep_alive(connection.transport.get_extra_info("socket"))
        return Link(connection, ConnectionClosed)
    except InvalidStatus as error:
        detail = f"status: {int(error.response.status_code)}"
    except ssl.SSLError:
        reason = "tls_handshake_failed"
    except Exception:
        pass
    raise TransportError(reason, stage="stream", detail=detail)


def _code(error: Any) -> int | None:
    frame = error.rcvd
    return None if frame is None else int(frame.code)


class QuoteStream:
    """Trades and order books as they arrive. Use ``BrokerClient.stream()``.

    Iterate over it, or call ``read(timeout)``. It ends when it is closed, and it raises
    when it cannot go on. A lost connection is made again up to three times,
    always after a ``StreamGap``.
    """

    __slots__ = ("_plan", "_token", "_on_end", "_buffer", "_size", "_dropped", "_ready", "_stop",
                 "_link", "_thread", "_failure", "_ended", "_last_ms", "_notify", "_ignored", "_lost_gap",
                 "_opened", "_up", "_loop", "_task")

    def __init__(self, plan: StreamPlan, token: Callable[[], str], *, buffer: int,
                 on_end: Callable[["QuoteStream"], None]):
        self._plan, self._token, self._on_end = plan, token, on_end
        self._buffer: deque[StreamEvent] = deque()
        self._size = buffer
        self._dropped = 0
        self._lost_gap = False
        self._ignored = 0
        self._ready = threading.Condition()
        self._stop = threading.Event()
        self._opened = threading.Event()  # The first attempt ended, either way.
        self._up = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None
        self._link: Link | None = None
        self._failure: tuple[type[KTradeLinkError], str, DeliveryState, str | None,
                             str | None] | None = None
        self._ended = False
        self._last_ms: int | None = None
        self._notify: Callable[[], None] | None = None
        self._thread: threading.Thread | None = None

    def __repr__(self) -> str:
        return (f"QuoteStream(broker={self._plan.broker!r}, subscriptions={len(self._plan.topics)}, "
                f"closed={self.closed})")

    def __reduce_ex__(self, protocol: SupportsIndex) -> Never:
        raise TypeError("QuoteStream cannot be pickled or copied")

    @property
    def closed(self) -> bool:
        """Whether no more events can arrive. Events already received can still be read."""
        return self._ended

    @property
    def last_received_at(self) -> int | None:
        """When the last trade or book arrived, in UTC milliseconds. An open stream can be silent."""
        return self._last_ms

    @property
    def ignored(self) -> int:
        """Messages that were neither a trade nor a book, such as expected prices."""
        return self._ignored

    # --- the caller's side

    def read(self, timeout: float | None = None) -> StreamEvent | None:
        """The next event, or ``None`` when ``timeout`` seconds passed without one."""
        if timeout is not None and (type(timeout) not in (int, float) or not timeout >= 0):
            raise ValueError("timeout must be None or a number of seconds")
        end = None if timeout is None else time.monotonic() + timeout
        with self._ready:
            while True:
                event = self._next()
                if event is not None:
                    return event
                left = _WAIT_SLICE_S if end is None else min(_WAIT_SLICE_S, end - time.monotonic())
                if left <= 0:
                    return None
                self._ready.wait(left)

    def _next(self) -> StreamEvent | None:
        """Under the lock: the next event, ``None`` for nothing yet, or the final error."""
        if self._dropped or self._lost_gap:
            gap = StreamGap("connection_lost" if self._lost_gap else "buffer_full", self._dropped)
            self._dropped, self._lost_gap = 0, False
            return gap
        if self._buffer:
            return self._buffer.popleft()
        if self._failure is not None:
            cls, reason, delivery, stage, detail = self._failure
            raise cls(reason, stage=stage, delivery=delivery, detail=detail)
        if self._ended:
            raise ClientClosed("stream_closed", stage="stream")
        return None

    def __iter__(self) -> Iterator[StreamEvent]:
        return self

    def __next__(self) -> StreamEvent:
        try:
            event = self.read()
        except ClientClosed:
            event = None
        if event is None:
            raise StopIteration
        return event

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the connection and drop unread events. Safe to call more than once."""
        with self._ready:
            self._stop.set()
            loop, task = self._loop, self._task
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass  # It has already ended.
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(5)
        with self._ready:
            self._buffer.clear()
            self._dropped, self._lost_gap = 0, False
            self._failure = None
        self._finish()

    # --- the connection's side

    def start(self) -> Self:
        """Return once every subscription is accepted. A refusal is raised here."""
        self._thread = threading.Thread(target=self._run, name="ktradelink-stream", daemon=True)
        try:
            self._thread.start()
            while not self._opened.wait(_WAIT_SLICE_S):
                pass
        except BaseException:
            self.close()
            raise
        if self._up:
            return self
        failure = self._failure
        self.close()
        if failure is None:
            raise ClientClosed("stream_closed", stage="stream")
        cls, reason, delivery, stage, detail = failure
        raise cls(reason, stage=stage, delivery=delivery, detail=detail)

    def _finish(self) -> None:
        with self._ready:
            ended, self._ended = self._ended, True
            self._ready.notify_all()
            notify = self._notify
        if not ended:
            self._on_end(self)
        if notify is not None:
            notify()

    def _push(self, event: StreamEvent) -> None:
        with self._ready:
            if len(self._buffer) >= self._size:
                if type(self._buffer.popleft()) is StreamGap:
                    self._lost_gap = True  # The gap itself must stay visible.
                else:
                    self._dropped += 1
            self._buffer.append(event)
            self._ready.notify()
            notify = self._notify
        if notify is not None:
            notify()

    async def _open(self) -> Link:
        token = self._token()  # May send one token request. No connection is open yet.
        link = self._link = await open_link(self._plan.host, self._plan.port, self._plan.path)
        for name, message in requests(self._plan, token):
            await link.send(json.dumps(message, separators=(",", ":")))
            try:
                async with asyncio.timeout(ANSWER_S):
                    await self._answered(link, name)
                    continue
            except TimeoutError:
                pass
            await link.close()
            raise TransportError("stream_answer_timeout", stage="stream", delivery=DeliveryState.UNKNOWN)
        return link

    async def _answered(self, link: Link, name: str) -> None:
        """Wait for the answer to one request. Quotes that arrive meanwhile are kept."""
        while (answer := await self._take(link, await self._receive(link))) is None:
            pass
        if answer.name != name:
            raise ResponseSchemaError("stream_answer_unexpected", stage="stream",
                                      delivery=DeliveryState.RESPONSE_RECEIVED)

    async def _receive(self, link: Link) -> str:
        try:
            return await link.receive()
        except ValueError:
            pass
        raise ResponseSchemaError("stream_message_invalid", stage="stream", detail="root: InvalidEnvelope",
                                  delivery=DeliveryState.RESPONSE_RECEIVED)

    async def _take(self, link: Link, text: str) -> Answer | None:
        """Handle one message. An accepted answer is returned, a refusal is raised."""
        if text.strip().upper() == "PING":
            await link.send(text)
            return None
        now, detail = time.time_ns() // 1_000_000, "root: InvalidEnvelope"
        try:
            root = parse_wire_json(text)
        except (ValueError, TypeError, RecursionError):
            root = None
        if is_ping(root):
            await link.send(text)  # Unchanged, as Kiwoom's own client does.
            return None
        if type(root) is dict:
            try:
                result = (read_kiwoom(self._plan, root, text, now) if self._plan.broker == "kiwoom"
                          else read_meritz(self._plan, root, now))
            except (ValueError, TypeError, ArithmeticError) as error:
                message = str(error)
                detail = message if _DETAIL.fullmatch(message) else "message: InvalidValue"
            else:
                if type(result) is Answer:
                    if not result.accepted:
                        raise self._refusal(result)
                    return result
                assert type(result) is tuple
                if result:
                    self._last_ms = now
                else:
                    self._ignored += 1
                for event in result:
                    self._push(event)
                return None
        raise ResponseSchemaError("stream_message_invalid", stage="stream", detail=detail,
                                  delivery=DeliveryState.RESPONSE_RECEIVED)

    @staticmethod
    def _refusal(answer: Answer) -> KTradeLinkError:
        cls: type[KTradeLinkError] = BrokerRejected
        reason = "stream_refused_by_broker"
        if answer.name == "LOGIN":
            cls, reason = AuthenticationError, "stream_sign_in_refused"
        elif answer.detail == "rsp_cd: WSC00110":
            cls, reason = RateLimitExceeded, "stream_session_limit"
        return cls(reason, stage="stream", detail=answer.detail, delivery=DeliveryState.RESPONSE_RECEIVED)

    def _run(self) -> None:
        failure: KTradeLinkError | None = None
        try:
            asyncio.run(self._main())
        except asyncio.CancelledError:
            pass
        except KTradeLinkError as error:
            failure = error
        except Exception:
            failure = TransportError("stream_failed", stage="stream", delivery=DeliveryState.UNKNOWN)
        if failure is not None and not self._stop.is_set():
            with self._ready:
                self._failure = (type(failure), failure.reason, failure.delivery, failure.stage,
                                 failure.detail)
        self._finish()
        self._opened.set()

    async def _main(self) -> None:
        with self._ready:
            self._loop, self._task = asyncio.get_running_loop(), asyncio.current_task()
            if self._stop.is_set():
                return
        try:
            try:
                link = await self._open()
            except _Lost:
                link = None
            if link is None:
                raise TransportError("stream_connection_lost", stage="stream",
                                     delivery=DeliveryState.RESPONSE_RECEIVED)
            self._up = True
            self._opened.set()
            attempts = 0
            while True:
                since = time.monotonic()
                self._check_takeover(await self._listen(link))
                if time.monotonic() - since >= STEADY_S:
                    attempts = 0
                self._push(StreamGap("connection_lost"))
                link, attempts = await self._reopen(attempts)
        finally:
            if self._link is not None:
                await self._link.close()

    def _check_takeover(self, code: int | None) -> None:
        """Kiwoom closes with 1000 when another connection of the account takes over.

        Coming back would throw that one out.
        """
        if self._plan.broker == "kiwoom" and code == 1000:
            raise BrokerUnavailable("stream_closed_by_broker", stage="stream",
                                    delivery=DeliveryState.RESPONSE_RECEIVED)

    async def _listen(self, link: Link) -> int | None:
        """Read until the connection ends. Return the server's closing code."""
        try:
            while True:
                await self._take(link, await self._receive(link))
        except _Lost as lost:
            return lost.code

    async def _reopen(self, attempts: int) -> tuple[Link, int]:
        while attempts < len(BACKOFF_S):
            await asyncio.sleep(BACKOFF_S[attempts])
            attempts += 1
            try:
                return await self._open(), attempts
            except _Lost as lost:
                self._check_takeover(lost.code)
            except _RETRYABLE as error:
                if error.stage != "stream":
                    raise  # A token request is never repeated.
        raise TransportError("stream_reconnect_failed", stage="stream", delivery=DeliveryState.UNKNOWN)


class AsyncQuoteStream:
    """The same stream for ``async for``. Use ``AsyncBrokerEngine.stream()``."""

    __slots__ = ("_stream", "_loop", "_arrived")

    def __init__(self, stream: QuoteStream):
        self._stream = stream
        self._loop = asyncio.get_running_loop()
        self._arrived = asyncio.Event()
        with stream._ready:
            stream._notify = self._wake

    def __repr__(self) -> str:
        return f"Async{self._stream!r}"

    @property
    def closed(self) -> bool:
        return self._stream.closed

    @property
    def last_received_at(self) -> int | None:
        return self._stream.last_received_at

    @property
    def ignored(self) -> int:
        return self._stream.ignored

    def _wake(self) -> None:
        """Called by the connection's thread after each event."""
        if not self._arrived.is_set():
            try:
                self._loop.call_soon_threadsafe(self._arrived.set)
            except RuntimeError:
                pass  # The loop is closed, so nobody is waiting.

    async def read(self, timeout: float | None = None) -> StreamEvent | None:
        """The next event, or ``None`` when ``timeout`` seconds passed without one."""
        if timeout is not None and (type(timeout) not in (int, float) or not timeout >= 0):
            raise ValueError("timeout must be None or a number of seconds")
        end = None if timeout is None else self._loop.time() + timeout
        while True:
            self._arrived.clear()
            with self._stream._ready:
                event = self._stream._next()
            if event is not None:
                return event
            left = None if end is None else end - self._loop.time()
            if left is not None and left <= 0:
                return None
            try:
                await asyncio.wait_for(self._arrived.wait(), left)
            except TimeoutError:
                return None

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> StreamEvent:
        try:
            event = await self.read()
        except ClientClosed:
            event = None
        if event is None:
            raise StopAsyncIteration
        return event

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await asyncio.to_thread(self._stream.close)
