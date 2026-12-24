"""One read-only connection to a real-time quote server (ADR 0051).

A thread with its own event loop owns the connection, answers the server's pings
and puts events into a bounded buffer. Only the same subscriptions are ever sent
again. The asyncio client of ``websockets`` is used on purpose: over TLS, its
threaded client sometimes never saw an answer (ADR 0051).
"""

import asyncio
import json
import logging
import os
import re
import socket
import ssl
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any, Never, Self, SupportsIndex

from ktradelink._stream_wire import (
    Answer,
    StreamPlan,
    Topic,
    covered,
    is_ping,
    meritz_refusal,
    read_kiwoom,
    read_meritz,
    requests,
)
from ktradelink._wanted import check_wanted, signal, until
from ktradelink._wire_json import parse_wire_json
from ktradelink.errors import (
    AuthenticationError,
    BrokerRejected,
    BrokerUnavailable,
    ClientClosed,
    DeliveryState,
    InvalidParameter,
    KTradeLinkError,
    RateLimitExceeded,
    ResponseSchemaError,
    TransportError,
    UnsupportedCapability,
)
from ktradelink.models.stream import StreamBook, StreamEvent, StreamGap, StreamTrade

BACKOFF_S = (2.0, 4.0, 8.0)
STEADY_S = 60.0  # A connection that lasted this long earns new attempts.
ANSWER_S = 10.0
CONNECT_S = 10.0
CLOSE_S = 5.0
HELD = 10_000  # Quotes that wait for the answer to their subscription.
_WAIT_SLICE_S = 0.5  # An endless wait cannot be interrupted with Ctrl+C on Windows.
_DETAIL = re.compile(r"[A-Za-z0-9_]{1,40}: [A-Za-z]{1,40}")
# Messages contain the token, so the library's own log stays off.
_SILENT = logging.Logger("ktradelink.stream", logging.CRITICAL + 1)
_SILENT.disabled = True
# Only these failures of a new connection may be followed by another attempt.
_PASSING = ("stream_connect_failed", "stream_answer_timeout")
# Closing codes of a server that goes away or has trouble. Any other one is a refusal.
# Kiwoom's 1000 is handled first. What Meritz means by 1000 is not known.
_PASSING_CODES = (1000, 1001, 1005, 1006, 1011, 1012, 1013, 1014)
# Sent by this side when a message breaks the protocol or is too large.
_BROKEN_CODES = {1002: "InvalidFrame", 1003: "InvalidFrame", 1007: "InvalidText", 1009: "TooLarge"}


_STATUS = re.compile(rb"HTTP/1\.[01] ([1-5][0-9]{2})[ \r]")
# Class, reason, delivery, stage and detail. An exception itself would keep the token alive.
_Failure = tuple[type[KTradeLinkError], str, DeliveryState, str | None, str | None]


class _Lost(Exception):
    """The connection ended.

    ``code`` is the server's closing code, if it sent one. ``broken`` says what was
    wrong with a message, when this side ended the connection for that.
    """

    def __init__(self, code: int | None = None, broken: str | None = None):
        self.code, self.broken = code, broken
        super().__init__("connection lost")


class Opening:
    """Lets another thread give up a stream that is still being opened."""

    __slots__ = ("_lock", "_cancelled", "_stream")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancelled = False
        self._stream: QuoteStream | None = None

    def cancelled(self) -> bool:
        return self._cancelled

    def attach(self, stream: "QuoteStream") -> None:
        """From here on a cancellation stops the stream itself, before it starts or after."""
        with self._lock:
            self._stream = stream
            if self._cancelled:
                stream.request_stop()

    def cancel(self) -> None:
        """Does not wait."""
        with self._lock:
            self._cancelled = True
            if self._stream is not None:
                self._stream.request_stop()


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
            return
        except self._closed_error as error:
            code, broken = _ending(error)
        except Exception:
            code, broken = None, None
        # No local name may hold the exception: its frames contain the token.
        raise _Lost(code, broken)

    async def receive(self) -> str:
        try:
            message = await self._ws.recv()
        except self._closed_error as error:
            code, broken = _ending(error)
        except UnicodeDecodeError:
            code, broken = None, "InvalidText"
        except Exception:
            code, broken = None, None
        else:
            if type(message) is str:
                return message
            code, broken = None, "InvalidFrame"
        raise _Lost(code, broken)

    async def close(self) -> None:
        try:
            await self._ws.close()
        except Exception:
            pass


