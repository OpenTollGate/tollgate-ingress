"""TollGate ingress control-plane core.

The first slice covers the object the product actually sells: a public port
lease, plus the DNS projection of that lease. Quote/commit, metering, Cashu
entitlement and the HTTP/MCP API are the next slices.
"""

from .allocator import Conflict, LeaseAllocator, LeaseError, NoPortAvailable, NotFound
from .commerce import (
    CommitManager,
    CommitRequest,
    CommerceError,
    MeterStore,
    QuoteExpired,
    QuoteManager,
    QuoteNotOpen,
    ReceiptManager,
)
from .dns import DnsProvider, DnsReconciler, JsonFileDns, MemoryDns
from .dns_http import CloudflareDns, DeSecDns, UrllibHttp
from .health import EndpointSelector, HttpProbe, Prober
from .models import (
    Commit,
    DnsRecord,
    DnsRecordType,
    Endpoint,
    Lease,
    LeaseState,
    Meter,
    MeterDirection,
    Protocol,
    Provider,
    Quote,
    QuoteState,
    Receipt,
    ReconcileResult,
    Service,
    ServiceType,
    from_iso,
    to_iso,
    utcnow,
)
from .store import Store

__all__ = [
    "CloudflareDns",
    "Commit",
    "CommitManager",
    "CommitRequest",
    "CommerceError",
    "Conflict",
    "DeSecDns",
    "DnsProvider",
    "DnsReconciler",
    "DnsRecord",
    "DnsRecordType",
    "Endpoint",
    "EndpointSelector",
    "HttpProbe",
    "JsonFileDns",
    "Lease",
    "LeaseAllocator",
    "LeaseError",
    "LeaseState",
    "MemoryDns",
    "Meter",
    "MeterDirection",
    "MeterStore",
    "NoPortAvailable",
    "NotFound",
    "Prober",
    "Protocol",
    "Provider",
    "Quote",
    "QuoteExpired",
    "QuoteManager",
    "QuoteNotOpen",
    "QuoteState",
    "Receipt",
    "ReceiptManager",
    "ReconcileResult",
    "Service",
    "ServiceType",
    "Store",
    "UrllibHttp",
    "from_iso",
    "to_iso",
    "utcnow",
]
