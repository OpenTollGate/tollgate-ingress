"""Lease allocation.

The allocator owns one rule: a public port cannot be leased twice for the same
public IP, protocol and overlapping range. It uses a single SQLite
`BEGIN IMMEDIATE` transaction for the check-and-insert, so two concurrent
callers cannot both win the same port.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from .models import Lease, LeaseState, Protocol, utcnow
from .store import Store


class LeaseError(Exception):
    """Base class for lease failures."""


class NotFound(LeaseError):
    """The service or lease does not exist."""


class Conflict(LeaseError):
    """The requested port/range is already held."""


class NoPortAvailable(LeaseError):
    """No port in the service range is free."""


class LeaseAllocator:
    def __init__(self, store: Store):
        self.store = store

    def allocate(
        self,
        service_id: str,
        payer_id: str,
        *,
        public_ip: str | None = None,
        protocol: Protocol | str | None = None,
        port: int | None = None,
        port_start: int | None = None,
        port_end: int | None = None,
        target: str | None = None,
        ttl_seconds: int = 3600,
        quota_bytes: int = 0,
        dns_name: str = "",
        dedicated_ip: bool = False,
        ptr_name: str = "",
        now: datetime | None = None,
        _in_transaction: bool = False,
    ) -> Lease:
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds must be zero or positive")
        if quota_bytes < 0:
            raise ValueError("quota_bytes must be zero or positive")

        when = now or utcnow()
        self.store.expire_leases(when)

        service = self.store.get_service(service_id)
        if service is None:
            raise NotFound(f"service not found: {service_id}")

        address = public_ip or service.public_ip
        if not address:
            raise ValueError("a public_ip is required (on the service or the request)")

        proto = Protocol(protocol or service.protocol)
        target_value = target if target is not None else service.target
        if not target_value:
            raise ValueError("a target is required (on the service or the request)")

        start, end = self._choose_range(
            service, address, proto, port, port_start, port_end
        )
        expires_at = when + timedelta(seconds=ttl_seconds)

        lease = Lease(
            id=f"lease-{uuid.uuid4().hex[:16]}",
            service_id=service_id,
            payer_id=payer_id,
            public_ip=address,
            protocol=proto,
            port_start=start,
            port_end=end,
            target=target_value,
            state=LeaseState.ACTIVE,
            expires_at=expires_at,
            quota_bytes=quota_bytes,
            dns_name=dns_name or service.dns_name,
            dedicated_ip=dedicated_ip,
            ptr_name=ptr_name,
            created_at=when,
            updated_at=when,
        )

        if _in_transaction:
            self._check_and_add(lease)
        else:
            with self.store.transaction():
                self._check_and_add(lease)

        return lease

    def _check_and_add(self, lease: Lease) -> None:
        overlap = self.store.overlapping_leases(
            lease.public_ip,
            lease.protocol,
            lease.port_start,
            lease.port_end,
        )
        if overlap:
            held = ", ".join(
                f"{item.port_start}-{item.port_end} ({item.id})" for item in overlap
            )
            raise Conflict(
                f"{lease.public_ip}/{lease.protocol.value} already holds {held}"
            )
        self.store.add_lease(lease)

    def _choose_range(
        self,
        service,
        public_ip: str,
        protocol: Protocol,
        port: int | None,
        port_start: int | None,
        port_end: int | None,
    ) -> tuple[int, int]:
        if port is not None:
            start = end = int(port)
        elif port_start is not None or port_end is not None:
            if port_start is None:
                port_start = port_end
            if port_end is None:
                port_end = port_start
            start, end = sorted((int(port_start), int(port_end)))
        else:
            start, end = int(service.port_start), int(service.port_end)
            if start <= 0 or end < start:
                raise NoPortAvailable(
                    f"service {service.id} has no allocatable port range"
                )
            for candidate in range(start, end + 1):
                if not self.store.overlapping_leases(
                    public_ip, protocol, candidate, candidate
                ):
                    start = end = candidate
                    break
            else:
                raise NoPortAvailable(
                    f"no free port in {public_ip}/{protocol.value} "
                    f"{start}-{end}"
                )

        if not (1 <= start <= end <= 65535):
            raise ValueError(f"invalid port range: {start}-{end}")
        return start, end

    def release(self, lease_id: str, now: datetime | None = None) -> Lease:
        lease = self.store.get_lease(lease_id)
        if lease is None:
            raise NotFound(f"lease not found: {lease_id}")
        updated = self.store.set_lease_state(lease_id, LeaseState.REVOKED, now)
        assert updated is not None
        return updated

    def renew(
        self, lease_id: str, ttl_seconds: int = 3600, now: datetime | None = None
    ) -> Lease:
        lease = self.store.get_lease(lease_id)
        if lease is None:
            raise NotFound(f"lease not found: {lease_id}")
        if lease.state not in (LeaseState.ACTIVE, LeaseState.COMMITTED):
            raise Conflict(f"cannot renew a {lease.state.value} lease")
        when = now or utcnow()
        updated = self.store.renew_lease(
            lease_id, when + timedelta(seconds=ttl_seconds), when
        )
        assert updated is not None
        return updated

    def record_usage(
        self, lease_id: str, byte_count: int, now: datetime | None = None
    ) -> Lease:
        lease = self.store.get_lease(lease_id)
        if lease is None:
            raise NotFound(f"lease not found: {lease_id}")
        updated = self.store.record_usage(lease_id, byte_count, now)
        assert updated is not None
        if updated.quota_bytes > 0 and updated.used_bytes >= updated.quota_bytes:
            updated = self.store.set_lease_state(
                lease_id, LeaseState.EXPIRED, now
            ) or updated
        return updated
