"""TollGate ingress control-plane core.

The first slice covers the object the product actually sells: a public port
lease, plus the DNS projection of that lease. Quote/commit, metering, Cashu
entitlement and the HTTP/MCP API are the next slices.
"""

from .adapters import (
    MICROVPN_MAX_CLIENTS,
    MicroVpnAllocation,
    ShcAllocation,
    ShcForward,
)
from .agent import (
    CommandTunnelDriver,
    IngressAgent,
    MemoryTunnelDriver,
    ReconcileReport,
    SyntheticProbe,
    TunnelDriver,
)
from .allocator import Conflict, LeaseAllocator, LeaseError, NoPortAvailable, NotFound
from .apply import ApplyResult, DataPlaneError, NftablesApplier
from .cashu import (
    CashuGateway,
    CashuResult,
    CommandCashuGateway,
    MemoryCashu,
    SettlementManager,
)
from .counters import CounterReader, LeaseCounter, parse_nft_json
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
from .dataplane import (
    ForwardPlan,
    make_forward_plan,
    render_forward,
    render_nftables,
    render_table,
)
from .dns import DnsProvider, DnsReconciler, JsonFileDns, MemoryDns
from .fips import FipsRouteApplier, FipsRouteApplyResult
from .dns_http import CloudflareDns, DeSecDns, UrllibHttp
from .groups import (
    GROUP_TIERS,
    VIP_KINDS,
    GroupSelector,
    settlement_split,
)
from .health import EndpointSelector, HttpProbe, Prober
from .profiles import (
    WireGuardPeer,
    render_fips_forward,
    render_wireguard_peer,
    validate_fips_target,
)
from .models import (
    CashuPayment,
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
    ProviderGroup,
    Quote,
    QuoteState,
    Receipt,
    ReconcileResult,
    Service,
    ServiceType,
    Tunnel,
    Vip,
    from_iso,
    to_iso,
    utcnow,
)
from .store import Store
from .site import SiteError, load_site, render_site, validate_site
from .wireguard import WireGuardApplier, WireGuardApplyResult

__all__ = [
    "ApplyResult",
    "CashuGateway",
    "CashuPayment",
    "CashuResult",
    "CloudflareDns",
    "CommandCashuGateway",
    "CommandTunnelDriver",
    "Commit",
    "CommitManager",
    "CommitRequest",
    "CommerceError",
    "CounterReader",
    "Conflict",
    "DataPlaneError",
    "DeSecDns",
    "DnsProvider",
    "FipsRouteApplier",
    "FipsRouteApplyResult",
    "ForwardPlan",
    "DnsReconciler",
    "DnsRecord",
    "DnsRecordType",
    "Endpoint",
    "GROUP_TIERS",
    "EndpointSelector",
    "GroupSelector",
    "HttpProbe",
    "IngressAgent",
    "JsonFileDns",
    "Lease",
    "LeaseAllocator",
    "LeaseCounter",
    "LeaseError",
    "LeaseState",
    "MemoryDns",
    "Meter",
    "MeterDirection",
    "MICROVPN_MAX_CLIENTS",
    "MemoryCashu",
    "MemoryTunnelDriver",
    "MeterStore",
    "MicroVpnAllocation",
    "NftablesApplier",
    "NoPortAvailable",
    "NotFound",
    "Prober",
    "Protocol",
    "Provider",
    "ProviderGroup",
    "Quote",
    "QuoteExpired",
    "QuoteManager",
    "QuoteNotOpen",
    "QuoteState",
    "Receipt",
    "ReceiptManager",
    "ReconcileReport",
    "ReconcileResult",
    "Service",
    "ServiceType",
    "SettlementManager",
    "ShcAllocation",
    "ShcForward",
    "SiteError",
    "Store",
    "SyntheticProbe",
    "Tunnel",
    "TunnelDriver",
    "UrllibHttp",
    "VIP_KINDS",
    "Vip",
    "WireGuardApplier",
    "WireGuardApplyResult",
    "WireGuardPeer",
    "from_iso",
    "load_site",
    "make_forward_plan",
    "parse_nft_json",
    "render_fips_forward",
    "render_forward",
    "render_nftables",
    "render_site",
    "render_table",
    "render_wireguard_peer",
    "settlement_split",
    "to_iso",
    "utcnow",
    "validate_fips_target",
    "validate_site",
]
