"""Private opt-in in-memory credential and bearer lease contracts.

Never read the environment, disk, OS keychain, accounts or device identifiers.
No token exchange happens here. This is not a public broker client.

Thread safety is limited to one process: the provider and cache serialise
their own operations with locks, and the cache checks credential currency and
writes a lease as one step. Nothing here coordinates across processes.
"""

import re
import threading
from dataclasses import dataclass, field
from enum import Enum
from os import getpid
from time import monotonic_ns
from typing import Protocol

from ktradelink._request_plan import authentication_requirements


class CredentialFailure(Enum):
    INVALID = "invalid_credential_contract"
    MISSING = "credential_not_supplied"
    STALE = "credential_revision_changed"
    TOKEN_MISSING = "token_not_supplied_or_expired"
    SUPERSEDED = "newer_token_already_cached"


class CredentialError(RuntimeError):
    """Sanitised error, never incorporates credential or token values."""

    def __init__(self, kind: CredentialFailure):
        self.kind = kind
        super().__init__(kind.value)


def _nonnegative(value: int) -> None:
    if type(value) is not int or value < 0:
        raise CredentialError(CredentialFailure.INVALID)


@dataclass(frozen=True, slots=True)
class CredentialIdentity:
    broker: str
    environment: str
    profile: str  # Caller-chosen non-secret alias; not an account identifier.

    def __post_init__(self) -> None:
        if type(self.broker) is not str or type(self.environment) is not str:
            raise CredentialError(CredentialFailure.INVALID)
        if (type(self.profile) is not str or not 1 <= len(self.profile) <= 64
                or not self.profile.isascii() or not all(
                    char.isalnum() or char in "_-" for char in self.profile
                )):
            raise CredentialError(CredentialFailure.INVALID)
        try:
            authentication_requirements(self.broker, environment=self.environment)
        except (TypeError, ValueError):
            raise CredentialError(CredentialFailure.INVALID) from None


def valid_client_name(value: object) -> bool:
    """A short product name for a user-agent header, such as ``my-app/1.0``."""
    return type(value) is str and re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}(?:/[A-Za-z0-9._-]{1,32})?", value) is not None


class CredentialPair:
    """Explicit caller-supplied secrets, never printed by library repr/str."""

    __slots__ = ("_client_key", "_client_secret", "_meritz_mac_address",
                 "_meritz_client_name")

    def __init__(self, client_key: str, client_secret: str, *,
                 meritz_mac_address: str | None = None,
                 meritz_client_name: str | None = None):
        for value in (client_key, client_secret):
            if (type(value) is not str or not 1 <= len(value) <= 4096
                    or any(char in value for char in "\r\n\x00")):
                raise CredentialError(CredentialFailure.INVALID)
        if meritz_mac_address is not None and (
                type(meritz_mac_address) is not str or len(meritz_mac_address) != 12
                or any(c not in "0123456789ABCDEF" for c in meritz_mac_address)):
            raise CredentialError(CredentialFailure.INVALID)
        if meritz_client_name is not None and not valid_client_name(meritz_client_name):
            raise CredentialError(CredentialFailure.INVALID)
        self._meritz_mac_address = meritz_mac_address
        self._meritz_client_name = meritz_client_name
        self._client_key = client_key
        self._client_secret = client_secret

    @property
    def meritz_mac_address(self) -> str | None:
        """Explicit device identifier, never inferred from this host."""
        return self._meritz_mac_address

    @property
    def meritz_client_name(self) -> str | None:
        """The caller's program name for Meritz. None means the generic default."""
        return self._meritz_client_name

    @property
    def client_key(self) -> str:
        return self._client_key

    @property
    def client_secret(self) -> str:
        return self._client_secret

    def __repr__(self) -> str:
        return "CredentialPair(<redacted>)"

    __str__ = __repr__


@dataclass(frozen=True, slots=True, repr=False)
class CredentialSnapshot:
    """One provider-specific generation. Deliberately not a serialisable DTO."""

    identity: CredentialIdentity
    revision: int
    pair: CredentialPair = field(repr=False, compare=False)
    owner: object = field(repr=False, compare=False)

    def __repr__(self) -> str:
        return "CredentialSnapshot(<redacted>)"