async def open_link(host: str, port: int, path: str) -> Link:
    """Connect once, without a proxy from the environment and without following a redirect.

    Inside ``until()``, nothing but the closing is written once the stream is given up.
    """
    try:
        from websockets.asyncio.client import ClientConnection, connect
        from websockets.exceptions import ConnectionClosed, InvalidHandshake
        from websockets.protocol import State
    except ImportError:
        raise UnsupportedCapability("websockets_not_installed", stage="stream") from None

    given_up = signal()
    start = bytearray()  # Of the server's answer. The library drops the status of an incomplete one.

    class Watched(ClientConnection):
        def data_received(self, data: bytes) -> None:
            if len(start) < 16:
                start.extend(data[:16 - len(start)])
            super().data_received(data)

        def send_data(self) -> None:
            """The library writes everything here: the handshake, messages and the closing."""
            if given_up is not None and given_up() and self.protocol.state in (State.CONNECTING, State.OPEN):
                self.protocol.data_to_send()  # Taken out and dropped, so the closing does not send it.
                return
            super().send_data()

    class Once(connect):
        def process_redirect(self, exc: Exception) -> Exception:
            return exc

    failure: KTradeLinkError
    try:
        context = _tls()
    except Exception:
        raise TransportError("stream_connect_failed", stage="stream") from None
    check_wanted()  # Reading the certificates takes a while.
    try:
        connection = await Once(
            f"wss://{host}:{port}{path}", ssl=context, server_hostname=host, proxy=None,
            compression=None, ping_interval=None, open_timeout=CONNECT_S, close_timeout=2,
            max_size=2**20, logger=_SILENT, create_connection=Watched)
        _keep_alive(connection.transport.get_extra_info("socket"))
        return Link(connection, ConnectionClosed)
    except ssl.SSLCertVerificationError:
        failure = TransportError("tls_handshake_failed", stage="stream")
    except Exception as error:
        # An answer that arrived completely but is no valid handshake.
        failure = _failed_handshake(bytes(start), invalid=isinstance(error, InvalidHandshake)
                                    and not isinstance(error.__cause__, (EOFError, OSError)))
    raise failure


def _failed_handshake(start: bytes, *, invalid: bool) -> KTradeLinkError:
    """Judged by the first bytes of the answer, however the connection ended after them."""
    status = _STATUS.match(start)
    if status is not None and status[1] != b"101":
        return _refused_handshake(int(status[1]))
    if not start or (status is not None and not invalid):
        return TransportError("stream_connect_failed", stage="stream")  # The line was lost.
    return ResponseSchemaError("stream_message_invalid", stage="stream", detail="handshake: InvalidEnvelope",
                               delivery=DeliveryState.RESPONSE_RECEIVED)


def _refused_handshake(status: int) -> KTradeLinkError:
    """Only a server error may pass by itself."""
    cls: type[KTradeLinkError] = BrokerRejected
    reason = "stream_refused_by_broker"
    if status >= 500:
        cls, reason = TransportError, "stream_connect_failed"
    elif status == 429:
        cls, reason = RateLimitExceeded, "http_rate_limited"
    elif status in (401, 403):
        cls, reason = AuthenticationError, "stream_sign_in_refused"
    return cls(reason, stage="stream", detail=f"status: {status}", delivery=DeliveryState.RESPONSE_RECEIVED)


def _ending(error: Any) -> tuple[int | None, str | None]:
    """The server's closing code, and what was wrong when this side ended the connection."""
    received, sent = error.rcvd, error.sent
    if sent is not None and not (received is not None and error.rcvd_then_sent):
        broken = _BROKEN_CODES.get(int(sent.code))
        if broken is not None:
            return None, broken
    return None if received is None else int(received.code), None


