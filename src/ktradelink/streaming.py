"""Offline market-data subscription state. No socket, credentials or wire protocol.

The caller supplies already-classified lifecycle events from one serialized
source. Session and change handles are local identities, never broker IDs.
"""

from dataclasses import dataclass, field
from typing import Literal, Never, SupportsIndex

from ktradelink._public_client import ENVIRONMENTS, KNOWN_BROKERS
from ktradelink._request_plan import _is_public_symbol
from ktradelink.errors import (
    ClientClosed,
    InvalidParameter,
    InvalidSymbol,
    InvalidVenue,
    RateLimitExceeded,
)

__all__ = [
    "StreamEventTag", "StreamGap", "StreamSession", "SubscriptionChange", "SubscriptionState", "Topic",
]


@dataclass(frozen=True, slots=True, order=True)
class Topic:
    """Local intent only. The venue and channel are never inferred."""

    symbol: str
    venue: str
    channel: Literal["trades", "order_book"]

    def __post_init__(self) -> None:
        self._validate()

    def _validate(self) -> None:
        if not _is_public_symbol(self.symbol):
            raise InvalidSymbol("symbol_must_be_six_uppercase_alphanumerics")
        if type(self.venue) is not str or self.venue not in ("KRX", "NXT", "BROKER_COMPOSITE"):
            raise InvalidVenue("unknown_venue")
        if type(self.channel) is not str or self.channel not in ("trades", "order_book"):
            raise InvalidParameter("unknown_market_data_channel")


def _is_topic_key(topic: object) -> bool:
    # Only plain strings can be hashed or compared against validated members.
    return (
        type(topic) is Topic and type(getattr(topic, "symbol", None)) is str
        and type(getattr(topic, "venue", None)) is str
        and type(getattr(topic, "channel", None)) is str
    )


def _check_topic(topic: Topic) -> None:
    if not _is_topic_key(topic):
        raise InvalidParameter("invalid_stream_topic")
    topic._validate()


@dataclass(frozen=True, slots=True, eq=False)
class StreamSession:
    """A local connection generation. Equal labels do not confer identity."""

    broker: str
    environment: str
    generation: int


@dataclass(frozen=True, slots=True, eq=False)
class SubscriptionChange:
    """One local reconciliation boundary, independent of any packet format."""

    session: StreamSession
    revision: int
    desired: tuple[Topic, ...]
    added: tuple[Topic, ...]
    removed: tuple[Topic, ...]
    _members: frozenset[Topic] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        # Membership is checked for every tagged event. Build the index once.
        object.__setattr__(self, "_members", frozenset(self.desired))


@dataclass(frozen=True, slots=True, eq=False)
class StreamEventTag:
    """Local queue marker shared while a topic stays selected in one confirmed revision."""

    change: SubscriptionChange
    topic: Topic


@dataclass(frozen=True, slots=True)
class StreamGap:
    """Continuity was lost. A reconnect never promises to fill this gap."""

    session: StreamSession
    previously_active: tuple[Topic, ...]
    pending: SubscriptionChange | None
    retry_at_ms: int | None