class CredentialProvider(Protocol):
    def load(self, identity: CredentialIdentity) -> CredentialSnapshot: ...


class _ProcessLocalStore:
    """Check ownership before touching a lock that may have no owner after fork."""

    __slots__ = ("_pid", "_mutex")

    def __init__(self, *, reentrant: bool, share_with: "_ProcessLocalStore | None" = None) -> None:
        self._pid = getpid()
        if share_with is None:
            self._mutex = threading.RLock() if reentrant else threading.Lock()
        else:
            self._mutex = share_with._lock

    @property
    def _lock(self):
        if self._pid != getpid():
            raise CredentialError(CredentialFailure.STALE)
        return self._mutex


class EngineLifetime:
    """A single shutdown flag shared by the engine and its providers."""

    __slots__ = ("closed",)

    def __init__(self) -> None:
        self.closed = False


class InMemoryCredentialProvider(_ProcessLocalStore):
    """Instance-local store; callers opt in to supplying every secret explicitly."""

    __slots__ = ("_entries", "_revision", "_retired", "_engine")

    def __init__(self) -> None:
        # Cache operations hold this across load() or require_current().
        super().__init__(reentrant=True)
        self._entries: dict[CredentialIdentity, CredentialSnapshot] = {}
        self._revision = 0
        self._retired = False
        self._engine: EngineLifetime | None = None

    def bind_engine(self, lifetime: EngineLifetime) -> None:
        """Bind at registration, before the client can be selected for a read."""
        if self._engine is not None or self._retired:
            raise CredentialError(CredentialFailure.STALE)
        self._engine = lifetime

    @property
    def retired(self) -> bool:
        return self._retired or (self._engine is not None and self._engine.closed)

    def retire(self) -> None:
        """Stop new use immediately, without waiting for credential cleanup."""
        self._retired = True

    @property
    def _active_lock(self):
        # A late response must be able to fail while another thread is
        # clearing this client. Recheck after locking to cover a racing close.
        if self.retired:
            raise CredentialError(CredentialFailure.STALE)
        return self._lock

    def put(self, identity: CredentialIdentity, pair: CredentialPair) -> CredentialSnapshot:
        if type(identity) is not CredentialIdentity or type(pair) is not CredentialPair:
            raise CredentialError(CredentialFailure.INVALID)
        with self._active_lock:
            entries = self._entries
            if self.retired:
                raise CredentialError(CredentialFailure.STALE)
            self._revision += 1
            snapshot = CredentialSnapshot(identity, self._revision, pair, self)
            entries[identity] = snapshot
            if self.retired:
                entries.pop(identity, None)
                raise CredentialError(CredentialFailure.STALE)
        return snapshot

    def load(self, identity: CredentialIdentity) -> CredentialSnapshot:
        if type(identity) is not CredentialIdentity:
            raise CredentialError(CredentialFailure.INVALID)
        with self._active_lock:
            snapshot = self._entries.get(identity)
        if self.retired:
            raise CredentialError(CredentialFailure.STALE)
        if snapshot is None:
            raise CredentialError(CredentialFailure.MISSING)
        return snapshot

    def require_current(self, snapshot: CredentialSnapshot) -> None:
        if type(snapshot) is not CredentialSnapshot or snapshot.owner is not self:
            raise CredentialError(CredentialFailure.STALE)
        with self._active_lock:
            current = self._entries.get(snapshot.identity)
        if self.retired or current is not snapshot:
            raise CredentialError(CredentialFailure.STALE)

    def clear(self, identity: CredentialIdentity) -> None:
        if type(identity) is not CredentialIdentity:
            raise CredentialError(CredentialFailure.INVALID)
        with self._lock:
            self._entries.pop(identity, None)
            if self.retired:
                # A suspended put may resume, then be interrupted before
                # its final retirement check. Detach its target dictionary.
                self._entries = self._entries.copy()

    def __repr__(self) -> str:
        return "InMemoryCredentialProvider(<redacted>)"