class QuoteStream:
    """Trades and order books as they arrive. Use ``BrokerClient.stream()``.

    Iterate over it, or call ``read(timeout)``. It ends when it is closed, and it raises
    when it cannot go on. A lost connection is made again up to three times,
    always after a ``StreamGap``.
    """

    __slots__ = ("_plan", "_token", "_on_end", "_buffer", "_size", "_dropped", "_lost_gap", "_ignored",
                 "_shown", "_last_ms", "_ready", "_stop", "_started", "_opened", "_up", "_ended",
                 "_failure", "_thread", "_loop", "_task", "_link", "_notify", "_pid",
                 "_asked", "_waiting", "_held")

    def __init__(self, plan: StreamPlan, token: Callable[[], str], *, buffer: int,
                 on_end: Callable[["QuoteStream"], None]):
        self._plan, self._on_end = plan, on_end
        self._token: Callable[[], str] | None = token
        self._buffer: deque[StreamEvent] = deque()
        self._size = buffer
        self._dropped = 0
        self._lost_gap = False
        self._ignored = 0
        self._shown = 0  # Trades and books handed to the buffer, to see what an attempt gave out.
        self._last_ms: int | None = None
        self._ready = threading.Condition()  # Guards everything below and the buffer.
        self._stop = threading.Event()
        self._started = False
        self._opened = threading.Event()  # The first attempt ended, either way.
        self._up = False
        self._ended = False
        self._failure: _Failure | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None
        self._link: Link | None = None
        self._notify: Callable[[], None] | None = None
        self._pid = os.getpid()
        # Of the current connection: what was requested, what of it is not confirmed yet,
        # and the quotes that came for that.
        self._asked = plan
        self._waiting: tuple[Topic, ...] = ()
        self._held: list[StreamTrade | StreamBook] = []

    def __repr__(self) -> str:
        return (f"QuoteStream(broker={self._plan.broker!r}, subscriptions={len(self._plan.topics)}, "
                f"closed={self.closed})")

    def __reduce_ex__(self, protocol: SupportsIndex) -> Never:
        raise TypeError("QuoteStream cannot be pickled or copied")

    @property
    def closed(self) -> bool:
        """Whether the connection and its thread have ended. Events already received can still be read.

        ``False`` after ``close()`` means that the thread is still finishing a token request.
        """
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
        if self._pid != os.getpid():
            raise ClientClosed("client_inherited_from_another_process", stage="stream")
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
        if self._ended or self._stop.is_set():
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

    def request_stop(self) -> None:
        """Ask the connection to end and drop unread events. Does not wait."""
        if self._pid != os.getpid():
            return
        with self._ready:
            first = not self._stop.is_set()
            self._stop.set()
            self._buffer.clear()
            self._dropped, self._lost_gap = 0, False
            self._failure = None
            if first and self._loop is not None and self._task is not None:
                try:  # Once only: another cancellation would interrupt the closing.
                    self._loop.call_soon_threadsafe(self._task.cancel)
                except RuntimeError:
                    pass  # It has just ended.
            self._ready.notify_all()
            notify = self._notify
        if notify is not None:
            notify()

    def close(self) -> None:
        """Close the connection and drop unread events. Safe to call more than once.

        Waits up to five seconds for the thread. ``closed`` then says whether it has ended.
        """
        if self._pid != os.getpid():
            return  # The thread, its locks and the connection belong to the parent process.
        self.request_stop()
        with self._ready:
            thread = self._thread
        if thread is None:
            self._end()
        elif thread is not threading.current_thread():
            thread.join(CLOSE_S)

    # --- the connection's side

    def _start(self) -> Self:
        """Return once every subscription is accepted. A refusal is raised here. Works once."""
        with self._ready:
            if self._started:
                raise InvalidParameter("stream_already_open", stage="stream")
            self._started = True
        failure: _Failure | None = None
        try:
            with self._ready:  # A close waits here, and then finds the thread.
                if not self._stop.is_set():
                    thread = threading.Thread(target=self._run, name="ktradelink-stream", daemon=True)
                    try:
                        thread.start()
                    except RuntimeError:
                        failure = (TransportError, "stream_failed", DeliveryState.NOT_SENT, "stream", None)
                    finally:
                        if thread.ident is not None:
                            self._thread = thread
            while self._thread is not None and not self._opened.wait(_WAIT_SLICE_S):
                pass
        except BaseException:
            self.close()
            raise
        if self._up:
            return self
        with self._ready:
            failure = failure or self._failure
        self.close()
        if failure is None:
            raise ClientClosed("stream_closed", stage="stream")
        cls, reason, delivery, stage, detail = failure
        raise cls(reason, stage=stage, delivery=delivery, detail=detail)

    def _end(self) -> None:
        """Give the place back. Called when no thread runs any more, or as its last act."""
        with self._ready:
            ended, self._ended = self._ended, True
            self._token = None
            self._ready.notify_all()
            notify = self._notify
        if not ended:
            self._on_end(self)
        if notify is not None:
            notify()

    def _push(self, event: StreamEvent) -> None:
        with self._ready:
            if self._stop.is_set():
                return
            if len(self._buffer) >= self._size:
                if type(self._buffer.popleft()) is StreamGap:
                    self._lost_gap = True  # The gap itself must stay visible.
                else:
                    self._dropped += 1
            self._buffer.append(event)
            self._shown += type(event) is not StreamGap
            self._ready.notify()
            notify = self._notify
        if notify is not None:
            notify()

    async def _check_stop(self) -> None:
        """Before anything is sent, and after anything that blocked the loop."""
        if self._stop.is_set():
            await asyncio.get_running_loop().create_future()  # The cancellation is on its way.

    async def _send(self, link: Link, text: str) -> None:
        """The text is ready, so nothing slow is left between the check and the write."""
        await self._check_stop()
        await link.send(text)

    async def _open(self) -> Link:
        assert self._token is not None
        with until(self._stop.is_set):
            token = self._token()  # May send one token request. No connection is open yet.
            await self._check_stop()
            self._asked, self._waiting, self._held = replace(self._plan, topics=()), (), []
            link = self._link = await open_link(self._plan.host, self._plan.port, self._plan.path)
        for name, key, message in requests(self._plan, token):
            self._waiting = covered(self._plan, name, key)
            self._asked = replace(self._plan, topics=self._asked.topics + self._waiting)
            await self._send(link, json.dumps(message, separators=(",", ":")))
            try:
                async with asyncio.timeout(ANSWER_S):
                    await self._answered(link, name, key)
                    self._release()
                    continue
            except TimeoutError:
                pass
            await link.close()
            raise TransportError("stream_answer_timeout", stage="stream", delivery=DeliveryState.UNKNOWN)
        return link

    async def _answered(self, link: Link, name: str, key: str | None) -> None:
        """Wait for the answer to one request. Quotes of confirmed ones go on meanwhile."""
        while (answer := await self._take(link, await link.receive())) is None:
            pass
        if answer.name != name or answer.key not in (None, key):
            raise self._unexpected()

    def _release(self) -> None:
        """The request is confirmed, so the quotes that came before its answer are good."""
        held, self._held, self._waiting = self._held, [], ()
        for event in held:
            self._push(event)

    @staticmethod
    def _unexpected() -> KTradeLinkError:
        return ResponseSchemaError("stream_answer_unexpected", stage="stream",
                                   delivery=DeliveryState.RESPONSE_RECEIVED)

    async def _take(self, link: Link, text: str) -> Answer | None:
        """Handle one message. An accepted answer is returned, a refusal is raised."""
        if text.strip().upper() == "PING":
            await self._send(link, text)
            return None
        now, detail = time.time_ns() // 1_000_000, "root: InvalidEnvelope"
        try:
            root = parse_wire_json(text)
        except (ValueError, TypeError, RecursionError):
            root = None
        if type(root) is dict and self._plan.broker == "meritz" and (refused := meritz_refusal(root)):
            raise self._refusal(refused)  # Before anything is sent back, confirmed or passed on.
        if is_ping(root):
            await self._send(link, text)  # Unchanged, as Kiwoom's own client does.
            return None
        if type(root) is dict:
            try:
                result = (read_kiwoom(self._asked, root, text, now) if self._plan.broker == "kiwoom"
                          else read_meritz(self._asked, root, now))
            except (ValueError, TypeError, ArithmeticError) as error:
                message = str(error)
                detail = message if _DETAIL.fullmatch(message) else "message: InvalidValue"
            else:
                if type(result) is Answer:
                    if not result.accepted:
                        raise self._refusal(result)
                    if result.action != "1":
                        raise self._unexpected()  # Nothing else than a registration is ever asked.
                    return result
                assert type(result) is tuple
                if result:
                    self._last_ms = now
                else:
                    self._ignored += 1
                for topic, event in result:
                    if topic not in self._waiting:
                        self._push(event)
                    elif len(self._held) < HELD:
                        self._held.append(event)
                    else:
                        raise self._unexpected()  # Only the answer to the request does not come.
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
        failure: _Failure | None = None
        try:
            asyncio.run(self._main())
        except asyncio.CancelledError:
            pass
        except KTradeLinkError as error:
            # Only the fixed parts. The exception's frames contain the token.
            failure = (type(error), error.reason, error.delivery, error.stage, error.detail)
        except Exception:
            failure = (TransportError, "stream_failed", DeliveryState.UNKNOWN, "stream", None)
        with self._ready:
            self._loop = self._task = self._link = None
            self._held = []
            if not self._stop.is_set():
                self._failure = failure
        self._end()
        self._opened.set()

    async def _main(self) -> None:
        with self._ready:
            self._loop, self._task = asyncio.get_running_loop(), asyncio.current_task()
            if self._stop.is_set():
                return  # Stopped before there was anything to cancel.
        try:
            lost = None
            try:
                link = await self._open()
            except _Lost as error:
                lost = _Lost(error.code, error.broken)
            if lost is not None:
                self._judge(lost)
                raise TransportError("stream_connection_lost", stage="stream",
                                     delivery=DeliveryState.RESPONSE_RECEIVED)
            self._up = True
            self._opened.set()
            attempts = 0
            while True:
                since = time.monotonic()
                self._judge(await self._listen(link))
                if time.monotonic() - since >= STEADY_S:
                    attempts = 0
                self._push(StreamGap("connection_lost"))
                link, attempts = await self._reopen(attempts)
        finally:
            if self._link is not None:
                await self._link.close()

    def _judge(self, lost: _Lost) -> None:
        """Raise unless the connection was lost in a way that may pass by itself."""
        if lost.broken is not None:
            raise ResponseSchemaError("stream_message_invalid", stage="stream",
                                      detail=f"message: {lost.broken}", delivery=DeliveryState.RESPONSE_RECEIVED)
        if self._plan.broker == "kiwoom" and lost.code == 1000:
            # Another connection of the account took over. Coming back would throw that one out.
            raise BrokerUnavailable("stream_closed_by_broker", stage="stream",
                                    delivery=DeliveryState.RESPONSE_RECEIVED)
        if lost.code is not None and lost.code not in _PASSING_CODES:
            raise BrokerRejected("stream_refused_by_broker", stage="stream",
                                 detail=f"close_code: {lost.code}", delivery=DeliveryState.RESPONSE_RECEIVED)

    async def _listen(self, link: Link) -> _Lost:
        """Read until the connection ends."""
        try:
            while True:
                if await self._take(link, await link.receive()) is not None:
                    raise self._unexpected()  # Nothing was asked. It may be a removal.
        except _Lost as lost:
            return _Lost(lost.code, lost.broken)

    async def _reopen(self, attempts: int) -> tuple[Link, int]:
        while attempts < len(BACKOFF_S):
            await asyncio.sleep(BACKOFF_S[attempts])
            attempts += 1
            shown = self._shown
            try:
                return await self._open(), attempts
            except _Lost as lost:
                self._judge(lost)
            except TransportError as error:
                # A token request is never repeated, and a refusal is final.
                if error.stage != "stream" or error.reason not in _PASSING:
                    raise
            if self._shown != shown:  # Some quotes came before this attempt failed.
                self._push(StreamGap("connection_lost"))
        raise TransportError("stream_reconnect_failed", stage="stream", delivery=DeliveryState.UNKNOWN)


class AsyncQuoteStream:
    """The same stream for ``async for``. Use ``AsyncBrokerEngine.stream()``."""

    __slots__ = ("_stream", "_loop", "_arrived", "_lock", "_waking")

    def __init__(self, stream: QuoteStream):
        self._stream = stream
        self._loop = asyncio.get_running_loop()
        self._arrived = asyncio.Event()
        self._lock = threading.Lock()
        self._waking = False  # A callback is queued and has not run yet.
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
        """Called by the connection's thread after each event. Queues one callback at a time."""
        with self._lock:
            if self._waking:
                return  # The queued callback runs later and shows this event too.
            self._waking = True
            try:
                self._loop.call_soon_threadsafe(self._woken)
            except RuntimeError:
                self._waking = False  # The loop is closed, so nobody is waiting.

    def _woken(self) -> None:
        with self._lock:
            self._waking = False
        self._arrived.set()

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
