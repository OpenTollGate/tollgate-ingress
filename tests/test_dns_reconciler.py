from __future__ import annotations

from datetime import timedelta

import pytest

from tollgate_ingress import (
    DnsRecord,
    DnsRecordType,
    DnsReconciler,
    LeaseAllocator,
    MemoryDns,
    Protocol,
    Provider,
    Service,
    ServiceType,
    Store,
    utcnow,
)


@pytest.fixture()
def store(tmp_path):
    db = Store(tmp_path / "dns.db")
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


def test_reconcile_creates_a_and_txt(store) -> None:
    lease = LeaseAllocator(store).allocate(
        "s1", "payer-a", dns_name="home.ingress.example"
    )
    dns = MemoryDns()
    result = DnsReconciler(store, dns, "ingress.example").reconcile()

    assert result.created == 2
    records = {(r.name, r.type): r for r in dns.list_records("ingress.example")}
    assert records[("home.ingress.example", DnsRecordType.A)].value == "203.0.113.10"
    assert records[("_lease.home.ingress.example", DnsRecordType.TXT)].value == lease.id


def test_reconcile_updates_value(store) -> None:
    allocator = LeaseAllocator(store)
    first = allocator.allocate("s1", "payer-a", dns_name="home.ingress.example")
    dns = MemoryDns()
    reconciler = DnsReconciler(store, dns, "ingress.example")
    reconciler.reconcile()

    allocator.release(first.id)
    allocator.allocate(
        "s1",
        "payer-b",
        public_ip="203.0.113.11",
        dns_name="home.ingress.example",
    )
    result = reconciler.reconcile()

    assert result.updated == 2
    records = {(r.name, r.type): r for r in dns.list_records("ingress.example")}
    assert records[("home.ingress.example", DnsRecordType.A)].value == "203.0.113.11"


def test_orphan_owned_record_is_deleted(store) -> None:
    dns = MemoryDns()
    dns.ensure_record(
        DnsRecord(
            zone="ingress.example",
            name="old.ingress.example",
            type=DnsRecordType.A,
            value="203.0.113.1",
            lease_id="gone",
            owned=True,
            updated_at=utcnow() - timedelta(seconds=600),
        )
    )
    result = DnsReconciler(store, dns, "ingress.example").reconcile()
    assert result.deleted == 1
    assert dns.list_records("ingress.example") == []


def test_recent_orphan_is_skipped(store) -> None:
    dns = MemoryDns()
    dns.ensure_record(
        DnsRecord(
            zone="ingress.example",
            name="recent.ingress.example",
            type=DnsRecordType.A,
            value="203.0.113.2",
            lease_id="recent",
            owned=True,
            updated_at=utcnow(),
        )
    )
    result = DnsReconciler(store, dns, "ingress.example").reconcile()
    assert result.deleted == 0
    assert result.skipped == 1


def test_unowned_record_is_skipped(store) -> None:
    dns = MemoryDns()
    dns.ensure_record(
        DnsRecord(
            zone="ingress.example",
            name="legacy.ingress.example",
            type=DnsRecordType.A,
            value="203.0.113.3",
            owned=False,
            updated_at=utcnow() - timedelta(seconds=600),
        )
    )
    result = DnsReconciler(store, dns, "ingress.example").reconcile()
    assert result.deleted == 0
    assert result.skipped == 1


def test_ptr_only_when_requested(store) -> None:
    allocator = LeaseAllocator(store)
    allocator.allocate(
        "s1",
        "payer-a",
        dns_name="home.ingress.example",
        ptr_name="10.113.0.203.in-addr.arpa",
    )
    dns = MemoryDns()
    DnsReconciler(store, dns, "ingress.example").reconcile()
    records = {(r.name, r.type): r for r in dns.list_records("ingress.example")}
    assert records[("10.113.0.203.in-addr.arpa", DnsRecordType.PTR)].value == (
        "home.ingress.example"
    )
