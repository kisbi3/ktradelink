"""Serialized local events only. There are no WebSocket fixtures or connections."""

import copy
import pickle
import random
import socket
from dataclasses import FrozenInstanceError, replace

import pytest

import ktradelink as kt
from ktradelink._stream_replay import ReplayCursor
from ktradelink.streaming import SubscriptionState, Topic

TRADE = Topic("005930", "KRX", "trades")
BOOK = Topic("005930", "KRX", "order_book")
OTHER = Topic("000660", "KRX", "trades")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("unexpected network operation")

    monkeypatch.setattr(socket, "socket", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(kt, "connect", blocked)


def state():
    return SubscriptionState("kiwoom", environment="paper", capacity=3, backoff_ms=(10, 20))


def start(s):
    session = s.begin(now_ms=0)
    s.ready(session)
    return session


def test_replay_positions_are_local_to_the_continuous_tag():
    s = state()
    s.subscribe(TRADE)
    s.subscribe(BOOK)
    session = start(s)
    change = s.propose(session)
    s.acknowledge(change, accepted=True)
    old = s.tag_event(change, TRADE)
    other = s.tag_event(change, BOOK)
    cursor = ReplayCursor(s, old)
    assert cursor.observe(other, 1) == "stale"
    assert [cursor.observe(old, n) for n in (1, 1, 3, 4, 2, 1, 3)] == [
        "current", "duplicate", "gap", "gap", "current", "earlier", "current",
    ]
    for bad in (False, True, 0, -1, 4.0):
        with pytest.raises(kt.InvalidParameter, match="invalid_replay_position"):
            cursor.observe(old, bad)
    assert cursor.observe(old, 4) == "current"
    s.disconnect(session, now_ms=1)
    assert cursor.observe(old, 5) == "stale"
    resumed = s.begin(now_ms=11)
    s.ready(resumed)
    new = s.propose(resumed)
    s.acknowledge(new, accepted=True)
    tag = s.tag_event(new, TRADE)
    with pytest.raises(kt.InvalidParameter, match="inactive_replay_tag"):
        ReplayCursor(s, old)
    second = ReplayCursor(s, tag)
    assert second.observe(old, 1) == cursor.observe(tag, 1) == "stale"
    assert second.observe(tag, 2) == "gap"
    assert second.observe(tag, 1) == "current"
    s.unsubscribe(TRADE)
    s.subscribe(TRADE)
    assert second.observe(tag, 2) == "stale"
    fresh = s.tag_event(new, TRADE)
    current = ReplayCursor(s, fresh)
    assert current.observe(fresh, 1) == "current"
    s.close()
    assert current.observe(fresh, 2) == "stale"


@pytest.mark.parametrize("broker", ["kis", "kiwoom", "ls", "db", "toss", "meritz"])
def test_local_labels_never_enable_a_broker_connection(broker):
    original = kt.capabilities(broker)
    s = SubscriptionState(broker, environment="live", capacity=1)
    s.subscribe(TRADE)
    s.subscribe(TRADE)
    with pytest.raises(kt.RateLimitExceeded):
        s.subscribe(OTHER)
    session = start(s)
    assert (session.broker, session.environment) == (broker, "live")
    request = s.propose(session)
    assert request.added == request.desired == (TRADE,) and request.removed == ()
    assert s.active == () and s.pending is request and not s.is_current(request, TRADE)
    s.acknowledge(request, accepted=True)
    assert s.pending is None and s.is_current(request, TRADE)
    assert s.propose(session) is None and kt.capabilities(broker) == original
    assert not s.is_current(request, OTHER)
    assert s.disconnect(session, now_ms=5).retry_at_ms is None
    assert not s.is_current(request, TRADE)


def test_venues_and_channels_do_not_collapse():
    s = SubscriptionState("ls", environment="live", capacity=4)
    topics = (TRADE, BOOK, replace(TRADE, venue="NXT"), replace(TRADE, venue="BROKER_COMPOSITE"))
    for topic in topics:
        s.subscribe(topic)
    session = start(s)
    change = s.propose(session)
    s.acknowledge(change, accepted=True)
    s.unsubscribe(TRADE)
    s.unsubscribe(TRADE)
    remove = s.propose(session)
    assert remove.removed == (TRADE,) and remove.added == ()
    assert not s.is_current(change, TRADE)
    assert all(s.is_current(change, topic) for topic in topics[1:])
    s.acknowledge(remove, accepted=True)
    assert set(s.active) == set(topics[1:])
    assert not s.is_current(change, BOOK) and s.is_current(remove, BOOK)


@pytest.mark.parametrize("propose_removal", [False, True])
def test_reselecting_a_topic_never_revives_queued_events(propose_removal):
    s = state()
    session = start(s)
    for topic in (TRADE, BOOK, OTHER):
        s.subscribe(topic)
    confirmed = s.propose(session)
    assert s.tag_event(confirmed, TRADE) is None
    s.acknowledge(confirmed, accepted=True)
    old = s.tag_event(confirmed, TRADE)
    book = s.tag_event(confirmed, BOOK)
    assert old.change is confirmed and old.topic == TRADE
    assert s.is_current_event(old) and s.is_current_event(book)
    s.subscribe(replace(TRADE))
    assert s.tag_event(confirmed, TRADE) is old

    s.unsubscribe(replace(TRADE))
    assert not s.is_current_event(old) and s.tag_event(confirmed, TRADE) is None
    removal = s.propose(session) if propose_removal else None
    s.subscribe(TRADE)
    if removal is not None:
        assert s.tag_event(confirmed, TRADE) is None
        s.acknowledge(removal, accepted=False)
    assert s.propose(session) is None and s.is_current(confirmed, TRADE)
    current = s.tag_event(confirmed, TRADE)
    assert current is not old and s.is_current_event(current)
    assert not s.is_current_event(old)
    assert s.tag_event(confirmed, BOOK) is book and s.is_current_event(book)


def test_event_tags_follow_confirmations_and_never_cross_a_gap():
    s = state()
    session = start(s)
    s.subscribe(TRADE)
    first = s.propose(session)
    s.acknowledge(first, accepted=True)
    tag = s.tag_event(first, TRADE)
    s.subscribe(BOOK)
    second = s.propose(session)
    assert s.is_current_event(tag)
    assert s.tag_event(first, BOOK) is None and s.tag_event(second, TRADE) is None
    s.acknowledge(second, accepted=True)
    assert not s.is_current_event(tag) and s.tag_event(first, TRADE) is None
    next_tag = s.tag_event(second, TRADE)
    assert s.is_current_event(next_tag)
    s.disconnect(session, now_ms=1)
    assert not s.is_current_event(next_tag) and s.tag_event(second, TRADE) is None
    resumed = s.begin(now_ms=11)
    s.ready(resumed)
    third = s.propose(resumed)
    s.acknowledge(third, accepted=True)
    fresh = s.tag_event(third, TRADE)
    assert s.is_current_event(fresh) and not s.is_current_event(next_tag)
    s.close()
    assert not s.is_current_event(fresh) and s.tag_event(third, TRADE) is None


@pytest.mark.parametrize("operation", ["unsubscribe", "acknowledge", "close"])
def test_interrupted_retirement_does_not_publish_inconsistent_tags(operation):
    class Interrupted(BaseException):
        pass

    class InterruptedTags(dict):
        def pop(self, *args):
            raise Interrupted

        def clear(self):
            raise Interrupted

    s = state()
    session = start(s)
    s.subscribe(TRADE)
    first = s.propose(session)
    s.acknowledge(first, accepted=True)
    tag = s.tag_event(first, TRADE)
    s.subscribe(BOOK)
    second = s.propose(session)
    s._event_tags = InterruptedTags(s._event_tags)
    with pytest.raises(Interrupted):
        if operation == "unsubscribe":
            s.unsubscribe(TRADE)
        elif operation == "acknowledge":
            s.acknowledge(second, accepted=True)
        else:
            s.close()
    if operation == "close":
        assert s.closed and not s.is_current_event(tag)
        assert s.tag_event(first, TRADE) is None
    else:
        assert s.is_current(first, TRADE) and s.is_current_event(tag)
        assert s.tag_event(second, TRADE) is None


def test_event_tag_copies_and_foreign_handles_cannot_pass():
    a, b = state(), state()
    session = start(a)
    a.subscribe(TRADE)
    change = a.propose(session)
    a.acknowledge(change, accepted=True)
    tag = a.tag_event(change, TRADE)
    assert not b.is_current_event(tag)
    incomplete = replace(tag)
    object.__delattr__(incomplete, "topic")
    for other in (None, change, TRADE, incomplete, copy.copy(tag), replace(tag), replace(tag, topic=OTHER)):
        assert not a.is_current_event(other)
    assert a.is_current_event(tag)
    with pytest.raises(FrozenInstanceError):
        tag.topic = BOOK


@pytest.mark.parametrize("field,value", [
    ("channel", "orders"), ("venue", "SYNTHETIC_PRIVATE"), ("symbol", []),
    ("channel", []), ("venue", None),
])
def test_restored_topics_are_checked_before_hashing_or_admission(field, value):
    s = state()
    session = start(s)
    s.subscribe(TRADE)
    change = s.propose(session)
    s.acknowledge(change, accepted=True)
    tag = s.tag_event(change, TRADE)
    broken = replace(TRADE)
    if value is None:
        object.__delattr__(broken, field)
    else:
        object.__setattr__(broken, field, value)
    for action in (s.subscribe, s.unsubscribe):
        with pytest.raises(kt.KTradeLinkError) as caught:
            action(broken)
        assert "SYNTHETIC_PRIVATE" not in repr(caught.value)
        assert caught.value.__context__ is None
    assert not s.is_current(change, broken)
    assert s.tag_event(change, broken) is None
    assert not s.is_current_event(replace(tag, topic=broken))
    assert s.is_current_event(tag)
    assert s.desired == s.active == (TRADE,) and s.propose(session) is None


def test_change_in_flight_cannot_overwrite_later_intent():
    s = state()
    session = start(s)
    s.subscribe(TRADE)
    first = s.propose(session)
    s.unsubscribe(TRADE)
    s.subscribe(BOOK)
    with pytest.raises(kt.InvalidParameter, match="pending"):
        s.propose(session)
    s.acknowledge(first, accepted=True)
    assert s.active == (TRADE,) and s.desired == (BOOK,)
    assert not s.is_current(first, TRADE)
    second = s.propose(session)
    assert second.added == (BOOK,) and second.removed == (TRADE,)
    with pytest.raises(kt.InvalidParameter, match="stale"):
        s.acknowledge(first, accepted=True)
    assert s.pending is second
    s.acknowledge(second, accepted=False)
    assert s.active == (TRADE,) and s.desired == (BOOK,) and s.pending is None
    third = s.propose(session)
    assert third.revision > second.revision
    s.acknowledge(third, accepted=True)
    assert s.active == (BOOK,)
    s.unsubscribe(BOOK)
    removal = s.propose(session)
    s.subscribe(BOOK)
    assert not s.is_current(third, BOOK)
    s.acknowledge(removal, accepted=True)
    assert s.active == ()
    assert s.propose(session).added == (BOOK,)


def test_reconnect_invalidates_active_and_pending_and_resumes_latest_only():
    s = state()
    previous = start(s)
    s.subscribe(TRADE)
    first = s.propose(previous)
    s.acknowledge(first, accepted=True)
    s.subscribe(BOOK)
    pending = s.propose(previous)
    gap = s.disconnect(previous, now_ms=30)
    assert gap.previously_active == (TRADE,) and gap.pending is pending and gap.retry_at_ms == 40
    assert s.active == () and s.pending is None and not s.is_current(first, TRADE)
    s.unsubscribe(TRADE)
    s.subscribe(OTHER)
    with pytest.raises(kt.RateLimitExceeded, match="backoff"):
        s.begin(now_ms=39)
    current = s.begin(now_ms=40)
    assert current.generation == 2
    with pytest.raises(kt.InvalidParameter, match="not_ready"):
        s.propose(current)
    with pytest.raises(kt.InvalidParameter, match="stale"):
        s.ready(previous)
    s.ready(current)
    resumed = s.propose(current)
    assert set(resumed.added) == {BOOK, OTHER} and resumed.removed == ()
    with pytest.raises(kt.InvalidParameter, match="stale"):
        s.acknowledge(pending, accepted=True)
    with pytest.raises(kt.InvalidParameter, match="stale"):
        s.disconnect(previous, now_ms=100)
    assert s.last_gap is gap and s.pending is resumed
    s.acknowledge(resumed, accepted=True)
    assert set(s.active) == {BOOK, OTHER}
    assert s.disconnect(current, now_ms=41).retry_at_ms == 61
    failed = s.begin(now_ms=61)
    assert s.disconnect(failed, now_ms=61).retry_at_ms is None
    with pytest.raises(kt.RateLimitExceeded, match="budget"):
        s.begin(now_ms=10**9)


def test_identical_labels_never_share_sessions_or_revisions():
    a, b = state(), state()
    sa, sb = start(a), start(b)
    a.subscribe(TRADE)
    b.subscribe(TRADE)
    ca, cb = a.propose(sa), b.propose(sb)
    with pytest.raises(kt.InvalidParameter, match="stale"):
        b.disconnect(sa, now_ms=1)
    for stale in (ca, replace(cb), None):
        with pytest.raises(kt.InvalidParameter, match="stale"):
            b.acknowledge(stale, accepted=True)
    for unknown in (1, 0, "", None):
        with pytest.raises(kt.InvalidParameter, match="invalid_subscription_ack"):
            b.acknowledge(cb, accepted=unknown)
    assert b.pending is cb
    b.acknowledge(cb, accepted=True)
    assert not b.is_current(ca, TRADE)
    with pytest.raises(kt.InvalidParameter, match="stale"):
        b.acknowledge(cb, accepted=True)


def test_immutable_snapshots_and_final_close():
    s = state()
    s.subscribe(BOOK)
    session = start(s)
    change = s.propose(session)
    with pytest.raises(FrozenInstanceError):
        change.revision = 99
    for action in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError):
            action(s)
    s.close()
    s.close()
    assert s.closed and s.active == s.desired == () and s.pending is s.last_gap is None
    for action in (
        lambda: s.begin(now_ms=0), lambda: s.ready(session), lambda: s.subscribe(BOOK),
        lambda: s.unsubscribe(BOOK), lambda: s.acknowledge(change, accepted=True),
        lambda: s.propose(session), lambda: s.disconnect(session, now_ms=0),
    ):
        with pytest.raises(kt.ClientClosed):
            action()


