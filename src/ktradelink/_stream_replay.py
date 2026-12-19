"""Synthetic queue continuity for one local tag, with no publisher sequence assumptions."""

from typing import Literal

from ktradelink.errors import InvalidParameter
from ktradelink.streaming import StreamEventTag, SubscriptionState


class ReplayCursor:
    """Replay one tag's synthetic one-based queue positions on its owning flow."""

    def __init__(self, state: SubscriptionState, tag: StreamEventTag):
        if not state.is_current_event(tag):
            raise InvalidParameter("inactive_replay_tag")
        self._state = state
        self._tag = tag
        self._last = 0

    def observe(
        self, tag: StreamEventTag, position: int,
    ) -> Literal["current", "duplicate", "earlier", "gap", "stale"]:
        if tag is not self._tag or not self._state.is_current_event(tag):
            return "stale"
        if type(position) is not int or position < 1:
            raise InvalidParameter("invalid_replay_position")
        if position == self._last:
            return "duplicate"
        if position < self._last:
            return "earlier"
        if position != self._last + 1:
            return "gap"
        self._last = position
        return "current"
