"""Offline synthetic tokens and caller-supplied placeholder secrets only."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from ktradelink import _credential_runtime
from ktradelink._credential_runtime import (
    BearerLease,
    CredentialError,
    CredentialFailure,
    CredentialIdentity,
    CredentialPair,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
)

BROKERS = ("kis", "kiwoom", "ls", "db", "toss", "meritz")


def identity(broker="kis", environment="live", profile="example"):
    return CredentialIdentity(broker, environment, profile)


def test_fork_cannot_reuse_inherited_stores_or_enter_their_locks(monkeypatch):
    parent = InMemoryCredentialProvider()
    key = identity()
    pair = CredentialPair("synthetic-key", "synthetic-secret")
    snapshot = parent.put(key, pair)
    cache = InMemoryTokenCache()
    lease = cache.put(parent, snapshot, access_token="synthetic", expires_at_ms=25, now_ms=10)

    # Any attempt to acquire a copied mutex must fail the test without hanging it.
    parent._mutex = cache._mutex = None
    monkeypatch.setattr(_credential_runtime, "getpid", lambda: -1)
    local = InMemoryCredentialProvider()
    fresh = local.put(key, pair)
    current = InMemoryTokenCache()
    for operation in (
        lambda: parent.load(key),
        lambda: parent.require_current(snapshot),
        lambda: parent.clear(key),
        lambda: parent.put(key, pair),
        lambda: current.get(parent, key, now_ms=10),
        lambda: cache.get(local, key, now_ms=10),
        lambda: cache.put(local, fresh, access_token="synthetic", expires_at_ms=25, now_ms=10),
        lambda: cache.revoke_if_current(parent, key, lease),
        lambda: cache.revoke(parent, key),
    ):
        with pytest.raises(CredentialError) as caught:
            operation()
        assert caught.value.kind is CredentialFailure.STALE
    assert cache.peek(parent, key, now_ms=10, min_remaining_ms=0) is None
    assert local.load(key) is fresh


def test_secrets_are_explicit_and_redacted():
    c = CredentialPair("NOT_REAL_CLIENT_KEY", "NOT_REAL_SECRET")
    p = InMemoryCredentialProvider()
    s = p.put(identity(), c)
    cache = InMemoryTokenCache()
    lease = cache.put(p, s, access_token="SYNTHETIC_BEARER", expires_at_ms=25, now_ms=10)
    assert c.client_key == "NOT_REAL_CLIENT_KEY"
    assert c.client_secret == "NOT_REAL_SECRET"
    assert lease.access_token == "SYNTHETIC_BEARER"
    for obj in (c, p, s, cache, lease):
        dump = str(obj) + repr(obj)
        assert "NOT_REAL" not in dump and "SYNTHETIC_BEARER" not in dump


@pytest.mark.parametrize("broker", BROKERS)
def test_each_supported_broker_has_an_independent_key(broker):
    provider = InMemoryCredentialProvider()
    scope = identity(broker)
    snapshot = provider.put(scope, CredentialPair("key", "secret"))
    cache = InMemoryTokenCache()
    cache.put(provider, snapshot, access_token="fake", expires_at_ms=100, now_ms=0)
    assert cache.get(provider, scope, now_ms=10).snapshot is snapshot
    if broker in ("kis", "kiwoom"):
        other = identity(broker, "paper")
        with pytest.raises(CredentialError) as exc:
            provider.load(other)
        assert exc.value.kind is CredentialFailure.MISSING


def test_missing_or_expired_token_never_refreshes():
    provider = InMemoryCredentialProvider()
    cache = InMemoryTokenCache()
    scope = identity()
    snapshot = provider.put(scope, CredentialPair("key", "secret"))
    with pytest.raises(CredentialError) as exc:
        cache.get(provider, scope, now_ms=0)
    assert exc.value.kind is CredentialFailure.TOKEN_MISSING
    cache.put(provider, snapshot, access_token="synthetic", expires_at_ms=10, now_ms=0)
    assert cache.get(provider, scope, now_ms=9).access_token == "synthetic"
    for now in (10, 0):
        with pytest.raises(CredentialError) as exc:
            cache.get(provider, scope, now_ms=now)
        assert exc.value.kind is CredentialFailure.TOKEN_MISSING


def test_token_margin_is_fail_closed_and_drops_stale_entry():
    p = InMemoryCredentialProvider()
    ident = identity()
    snapshot = p.put(ident, CredentialPair("x", "y"))
    cache = InMemoryTokenCache()
    cache.put(p, snapshot, access_token="fake", expires_at_ms=200, now_ms=0)
    with pytest.raises(CredentialError):
        cache.get(p, ident, now_ms=190, min_remaining_ms=10)
    with pytest.raises(CredentialError):
        cache.get(p, ident, now_ms=1)


def test_rotation_revocation_and_provider_identity_are_separate():
    p1, p2 = InMemoryCredentialProvider(), InMemoryCredentialProvider()
    i = identity()
    s1 = p1.put(i, CredentialPair("k1", "s1"))
    s2 = p2.put(i, CredentialPair("k2", "s2"))
    cache = InMemoryTokenCache()
    cache.put(p1, s1, access_token="t1", expires_at_ms=100, now_ms=1)
    cache.put(p2, s2, access_token="t2", expires_at_ms=100, now_ms=1)
    assert cache.get(p2, i, now_ms=2).access_token == "t2"
    rotated = p1.put(i, CredentialPair("k3", "s3"))
    assert rotated.revision > s1.revision
    with pytest.raises(CredentialError) as exc:
        p1.require_current(s1)
    assert exc.value.kind is CredentialFailure.STALE
    with pytest.raises(CredentialError):
        cache.get(p1, i, now_ms=2)
    assert cache.get(p2, i, now_ms=2).access_token == "t2"
    cache.revoke(p2, i)
    with pytest.raises(CredentialError):
        cache.get(p2, i, now_ms=3)
    p1.clear(i)
    with pytest.raises(CredentialError):
        p1.load(i)


@pytest.mark.parametrize("read", ["get", "peek"])
def test_rotation_cannot_replace_a_lease_mid_lookup(monkeypatch, read):
    """Force a competing writer at the snapshot/lease boundary without sleeps."""
    provider = InMemoryCredentialProvider()
    key = identity()
    cache = InMemoryTokenCache(bound_elapsed=True)
    first = provider.put(key, CredentialPair("k1", "s1"))
    old = cache.put(provider, first, access_token="old", issue_sequence=1,
                    expires_at_ms=100_000, now_ms=1)
    load = InMemoryCredentialProvider.load

    def rotate_if_possible():
        if not provider._lock.acquire(blocking=False):
            return None
        try:
            snapshot = provider.put(key, CredentialPair("k2", "s2"))
            return cache.put(provider, snapshot, access_token="new", issue_sequence=2,
                             expires_at_ms=200_000, now_ms=2)
        finally:
            provider._lock.release()

    new = None
    with ThreadPoolExecutor(max_workers=1) as writer:
        def load_during_rotation(self, ident):
            nonlocal new
            snapshot = load(self, ident)
            new = writer.submit(rotate_if_possible).result(timeout=5)
            return snapshot

        with monkeypatch.context() as patch:
            patch.setattr(InMemoryCredentialProvider, "load", load_during_rotation)
            observed = getattr(cache, read)(provider, key, now_ms=2, min_remaining_ms=0)
        if new is None:
            new = writer.submit(rotate_if_possible).result(timeout=5)

    assert new is not None
    assert observed is old or observed is new
    assert cache.peek(provider, key, now_ms=3, min_remaining_ms=0) is new
    assert cache.get(provider, key, now_ms=3) is new


@pytest.mark.parametrize("profile", ["", "abc def", "a/b", "한글", "a"*65, None, 12, True])
def test_identity_profile_validation(profile):
    with pytest.raises(CredentialError):
        identity(profile=profile)


@pytest.mark.parametrize("broker,environment", [("unknown","live"),("db","paper"),("toss","paper"),("ls","paper"),("meritz","paper"),("kis","simulation")])
def test_unverified_environment_is_not_automatically_live(broker, environment):
    with pytest.raises(CredentialError):
        identity(broker, environment)


@pytest.mark.parametrize("key,secret", [('', 'ok'), ('ok',''), (True,'secret'),('a\nb','secret'),('a\x00b','secret'),('a'*4097,'s')])
def test_credential_values_reject_invalid_types_or_control_chars(key,secret):
    with pytest.raises(CredentialError):
        CredentialPair(key,secret)


@pytest.mark.parametrize("now,expires",[(0,0), (10,10),(-1,12),(10,True),(True,10),(10,-1)])
def test_token_expiry_is_strictly_future_time(now,expires):
    p=InMemoryCredentialProvider()
    s=p.put(identity(),CredentialPair('key','secret'))
    with pytest.raises(CredentialError):
        InMemoryTokenCache().put(p,s,access_token='fake',now_ms=now,expires_at_ms=expires)


def test_cross_provider_snapshot_and_stale_revision_refused():
    a,b=InMemoryCredentialProvider(),InMemoryCredentialProvider()
    scope=identity()
    snap=a.put(scope,CredentialPair('a','b'))
    with pytest.raises(CredentialError) as e:
        InMemoryTokenCache().put(b,snap,access_token='token',now_ms=1,expires_at_ms=10)
    assert e.value.kind is CredentialFailure.STALE
    a.put(scope,CredentialPair('a2','b2'))
    with pytest.raises(CredentialError):
        InMemoryTokenCache().put(a,snap,access_token='token',now_ms=1,expires_at_ms=10)


def test_bearer_lease_direct_construction_has_no_leak_or_invalid_clock():
    p = InMemoryCredentialProvider()
    snap = p.put(identity(), CredentialPair('x', 'y'))
    with pytest.raises(CredentialError):
        BearerLease(snap,'bad\nheader',100)
    with pytest.raises(CredentialError):
        BearerLease(snap,'ok',True)