def test_bad_inputs_and_unknown_channels_do_not_echo_or_change_state():
    marker = "SYNTHETIC_PRIVATE"
    for field in ("channel", "symbol", "venue"):
        for value in (marker, None, True, [], "positions", "fills", "orders"):
            with pytest.raises(kt.KTradeLinkError) as caught:
                replace(TRADE, **{field: value})
            assert marker not in repr(caught.value)
    for field, values in (
        ("broker", (None, marker)), ("environment", (marker, None, "simulation")),
        ("capacity", (True, 0, -1, 2.5)), ("backoff_ms", ([1], (False,), (-1,), (0,))),
    ):
        for value in values:
            args = dict(broker="kis", environment="live", capacity=1)
            with pytest.raises(kt.InvalidParameter) as caught:
                SubscriptionState(**{**args, field: value})
            assert marker not in repr(caught.value)
    s = state()
    for action in (s.subscribe, s.unsubscribe):
        with pytest.raises(kt.InvalidParameter):
            action(marker)
    session = s.begin(now_ms=12)
    with pytest.raises(kt.InvalidParameter):
        s.begin(now_ms=12)
    for t in (None, 11, 12.0, False):
        with pytest.raises(kt.InvalidParameter):
            s.disconnect(session, now_ms=t)
    s.ready(session)
    with pytest.raises(kt.InvalidParameter):
        s.ready(session)
    assert s.pending is s.last_gap is None and s.active == s.desired == ()


