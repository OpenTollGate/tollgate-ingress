"""Transport-independent core objects.

Nothing here mentions L2, MAC addresses, ndsctl, nftables, or a fixed port.
The transport profile owns those. The core owns identity, service, endpoint,
lease, DNS and the state those objects share.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def from_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value).astimezone(timezone.utc)


class ServiceType(str, Enum):
    EGRESS = "egress"
    INGRESS = "ingress"
    BONDING = "bonding"
    PORTAL = "portal"


class Protocol(str, Enum):
    TCP = "tcp"
    UDP = "udp"
    ANY = "any"


class LeaseState(str, Enum):
    QUOTED = "quoted"
    COMMITTED = "committed"
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"


class QuoteState(str, Enum):
    OPEN = "open"
    COMMITTED = "committed"
    EXPIRED = "expired"


class MeterDirection(str, Enum):
    INGRESS = "ingress"
    EGRESS = "egress"


class DnsRecordType(str, Enum):
    A = "A"
    AAAA = "AAAA"
    CNAME = "CNAME"
    TXT = "TXT"
    PTR = "PTR"


@dataclass
class Provider:
    """An operator or provider group that sells a service."""

    id: str
    name: str
    jurisdiction: str = ""
    payment_methods: list[str] = field(default_factory=list)
    reputation: float = 0.0
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class ProviderGroup:
    """A set of providers sharing a service name or VIP."""

    id: str
    name: str
    providers: list[str] = field(default_factory=list)
    dns_name: str = ""
    tier: str = "dns"
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class Vip:
    """A stable address owned by a provider group."""

    id: str
    group_id: str
    address: str
    kind: str = "dns"
    health: str = "unknown"
    priority: int = 100
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class Service:
    """What is sold: egress data, an ingress port, a bonding leg, or portal access."""

    id: str
    provider_id: str
    type: ServiceType
    protocol: Protocol
    public_ip: str = ""
    port_start: int = 0
    port_end: int = 0
    target: str = ""
    dns_name: str = ""
    tls_mode: str = "none"
    health: str = "unknown"
    aup: str = ""
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class Endpoint:
    """One address at which a service can be reached."""

    id: str
    service_id: str
    public_ip: str
    path: str
    health: str = "unknown"
    priority: int = 100
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class Tunnel:
    """One ingress tunnel from the home service to an ingress point."""

    id: str
    service_id: str
    ingress_id: str
    kind: str
    endpoint: str
    health: str = "unknown"
    priority: int = 100
    desired: bool = True
    start_command: str = ""
    stop_command: str = ""
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class Lease:
    """A public port or range leased to one payer and one target."""

    id: str
    service_id: str
    payer_id: str
    public_ip: str
    protocol: Protocol
    port_start: int
    port_end: int
    target: str
    state: LeaseState
    expires_at: datetime | None
    quota_bytes: int = 0
    used_bytes: int = 0
    dns_name: str = ""
    dedicated_ip: bool = False
    ptr_name: str = ""
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    @property
    def ports(self) -> range:
        return range(self.port_start, self.port_end + 1)

    @property
    def remaining_bytes(self) -> int | None:
        if self.quota_bytes <= 0:
            return None
        return max(0, self.quota_bytes - self.used_bytes)


@dataclass
class Quote:
    """A priced offer for a service, before the payer commits."""

    id: str
    service_id: str
    provider_id: str
    price_msat: int
    rate_msat_per_byte: int = 0
    unit: str = "byte"
    amount: int = 0
    package: str = ""
    state: QuoteState = QuoteState.OPEN
    expires_at: datetime | None = None
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class Commit:
    """An atomic purchase of one or more leases against a quote."""

    id: str
    quote_id: str
    payer_id: str
    idempotency_key: str
    state: str = "committed"
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class Meter:
    """Directional usage for one lease."""

    lease_id: str
    direction: MeterDirection
    bytes: int = 0
    packets: int = 0
    connections: int = 0
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class Receipt:
    """A leg-attributed snapshot of usage and price."""

    id: str
    commit_id: str
    lease_id: str
    provider_id: str
    bytes_in: int
    bytes_out: int
    msat: int
    signature: str = ""
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class CashuPayment:
    """A settlement attempt for a receipt. The token itself is never stored."""

    id: str
    receipt_id: str
    mint: str
    amount_msat: int
    token_hash: str
    state: str
    detail: str = ""
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class DnsRecord:
    """A DNS record derived from a lease. DNS is a projection, not the truth."""

    zone: str
    name: str
    type: DnsRecordType
    value: str
    ttl: int = 60
    lease_id: str = ""
    owned: bool = False
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class ReconcileResult:
    created: int = 0
    updated: int = 0
    deleted: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
