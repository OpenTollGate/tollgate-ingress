from __future__ import annotations

from datetime import timedelta

import pytest

from tollgate_ingress import (
    CommitManager,
    CommitRequest,
    Conflict,
    LeaseAllocator,
    LeaseState,
    MeterStore,
    NotFound,
    Protocol,
    Provider,
    QuoteExpired,
    QuoteManager,
    QuoteNotOpen,
    QuoteState,
    ReceiptManager,
    Service,
    ServiceType,
    Store,
    utcnow,
)


@pytest.fixture()
def store(tmp_path):
    db = Store(tmp_path / "commerce.db")
    db.initialize()
    db.add_provider(Provider(id="p1", name="Test provider", payment_methods=["cashu"]))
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


def test_quote_expires(store) -> None:
    manager = QuoteManager(store)
    quote = manager.create("s1", 1000, ttl_seconds=10, now=utcnow() - timedelta(seconds=60))
    assert manager.expire(utcnow()) == 1
    refreshed = manager.get(quote.id)
    assert refreshed.state is QuoteState.EXPIRED
    with pytest.raises(QuoteExpired):
        CommitManager(store).commit(quote.id, "payer", "key-expired")


def test_commit_allocates_and_is_idempotent(store) -> None:
    quote = QuoteManager(store).create("s1", 1000)
    manager = CommitManager(store)
    commit, leases = manager.commit(
        quote.id, "payer-a", "idem-1", dns_name="home.ingress.example"
    )
    assert len(leases) == 1
    assert leases[0].port_start == 10000

    replay, replay_leases = manager.commit(quote.id, "payer-a", "idem-1")
    assert replay.id == commit.id
    assert [lease.id for lease in replay_leases] == [lease.id for lease in leases]
    assert len(store.list_leases()) == 1


def test_quote_cannot_be_committed_twice(store) -> None:
    quote = QuoteManager(store).create("s1", 1000)
    manager = CommitManager(store)
    manager.commit(quote.id, "payer-a", "idem-1")
    with pytest.raises(QuoteNotOpen):
        manager.commit(quote.id, "payer-b", "idem-2")


def test_commit_conflict_leaves_quote_open(store) -> None:
    LeaseAllocator(store).allocate("s1", "holder", port=10000)
    quote = QuoteManager(store).create("s1", 1000)
    with pytest.raises(Conflict):
        CommitManager(store).commit(quote.id, "payer", "idem-conflict", port=10000)
    assert store.get_quote(quote.id).state is QuoteState.OPEN


def test_meter_is_directional_and_additive(store) -> None:
    quote = QuoteManager(store).create("s1", 1000)
    _, leases = CommitManager(store).commit(quote.id, "payer", "idem-meter")
    lease = leases[0]

    meters = MeterStore(store)
    meters.record(lease.id, "ingress", 100)
    meters.record(lease.id, "ingress", 50)
    meters.record(lease.id, "egress", 25)

    current = {meter.direction.value: meter for meter in meters.list(lease.id)}
    assert current["ingress"].bytes == 150
    assert current["egress"].bytes == 25
    assert store.get_lease(lease.id).used_bytes == 175


def test_quota_exhaustion_expires_lease(store) -> None:
    quote = QuoteManager(store).create("s1", 1000)
    _, leases = CommitManager(store).commit(
        quote.id, "payer", "idem-quota", quota_bytes=100
    )
    MeterStore(store).record(leases[0].id, "egress", 100)
    assert store.get_lease(leases[0].id).state is LeaseState.EXPIRED


def test_receipt_sums_directions_and_rate(store) -> None:
    quote = QuoteManager(store).create("s1", 1000, rate_msat_per_byte=2)
    commit, leases = CommitManager(store).commit(quote.id, "payer", "idem-receipt")
    lease = leases[0]

    meters = MeterStore(store)
    meters.record(lease.id, "ingress", 10)
    meters.record(lease.id, "egress", 20)

    receipt = ReceiptManager(store).create(commit.id, lease.id)
    assert receipt.bytes_in == 10
    assert receipt.bytes_out == 20
    assert receipt.msat == 1000 + 2 * 30
    assert receipt.provider_id == "p1"