def test_seeded_membership_transitions():
    rng = random.Random(58)
    s = state()
    session = start(s)
    desired, active = set(), set()
    pending = None
    confirmed = None
    queued, expired = {}, []
    for _ in range(400):
        topic = rng.choice((TRADE, OTHER, BOOK))
        if rng.choice((True, False)):
            desired.add(topic)
            s.subscribe(topic)
        else:
            desired.discard(topic)
            s.unsubscribe(topic)
            if topic in queued:
                expired.append(queued.pop(topic))
        if pending is None:
            pending = s.propose(session)
            if pending is not None:
                assert set(pending.added) == desired - active
                assert set(pending.removed) == active - desired
        elif rng.choice((True, False)):
            accepted = rng.choice((True, False))
            if accepted:
                active = set(pending.desired)
                confirmed = pending
                expired.extend(queued.values())
                queued.clear()
            s.acknowledge(pending, accepted=accepted)
            pending = None
        assert set(s.active) == active and set(s.desired) == desired
        eligible = active & desired
        if pending is not None:
            eligible.intersection_update(pending.desired)
        if confirmed is not None:
            for member in (TRADE, OTHER, BOOK):
                tag = s.tag_event(confirmed, member)
                if member in eligible:
                    assert s.is_current_event(tag)
                    assert queued.setdefault(member, tag) is tag
                else:
                    assert tag is None
        assert set(queued) == eligible
        assert not any(s.is_current_event(tag) for tag in expired)
    assert expired