@dataclass(frozen=True, slots=True, repr=False)
class BearerLease:
    """Sensitive in-memory token, never persisted or automatically refreshed."""

    snapshot: CredentialSnapshot = field(repr=False, compare=False)
    access_token: str = field(repr=False, compare=False)
    expires_at_ms: int
    # Process-wide order of the token send that produced this lease, attested
    # by the HTTPS transport. None for a lease the caller put in directly.
    issue_sequence: int | None = None

    def __post_init__(self) -> None:
        if type(self.snapshot) is not CredentialSnapshot:
            raise CredentialError(CredentialFailure.INVALID)
        if (type(self.access_token) is not str or not 1 <= len(self.access_token) <= 8192
                or any(char in self.access_token for char in "\r\n\x00")):
            raise CredentialError(CredentialFailure.INVALID)
        _nonnegative(self.expires_at_ms)
        if self.issue_sequence is not None and (
                type(self.issue_sequence) is not int or self.issue_sequence < 1):
            raise CredentialError(CredentialFailure.INVALID)

    def __repr__(self) -> str:
        return "BearerLease(<redacted>)"


class InMemoryTokenCache(_ProcessLocalStore):
    """Strict broker/environment/profile/provider/revision binding; no refresh.

    Send order is kept as a per-(provider, identity) high-watermark that
    outlives the lease itself, so expiry eviction and ``revoke`` do not reset
    it. An attested save is refused (``SUPERSEDED``) when an equal-or-later
    send was already saved, except for re-saving the very lease that is
    still cached. A response from an earlier send therefore can never be
    reinstated, not even after the newer token expired or was revoked. The
    watermark spans credential revisions: sequences are process-wide and
    assigned when a send starts, and a send for a newer revision can only
    start after the rotation, so it always carries a higher sequence. Lock
    order is always provider, then cache.
    """

    __slots__ = ("_entries", "_high_water", "_deadlines")

    def __init__(self, *, bound_elapsed: bool = False,
                 client_provider: InMemoryCredentialProvider | None = None) -> None:
        super().__init__(reentrant=False, share_with=client_provider)
        # Public clients use both clocks. Offline replays use supplied time only.
        self._deadlines: dict[tuple[InMemoryCredentialProvider, CredentialIdentity], int] | None = (
            {} if bound_elapsed else None
        )
        self._entries: dict[tuple[InMemoryCredentialProvider, CredentialIdentity], BearerLease] = {}
        self._high_water: dict[tuple[InMemoryCredentialProvider, CredentialIdentity], int] = {}

    def put(
        self, provider: InMemoryCredentialProvider, snapshot: CredentialSnapshot,
        *, access_token: str, expires_at_ms: int, now_ms: int,
        issue_sequence: int | None = None, send_deadline_ns: int | None = None,
    ) -> BearerLease:
        if type(provider) is not InMemoryCredentialProvider:
            raise CredentialError(CredentialFailure.INVALID)
        _nonnegative(now_ms)
        if type(expires_at_ms) is not int or expires_at_ms <= now_ms:
            raise CredentialError(CredentialFailure.INVALID)
        # Hold the provider lock so a rotation cannot land between the
        # currency check and the write.
        with provider._active_lock:
            provider.require_current(snapshot)
            lease = BearerLease(snapshot, access_token, expires_at_ms, issue_sequence)
            cache_key = (provider, snapshot.identity)
            with self._lock:
                entries, deadlines = self._entries, self._deadlines
                if provider.retired:
                    raise CredentialError(CredentialFailure.STALE)
                same_live_lease = False
                if issue_sequence is not None:
                    high_water = self._high_water.get(cache_key)
                    if high_water is not None:
                        existing = entries.get(cache_key)
                        same_live_lease = (
                            issue_sequence == high_water and existing is not None
                            and existing.issue_sequence == issue_sequence
                            and existing.snapshot is snapshot
                        )
                        if issue_sequence < high_water or (
                                issue_sequence == high_water and not same_live_lease):
                            raise CredentialError(CredentialFailure.SUPERSEDED)
                if deadlines is not None:
                    now_ns = monotonic_ns()
                    deadline = now_ns + (expires_at_ms - now_ms) * 1_000_000
                    if send_deadline_ns is not None:
                        deadline = min(deadline, send_deadline_ns)
                    if same_live_lease:
                        deadline = min(deadline, deadlines.get(cache_key, 0))
                    if provider.retired:
                        raise CredentialError(CredentialFailure.STALE)
                    if deadline <= now_ns:
                        raise CredentialError(CredentialFailure.INVALID)
                    deadlines[cache_key] = deadline
                if issue_sequence is not None:
                    self._high_water[cache_key] = issue_sequence
                entries[cache_key] = lease
                # A same-thread close can revoke the old value while this
                # write is in progress. Never leave a lease behind it.
                if provider.retired:
                    self._discard_locked(cache_key)
                    raise CredentialError(CredentialFailure.STALE)
        return lease

    def get(
        self, provider: InMemoryCredentialProvider, identity: CredentialIdentity,
        *, now_ms: int, min_remaining_ms: int = 0,
    ) -> BearerLease:
        return self._lookup(provider, identity, now_ms, min_remaining_ms, evict=True)

    def peek(
        self, provider: InMemoryCredentialProvider, identity: CredentialIdentity,
        *, now_ms: int, min_remaining_ms: int,
    ) -> BearerLease | None:
        """Check the lease without evicting it during a local status read."""
        try:
            return self._lookup(provider, identity, now_ms, min_remaining_ms, evict=False)
        except CredentialError:
            return None

    def _lookup(
        self, provider: InMemoryCredentialProvider, identity: CredentialIdentity,
        now_ms: int, min_remaining_ms: int, *, evict: bool,
    ) -> BearerLease:
        if type(provider) is not InMemoryCredentialProvider:
            raise CredentialError(CredentialFailure.INVALID)
        _nonnegative(now_ms)
        _nonnegative(min_remaining_ms)
        cache_key = (provider, identity)
        # Match put's lock order. A rotation between load and eviction could
        # otherwise make a newly inserted lease look stale to an older reader.
        with provider._active_lock, self._lock:
            snapshot = provider.load(identity)
            lease = self._entries.get(cache_key)
            if (lease is not None and lease.snapshot is snapshot
                    and now_ms + min_remaining_ms < lease.expires_at_ms
                    and (self._deadlines is None or monotonic_ns()
                         + min_remaining_ms * 1_000_000 < self._deadlines.get(cache_key, 0))):
                if provider.retired:
                    raise CredentialError(CredentialFailure.STALE)
                return lease
            if evict:
                self._discard_locked(cache_key)
        raise CredentialError(CredentialFailure.TOKEN_MISSING)

    def _discard_locked(self, key: tuple[InMemoryCredentialProvider, CredentialIdentity]) -> None:
        """Remove the lease and its elapsed-time bound, retaining the send watermark."""
        self._entries.pop(key, None)
        if self._deadlines is not None:
            self._deadlines.pop(key, None)

    def revoke_if_current(
        self, provider: InMemoryCredentialProvider, identity: CredentialIdentity, rejected: object,
    ) -> None:
        """Only discard the exact lease rejected by the broker, never its successor."""
        key = (provider, identity)
        with self._lock:
            if rejected is not None and self._entries.get(key) is rejected:
                self._discard_locked(key)

    def revoke(self, provider: InMemoryCredentialProvider, identity: CredentialIdentity) -> None:
        """Drop the lease. The send-order watermark stays, so a response from
        the revoked or any earlier send cannot be saved again; only a new
        token send can repopulate the cache."""
        if type(provider) is not InMemoryCredentialProvider or type(identity) is not CredentialIdentity:
            raise CredentialError(CredentialFailure.INVALID)
        with self._lock:
            self._discard_locked((provider, identity))
            if provider.retired:
                # Keep unrelated providers and the high-water marks. A
                # resumed save can only write into its old dictionaries.
                self._entries = self._entries.copy()
                if self._deadlines is not None:
                    self._deadlines = self._deadlines.copy()

    def __repr__(self) -> str:
        return "InMemoryTokenCache(<redacted>)"