def add_second_service(store) -> None:
    store.add_service(
        Service(
            id="s2",
            provider_id="p1",
            type=ServiceType.INGRESS,
            protocol=Protocol.TCP,
            public_ip="203.0.113.11",
            port_start=10000,
            port_end=10005,
            target="fd00::2:8080",
        )
    )


def test_multi_leg_commit_allocates_all(store) -> None:
    add_second_service(store)
    first = QuoteManager(store).create("s1", 1000, rate_msat_per_byte=1)
    second = QuoteManager(store).create("s2", 2000, rate_msat_per_byte=2)

    commit, leases = CommitManager(store).commit_many(
        "payer",
        "multi-1",
        [CommitRequest(first.id), CommitRequest(second.id)],
    )

    assert [lease.service_id for lease in leases] == ["s1", "s2"]
    assert store.get_quote(first.id).state is QuoteState.COMMITTED
    assert store.get_quote(second.id).state is QuoteState.COMMITTED
    assert {quote.id for quote in store.list_commit_quotes(commit.id)} == {
        first.id,
        second.id,
    }
    assert store.get_quote_for_lease(commit.id, leases[1].id).id == second.id


def test_multi_leg_rolls_back_on_conflict(store) -> None:
    add_second_service(store)
    LeaseAllocator(store).allocate("s2", "holder", port=10000)
    first = QuoteManager(store).create("s1", 1000)
    second = QuoteManager(store).create("s2", 2000)

    with pytest.raises(Conflict):
        CommitManager(store).commit_many(
            "payer",
            "multi-2",
            [CommitRequest(first.id), CommitRequest(second.id, port=10000)],
        )

    assert store.get_quote(first.id).state is QuoteState.OPEN
    assert store.get_quote(second.id).state is QuoteState.OPEN
    assert store.list_commits() == []
    assert [lease for lease in store.list_leases() if lease.service_id == "s1"] == []


def test_multi_leg_is_idempotent(store) -> None:
    add_second_service(store)
    first = QuoteManager(store).create("s1", 1000)
    second = QuoteManager(store).create("s2", 2000)
    manager = CommitManager(store)

    commit, leases = manager.commit_many(
        "payer",
        "multi-3",
        [CommitRequest(first.id), CommitRequest(second.id)],
    )
    replay, replay_leases = manager.commit_many(
        "payer",
        "multi-3",
        [CommitRequest(first.id), CommitRequest(second.id)],
    )
    assert replay.id == commit.id
    assert [lease.id for lease in replay_leases] == [lease.id for lease in leases]


def test_multi_leg_receipt_uses_matching_quote(store) -> None:
    add_second_service(store)
    first = QuoteManager(store).create("s1", 1000)
    second = QuoteManager(store).create("s2", 2000, rate_msat_per_byte=2)
    commit, leases = CommitManager(store).commit_many(
        "payer",
        "multi-4",
        [CommitRequest(first.id), CommitRequest(second.id)],
    )
    MeterStore(store).record(leases[1].id, "egress", 10)
    receipt = ReceiptManager(store).create(commit.id, leases[1].id)
    assert receipt.msat == 2000 + 2 * 10


def test_receipt_rejects_a_foreign_lease(store) -> None:
    first_quote = QuoteManager(store).create("s1", 1000)
    first_commit, _ = CommitManager(store).commit(
        first_quote.id, "payer-a", "idem-a"
    )

    store.add_service(
        Service(
            id="s2",
            provider_id="p1",
            type=ServiceType.INGRESS,
            protocol=Protocol.TCP,
            public_ip="203.0.113.11",
            port_start=10000,
            port_end=10005,
            target="fd00::2:8080",
        )
    )
    second_quote = QuoteManager(store).create("s2", 1000)
    _, second_leases = CommitManager(store).commit(
        second_quote.id, "payer-b", "idem-b"
    )

    with pytest.raises(NotFound):
        ReceiptManager(store).create(first_commit.id, second_leases[0].id)
