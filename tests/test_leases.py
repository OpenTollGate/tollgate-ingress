from __future__ import annotations

from datetime import timedelta

import pytest

from tollgate_ingress import (
    Conflict,
    LeaseAllocator,
    LeaseState,
    NotFound,
    Protocol,
    Provider,
    Service,
    ServiceType,
    Store,
    utcnow,
)


@pytest.fixture()
def store(tmp_path):
    db = Store(tmp_path / "leases.db")
    db.initialize()
    db.add_provider(Provider(id="p1", name="Test provider"))
    db.add_service(
        Service(
            id="s1",
            provider_id="p1",
            type=ServiceType.INGRESS,
            protocol=Protocol.TCP,
            public_ip="203.0.113.10",
            port_start=10000,
            port_end=10005,
            target="fd00::1:8080",
        )
    )
    yield db
    db.close()


def test_allocates_first_free_port(store) -> None:
    allocator = LeaseAllocator(store)
    first = allocator.allocate("s1", "payer-a")
    second = allocator.allocate("s1", "payer-b")
    assert (first.port_start, first.port_end) == (10000, 10000)
    assert (second.port_start, second.port_end) == (10001, 10001)


def test_explicit_port_conflict(store) -> None:
    allocator = LeaseAllocator(store)
    allocator.allocate("s1", "payer-a", port=10002)
    with pytest.raises(Conflict):
        allocator.allocate("s1", "payer-b", port=10002)


def test_released_port_is_reused(store) -> None:
    allocator = LeaseAllocator(store)
    first = allocator.allocate("s1", "payer-a")
    allocator.release(first.id)
    again = allocator.allocate("s1", "payer-b")
    assert (again.port_start, again.port_end) == (10000, 10000)


def test_overlapping_range_conflicts(store) -> None:
    allocator = LeaseAllocator(store)
    allocator.allocate("s1", "payer-a", port_start=10000, port_end=10001)
    with pytest.raises(Conflict):
        allocator.allocate("s1", "payer-b", port_start=10001, port_end=10002)


def test_expired_port_is_reused(store) -> None:
    allocator = LeaseAllocator(store)
    allocator.allocate(
        "s1",
        "payer-a",
        ttl_seconds=10,
        now=utcnow() - timedelta(seconds=60),
    )
    store.expire_leases(utcnow())
    again = allocator.allocate("s1", "payer-b")
    assert (again.port_start, again.port_end) == (10000, 10000)


def test_dedicated_ip_does_not_conflict_across_addresses(store) -> None:
    allocator = LeaseAllocator(store)
    allocator.allocate("s1", "payer-a", public_ip="203.0.113.10", port=10003)
    other = allocator.allocate("s1", "payer-b", public_ip="203.0.113.11", port=10003)
    assert other.public_ip == "203.0.113.11"
    assert other.port_start == 10003


def test_renew_extends_expiry(store) -> None:
    allocator = LeaseAllocator(store)
    lease = allocator.allocate("s1", "payer-a", ttl_seconds=60)
    before = lease.expires_at
    renewed = allocator.renew(lease.id, ttl_seconds=3600)
    assert renewed.expires_at > before


def test_quota_exhaustion_expires_lease(store) -> None:
    allocator = LeaseAllocator(store)
    lease = allocator.allocate("s1", "payer-a", quota_bytes=100)
    updated = allocator.record_usage(lease.id, 100)
    assert updated.state is LeaseState.EXPIRED
    assert updated.remaining_bytes == 0


def test_missing_service(store) -> None:
    with pytest.raises(NotFound):
        LeaseAllocator(store).allocate("missing", "payer-a")


def test_invalid_port(store) -> None:
    with pytest.raises(ValueError):
        LeaseAllocator(store).allocate("s1", "payer-a", port=0)