class SubscriptionState:
    """Single-consumer, offline state for market-data intentions only.

    Broker and environment label the caller's intent, not route availability.
    Capacity and the finite reconnect schedule are local caller policy. Times
    are monotonic milliseconds on one caller-supplied clock. No timer runs.
    """

    def __init__(self, broker: str, *, environment: str, capacity: int,
                 backoff_ms: tuple[int, ...] = ()):
        if type(broker) is not str or broker not in KNOWN_BROKERS:
            raise InvalidParameter("unknown_broker")
        if type(environment) is not str or environment not in ENVIRONMENTS:
            raise InvalidParameter("unknown_environment")
        if type(capacity) is not int or capacity < 1:
            raise InvalidParameter("invalid_subscription_capacity")
        if type(backoff_ms) is not tuple or any(type(t) is not int or t <= 0 for t in backoff_ms):
            raise InvalidParameter("invalid_reconnect_schedule")
        self._broker = broker
        self._environment = environment
        self._capacity = capacity
        self._backoff = backoff_ms
        self._generation = 0
        self._revision = 0
        self._last_ms = 0
        self._session: StreamSession | None = None
        self._last_gap: StreamGap | None = None
        self._ready = False
        self._closed = False
        self._desired: set[Topic] = set()
        self._pending: SubscriptionChange | None = None
        self._confirmed: SubscriptionChange | None = None
        self._event_tags: dict[Topic, StreamEventTag] = {}

    def __reduce_ex__(self, protocol: SupportsIndex) -> Never:
        raise TypeError("SubscriptionState cannot be pickled or copied")

    @property
    def desired(self) -> tuple[Topic, ...]:
        return tuple(sorted(self._desired))

    @property
    def active(self) -> tuple[Topic, ...]:
        """Last confirmed membership for this session, not evidence of data flow."""
        return self._confirmed.desired if self._confirmed is not None else ()

    @property
    def pending(self) -> SubscriptionChange | None:
        return self._pending

    @property
    def last_gap(self) -> StreamGap | None:
        return self._last_gap

    @property
    def closed(self) -> bool:
        return self._closed

    def _open(self) -> None:
        if self._closed:
            raise ClientClosed("subscription_state_closed")

    def _current(self, session: StreamSession) -> None:
        self._open()
        if self._session is None or session is not self._session:
            raise InvalidParameter("stale_stream_session")

    def _check_time(self, now_ms: int) -> None:
        if type(now_ms) is not int or now_ms < self._last_ms:
            raise InvalidParameter("invalid_stream_clock")

    def subscribe(self, topic: Topic) -> None:
        self._open()
        _check_topic(topic)
        if topic not in self._desired and len(self._desired) >= self._capacity:
            raise RateLimitExceeded("local_subscription_capacity")
        self._desired.add(topic)

    def unsubscribe(self, topic: Topic) -> None:
        self._open()
        _check_topic(topic)
        # Retire first. Reselecting can leave the confirmed change unchanged.
        self._event_tags.pop(topic, None)
        self._desired.discard(topic)

    def begin(self, *, now_ms: int) -> StreamSession:
        """Start a local generation. A prior disconnect consumes one retry slot."""
        self._open()
        self._check_time(now_ms)
        if self._session is not None:
            raise InvalidParameter("stream_session_in_progress")
        if self._last_gap is not None:
            if self._last_gap.retry_at_ms is None:
                raise RateLimitExceeded("reconnect_budget_exhausted")
            if now_ms < self._last_gap.retry_at_ms:
                raise RateLimitExceeded("reconnect_backoff")
        self._generation += 1
        self._last_ms = now_ms
        self._session = StreamSession(self._broker, self._environment, self._generation)
        return self._session

    def ready(self, session: StreamSession) -> None:
        """Record externally confirmed readiness. This never authenticates."""
        self._current(session)
        if self._ready:
            raise InvalidParameter("stream_already_ready")
        self._ready = True

    def propose(self, session: StreamSession) -> SubscriptionChange | None:
        """Freeze the latest intent. Only one change can await confirmation."""
        self._current(session)
        if not self._ready:
            raise InvalidParameter("stream_not_ready")
        if self._pending is not None:
            raise InvalidParameter("subscription_change_pending")
        prior = self._confirmed._members if self._confirmed is not None else frozenset()
        if self._desired == prior:
            return None
        self._revision += 1
        self._pending = SubscriptionChange(
            session, self._revision, self.desired, tuple(sorted(self._desired - prior)),
            tuple(sorted(prior - self._desired)),
        )
        return self._pending

    def acknowledge(self, change: SubscriptionChange, *, accepted: bool) -> None:
        """Accept a complete change or record a confirmed, unchanged rejection.

        An ambiguous, partial or missing acknowledgement must not be reduced
        to a Boolean. Invalidate the generation via disconnect in that case.
        """
        self._open()
        if self._pending is None or change is not self._pending:
            raise InvalidParameter("stale_subscription_change")
        if type(accepted) is not bool:
            raise InvalidParameter("invalid_subscription_ack")
        if accepted:
            self._event_tags.clear()
            self._confirmed = change
        self._pending = None

    def is_current(self, change: SubscriptionChange, topic: Topic) -> bool:
        """Check membership now. For queued events, pair tag_event with is_current_event."""
        return (
            not self._closed and self._confirmed is not None and change is self._confirmed
            and _is_topic_key(topic)
            and topic in self._desired and topic in change._members
            and (self._pending is None or topic in self._pending._members)
        )

    def tag_event(self, change: SubscriptionChange, topic: Topic) -> StreamEventTag | None:
        """At enqueue time, return a local tag only for a currently eligible topic."""
        if not self.is_current(change, topic):
            return None
        tag = self._event_tags.get(topic)
        if tag is None:
            tag = StreamEventTag(change, topic)
            self._event_tags[topic] = tag
        return tag

    def is_current_event(self, tag: StreamEventTag | None) -> bool:
        """At dequeue time, require continuous selection and the original tag object."""
        return (
            not self._closed and type(tag) is StreamEventTag and self._confirmed is not None
            and getattr(tag, "change", None) is self._confirmed
            and _is_topic_key(getattr(tag, "topic", None))
            and self._event_tags.get(tag.topic) is tag
        )

    def disconnect(self, session: StreamSession, *, now_ms: int) -> StreamGap:
        """Invalidate old confirmations and keep only the current user intent."""
        self._current(session)
        self._check_time(now_ms)
        retry_at = None
        if self._generation <= len(self._backoff):
            retry_at = now_ms + self._backoff[self._generation - 1]
        self._last_gap = StreamGap(session, self.active, self._pending, retry_at)
        self._last_ms = now_ms
        self._invalidate()
        return self._last_gap

    def _invalidate(self) -> None:
        self._event_tags.clear()
        self._pending = None
        self._confirmed = None
        self._session = None
        self._ready = False

    def close(self) -> None:
        """Permanently discard all intentions and invalidate pending callbacks."""
        self._closed = True
        self._invalidate()
        self._desired.clear()
        self._last_gap = None
