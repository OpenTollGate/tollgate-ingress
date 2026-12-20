"""Command-line surface for the control-plane core.

    python -m tollgate_ingress.cli --db ingress.db init
    python -m tollgate_ingress.cli --db ingress.db provider-add ...
    python -m tollgate_ingress.cli --db ingress.db service-add ...
    python -m tollgate_ingress.cli --db ingress.db lease-allocate ...
    python -m tollgate_ingress.cli --db ingress.db lease-list
    python -m tollgate_ingress.cli --db ingress.db lease-release --id ...
    python -m tollgate_ingress.cli --db ingress.db dns-reconcile --zone example.org
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from dataclasses import asdict
from datetime import datetime
from enum import Enum
from pathlib import Path

from .agent import (
    CommandTunnelDriver,
    IngressAgent,
    MemoryTunnelDriver,
    SyntheticProbe,
)
from .allocator import Conflict, LeaseAllocator, NotFound
from .cashu import CommandCashuGateway, SettlementManager
from .counters import CounterReader
from .commerce import (
    CommitManager,
    CommerceError,
    MeterStore,
    QuoteManager,
    ReceiptManager,
)
from .apply import DataPlaneError, NftablesApplier
from .dataplane import make_forward_plan, render_forward
from .dns import DnsReconciler, JsonFileDns
from .dns_http import CloudflareDns
from .fips import FipsRouteApplier
from .groups import GROUP_TIERS, VIP_KINDS, GroupSelector
from .health import EndpointSelector, HttpProbe
from .mcp import serve as mcp_serve
from .profiles import WireGuardPeer, render_fips_forward, render_wireguard_peer
from .wireguard import WireGuardApplier
from .models import (
    DnsRecord,
    DnsRecordType,
    Endpoint,
    LeaseState,
    MeterDirection,
    Protocol,
    Provider,
    ProviderGroup,
    QuoteState,
    Service,
    ServiceType,
    Tunnel,
    Vip,
    to_iso,
)
from .store import Store


def _default(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return to_iso(value)
    return str(value)


def _json(value) -> None:
    print(json.dumps(value, default=_default, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tollgate-ingress",
        description="Paid public ingress: leases and the DNS projection",
    )
    parser.add_argument("--db", default="tollgate-ingress.db")

    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("init", help="create the SQLite schema")
    commands.add_parser("status", help="show row counts")

    provider = commands.add_parser("provider-add", help="add a provider")
    provider.add_argument("--id", required=True)
    provider.add_argument("--name", required=True)
    provider.add_argument("--jurisdiction", default="")
    provider.add_argument("--payment", action="append", default=[])

    service = commands.add_parser("service-add", help="add a service")
    service.add_argument("--id", required=True)
    service.add_argument("--provider", required=True)
    service.add_argument("--type", choices=[x.value for x in ServiceType], required=True)
    service.add_argument("--protocol", choices=[x.value for x in Protocol], required=True)
    service.add_argument("--public-ip", default="")
    service.add_argument("--port-start", type=int, default=0)
    service.add_argument("--port-end", type=int, default=0)
    service.add_argument("--target", default="")
    service.add_argument("--dns-name", default="")
    service.add_argument("--tls-mode", default="none")

    allocate = commands.add_parser("lease-allocate", help="allocate a port or range")
    allocate.add_argument("--service", required=True)
    allocate.add_argument("--payer", required=True)
    allocate.add_argument("--public-ip")
    allocate.add_argument("--protocol", choices=[x.value for x in Protocol])
    allocate.add_argument("--port", type=int)
    allocate.add_argument("--port-start", type=int)
    allocate.add_argument("--port-end", type=int)
    allocate.add_argument("--target")
    allocate.add_argument("--ttl", type=int, default=3600)
    allocate.add_argument("--quota-bytes", type=int, default=0)
    allocate.add_argument("--dns-name", default="")
    allocate.add_argument("--dedicated-ip", action="store_true")
    allocate.add_argument("--ptr-name", default="")

    listing = commands.add_parser("lease-list", help="list leases")
    listing.add_argument("--state", choices=[x.value for x in LeaseState])
    listing.add_argument("--service")

    release = commands.add_parser("lease-release", help="revoke a lease")
    release.add_argument("--id", required=True)

    renew = commands.add_parser("lease-renew", help="extend a lease")
    renew.add_argument("--id", required=True)
    renew.add_argument("--ttl", type=int, default=3600)

    quote = commands.add_parser("quote-create", help="create a priced offer")
    quote.add_argument("--service", required=True)
    quote.add_argument("--price-msat", type=int, required=True)
    quote.add_argument("--rate-msat-per-byte", type=int, default=0)
    quote.add_argument("--unit", default="byte")
    quote.add_argument("--amount", type=int, default=0)
    quote.add_argument("--package", default="")
    quote.add_argument("--ttl", type=int, default=300)

    quotes = commands.add_parser("quote-list", help="list quotes")
    quotes.add_argument("--state", choices=[x.value for x in QuoteState])

    commit = commands.add_parser("commit-create", help="purchase a quote")
    commit.add_argument("--quote", required=True)
    commit.add_argument("--payer", required=True)
    commit.add_argument("--idempotency-key", required=True)
    commit.add_argument("--public-ip")
    commit.add_argument("--protocol", choices=[x.value for x in Protocol])
    commit.add_argument("--port", type=int)
    commit.add_argument("--port-start", type=int)
    commit.add_argument("--port-end", type=int)
    commit.add_argument("--target")
    commit.add_argument("--ttl", type=int)
    commit.add_argument("--quota-bytes", type=int, default=0)
    commit.add_argument("--dns-name", default="")
    commit.add_argument("--dedicated-ip", action="store_true")
    commit.add_argument("--ptr-name", default="")

    commits = commands.add_parser("commit-list", help="list commits")

    endpoint = commands.add_parser("endpoint-add", help="add a service endpoint")
    endpoint.add_argument("--id", required=True)
    endpoint.add_argument("--service", required=True)
    endpoint.add_argument("--public-ip", required=True)
    endpoint.add_argument("--path", default="direct")
    endpoint.add_argument("--priority", type=int, default=100)
    endpoint.add_argument("--health", choices=["up", "down", "unknown"], default="unknown")

    endpoints = commands.add_parser("endpoint-list", help="list endpoints")
    endpoints.add_argument("--service")

    select = commands.add_parser("endpoint-select", help="pick a healthy endpoint")
    select.add_argument("--service", required=True)
    select.add_argument("--allow-unknown", action="store_true")

    mark = commands.add_parser("endpoint-mark", help="set endpoint health")
    mark.add_argument("--id", required=True)
    mark.add_argument("--health", choices=["up", "down", "unknown"], required=True)

    probe = commands.add_parser("endpoint-probe", help="probe endpoints and update health")
    probe.add_argument("--service", required=True)
    probe.add_argument("--url-template", default="https://{host}/")
    probe.add_argument("--timeout", type=float, default=5.0)

    group = commands.add_parser("group-add", help="add a provider group")
    group.add_argument("--id", required=True)
    group.add_argument("--name", required=True)
    group.add_argument("--provider", action="append", default=[])
    group.add_argument("--dns-name", default="")
    group.add_argument("--tier", choices=GROUP_TIERS, default="dns")

    groups = commands.add_parser("group-list", help="list provider groups")
    groups.add_argument("--id")

    vip = commands.add_parser("vip-add", help="add a group VIP")
    vip.add_argument("--id", required=True)
    vip.add_argument("--group", required=True)
    vip.add_argument("--address", required=True)
    vip.add_argument("--kind", choices=VIP_KINDS, default="dns")
    vip.add_argument("--priority", type=int, default=100)
    vip.add_argument("--health", choices=["up", "down", "unknown"], default="unknown")

    vips = commands.add_parser("vip-list", help="list group VIPs")
    vips.add_argument("--group")

    select = commands.add_parser("group-select", help="pick a healthy group VIP")
    select.add_argument("--group", required=True)
    select.add_argument("--allow-unknown", action="store_true")

    vip_mark = commands.add_parser("vip-mark", help="set VIP health")
    vip_mark.add_argument("--id", required=True)
    vip_mark.add_argument("--health", choices=["up", "down", "unknown"], required=True)

    split = commands.add_parser("group-settlement", help="split receipts by provider")
    split.add_argument("--group", required=True)

    tunnel = commands.add_parser("tunnel-add", help="add an ingress tunnel")
    tunnel.add_argument("--id", required=True)
    tunnel.add_argument("--service", required=True)
    tunnel.add_argument("--ingress", required=True)
    tunnel.add_argument("--kind", default="command")
    tunnel.add_argument("--endpoint", required=True)
    tunnel.add_argument("--priority", type=int, default=100)
    tunnel.add_argument("--health", choices=["up", "down", "unknown"], default="unknown")
    tunnel.add_argument("--desired", action=argparse.BooleanOptionalAction, default=True)
    tunnel.add_argument("--start-command", default="")
    tunnel.add_argument("--stop-command", default="")

    tunnels = commands.add_parser("tunnel-list", help="list ingress tunnels")
    tunnels.add_argument("--service")

    reconcile = commands.add_parser("tunnel-reconcile", help="make-before-break reconcile")
    reconcile.add_argument("--service", required=True)
    reconcile.add_argument("--apply", action="store_true",
                          help="run the start/stop commands; default is a dry run")

    synthetic = commands.add_parser("synthetic-probe", help="probe a service's ingress")
    synthetic.add_argument("--service", required=True)
    synthetic.add_argument("--url-template", default="https://{host}/")
    synthetic.add_argument("--timeout", type=float, default=5.0)

    commands.add_parser("mcp-serve", help="serve MCP over stdio")

    forward = commands.add_parser("forward-render", help="render a lease to nftables")
    forward.add_argument("--lease", required=True)
    forward.add_argument("--target", required=True)
    forward.add_argument("--target-port", type=int)
    forward.add_argument("--target-port-end", type=int)
    forward.add_argument("--table", default="tollgate_ingress")

    apply = commands.add_parser("forward-apply", help="validate/apply a lease forward")
    apply.add_argument("--lease", required=True)
    apply.add_argument("--target", required=True)
    apply.add_argument("--target-port", type=int)
    apply.add_argument("--target-port-end", type=int)
    apply.add_argument("--path", default="/etc/nftables.d/tollgate-ingress.nft")
    apply.add_argument("--apply", action="store_true",
                       help="run nft -f after validation")

    counters = commands.add_parser("counter-sync", help="read nft counters into the meter")
    counters.add_argument("--table", default="tollgate_ingress")
    counters.add_argument("--file")
    counters.add_argument("--record", action="store_true",
                          help="write the counters into the meter")

    wg = commands.add_parser("wireguard-peer-render", help="render a WireGuard peer")
    wg.add_argument("--lease", required=True)
    wg.add_argument("--target", required=True)
    wg.add_argument("--public-key", required=True)
    wg.add_argument("--endpoint", default="")
    wg.add_argument("--keepalive", type=int, default=0)

    wga = commands.add_parser("wireguard-peer-apply", help="apply/remove a WireGuard peer")
    wga.add_argument("--lease", required=True)
    wga.add_argument("--target", required=True)
    wga.add_argument("--public-key", required=True)
    wga.add_argument("--interface", default="wg0")
    wga.add_argument("--endpoint", default="")
    wga.add_argument("--keepalive", type=int, default=0)
    wga.add_argument("--remove", action="store_true")
    wga.add_argument("--apply", action="store_true",
                     help="run wg set; default is a dry run")

    fips_route = commands.add_parser("fips-route-apply", help="apply/remove a FIPS host route")
    fips_route.add_argument("--target", required=True)
    fips_route.add_argument("--interface", default="fips0")
    fips_route.add_argument("--metric", type=int)
    fips_route.add_argument("--remove", action="store_true")
    fips_route.add_argument("--apply", action="store_true",
                            help="run ip -6 route; default is a dry run")

    fips = commands.add_parser("fips-forward-render", help="render a FIPS IPv6 forward")
    fips.add_argument("--lease", required=True)
    fips.add_argument("--target", required=True)
    fips.add_argument("--target-port", type=int)
    fips.add_argument("--table", default="tollgate_ingress")

    meter = commands.add_parser("meter-record", help="record directional usage")
    meter.add_argument("--lease", required=True)
    meter.add_argument("--direction", choices=[x.value for x in MeterDirection], required=True)
    meter.add_argument("--bytes", type=int, required=True)
    meter.add_argument("--connections", type=int, default=0)

    meters = commands.add_parser("meter-list", help="list meters")
    meters.add_argument("--lease")

    receipt = commands.add_parser("receipt-create", help="snapshot usage and price")
    receipt.add_argument("--commit", required=True)
    receipt.add_argument("--lease", required=True)

    receipts = commands.add_parser("receipt-list", help="list receipts")
    receipts.add_argument("--commit")

    settle = commands.add_parser("settle-receipt", help="redeem a token for a receipt")
    settle.add_argument("--receipt", required=True)
    settle.add_argument("--token-file", required=True)
    settle.add_argument("--command", required=True,
                        help="wallet command; token/amount arrive via env")

    dns = commands.add_parser("dns-reconcile", help="sync leases to DNS")
    dns.add_argument("--zone", required=True)
    dns.add_argument("--dns-file", default="tollgate-ingress-dns.json")
    dns.add_argument("--ttl", type=int, default=60)
    dns.add_argument("--grace", type=int, default=300)

    site_validate = commands.add_parser(
        "site-validate", help="validate a site document"
    )
    site_validate.add_argument("--site", required=True)

    site_render = commands.add_parser(
        "site-render", help="render a site document to deployable files"
    )
    site_render.add_argument("--site", required=True)
    site_render.add_argument("--out", required=True)

    site_dns = commands.add_parser(
        "site-dns", help="upsert the public dashboard A record in Cloudflare"
    )
    site_dns.add_argument("--site", required=True)
    site_dns.add_argument("--target", default="")
    site_dns.add_argument("--dry-run", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    # The site commands are pure file operations; they must not create a DB.
    if args.command in {"site-validate", "site-render", "site-dns"}:
        from .site import SiteError, load_site, render_site

        try:
            site = load_site(args.site)
            if args.command == "site-validate":
                _json(
                    {
                        "site": args.site,
                        "name": site["metadata"]["name"],
                        "valid": True,
                    }
                )
                return 0
            if args.command == "site-dns":
                return _site_dns(site, args)
            files = render_site(site, args.out)
        except SiteError as exc:
            print(f"site error: {exc}", file=sys.stderr)
            return 2
        _json(
            {
                "site": args.site,
                "out": args.out,
                "files": {name: str(path) for name, path in sorted(files.items())},
            }
        )
        return 0

    store = Store(args.db)
    try:
        store.initialize()

        if args.command == "init":
            _json({"db": args.db, "initialized": True})
            return 0

        if args.command == "status":
            _json({"db": args.db, **store.counts()})
            return 0

        if args.command == "provider-add":
            store.add_provider(
                Provider(
                    id=args.id,
                    name=args.name,
                    jurisdiction=args.jurisdiction,
                    payment_methods=args.payment,
                )
            )
            _json({"provider": args.id})
            return 0

        if args.command == "service-add":
            store.add_service(
                Service(
                    id=args.id,
                    provider_id=args.provider,
                    type=ServiceType(args.type),
                    protocol=Protocol(args.protocol),
                    public_ip=args.public_ip,
                    port_start=args.port_start,
                    port_end=args.port_end,
                    target=args.target,
                    dns_name=args.dns_name,
                    tls_mode=args.tls_mode,
                )
            )
            _json({"service": args.id})
            return 0

        if args.command == "lease-allocate":
            lease = LeaseAllocator(store).allocate(
                service_id=args.service,
                payer_id=args.payer,
                public_ip=args.public_ip,
                protocol=args.protocol,
                port=args.port,
                port_start=args.port_start,
                port_end=args.port_end,
                target=args.target,
                ttl_seconds=args.ttl,
                quota_bytes=args.quota_bytes,
                dns_name=args.dns_name,
                dedicated_ip=args.dedicated_ip,
                ptr_name=args.ptr_name,
            )
            _json({"lease": asdict(lease)})
            return 0

        if args.command == "lease-list":
            leases = store.list_leases(state=args.state, service_id=args.service)
            _json({"leases": [asdict(lease) for lease in leases]})
            return 0

        if args.command == "lease-release":
            lease = LeaseAllocator(store).release(args.id)
            _json({"lease": asdict(lease)})
            return 0

        if args.command == "lease-renew":
            lease = LeaseAllocator(store).renew(args.id, ttl_seconds=args.ttl)
            _json({"lease": asdict(lease)})
            return 0

        if args.command == "quote-create":
            quote = QuoteManager(store).create(
                service_id=args.service,
                price_msat=args.price_msat,
                rate_msat_per_byte=args.rate_msat_per_byte,
                unit=args.unit,
                amount=args.amount,
                package=args.package,
                ttl_seconds=args.ttl,
            )
            _json({"quote": asdict(quote)})
            return 0

        if args.command == "quote-list":
            quotes = QuoteManager(store).list(args.state)
            _json({"quotes": [asdict(quote) for quote in quotes]})
            return 0

        if args.command == "commit-create":
            commit, leases = CommitManager(store).commit(
                quote_id=args.quote,
                payer_id=args.payer,
                idempotency_key=args.idempotency_key,
                public_ip=args.public_ip,
                protocol=args.protocol,
                port=args.port,
                port_start=args.port_start,
                port_end=args.port_end,
                target=args.target,
                ttl_seconds=args.ttl,
                quota_bytes=args.quota_bytes,
                dns_name=args.dns_name,
                dedicated_ip=args.dedicated_ip,
                ptr_name=args.ptr_name,
            )
            _json(
                {
                    "commit": asdict(commit),
                    "leases": [asdict(lease) for lease in leases],
                }
            )
            return 0

        if args.command == "commit-list":
            commits = store.list_commits()
            _json({"commits": [asdict(commit) for commit in commits]})
            return 0

        if args.command == "endpoint-add":
            endpoint = store.add_endpoint(
                Endpoint(
                    id=args.id,
                    service_id=args.service,
                    public_ip=args.public_ip,
                    path=args.path,
                    priority=args.priority,
                    health=args.health,
                )
            )
            _json({"endpoint": asdict(endpoint)})
            return 0

        if args.command == "endpoint-list":
            endpoints = store.list_endpoints(args.service)
            _json({"endpoints": [asdict(endpoint) for endpoint in endpoints]})
            return 0

        if args.command == "endpoint-select":
            selected = EndpointSelector(store).select(
                args.service, allow_unknown=args.allow_unknown
            )
            _json({"endpoint": asdict(selected) if selected else None})
            return 0

        if args.command == "endpoint-mark":
            endpoint = EndpointSelector(store).mark(args.id, args.health)
            _json({"endpoint": asdict(endpoint)})
            return 0

        if args.command == "endpoint-probe":
            results = EndpointSelector(store).probe_all(
                args.service,
                HttpProbe(args.url_template, timeout=args.timeout),
            )
            _json({"results": results})
            return 0

        if args.command == "group-add":
            group = store.add_provider_group(
                ProviderGroup(
                    id=args.id,
                    name=args.name,
                    providers=args.provider or [],
                    dns_name=args.dns_name,
                    tier=args.tier,
                )
            )
            _json({"group": asdict(group)})
            return 0

        if args.command == "group-list":
            if args.id:
                group = store.get_provider_group(args.id)
                _json({"group": asdict(group) if group else None})
            else:
                _json(
                    {
                        "groups": [
                            asdict(group)
                            for group in store.list_provider_groups()
                        ]
                    }
                )
            return 0

        if args.command == "vip-add":
            vip = store.add_vip(
                Vip(
                    id=args.id,
                    group_id=args.group,
                    address=args.address,
                    kind=args.kind,
                    health=args.health,
                    priority=args.priority,
                )
            )
            _json({"vip": asdict(vip)})
            return 0

        if args.command == "vip-list":
            vips = store.list_vips(args.group)
            _json({"vips": [asdict(vip) for vip in vips]})
            return 0

        if args.command == "group-select":
            vip = GroupSelector(store).select(
                args.group, allow_unknown=args.allow_unknown
            )
            _json({"vip": asdict(vip) if vip else None})
            return 0

        if args.command == "vip-mark":
            vip = GroupSelector(store).mark(args.id, args.health)
            _json({"vip": asdict(vip)})
            return 0

        if args.command == "group-settlement":
            split = GroupSelector(store).settlement(
                args.group, store.list_receipts()
            )
            _json({"split": split})
            return 0

        if args.command == "tunnel-add":
            tunnel = store.add_tunnel(
                Tunnel(
                    id=args.id,
                    service_id=args.service,
                    ingress_id=args.ingress,
                    kind=args.kind,
                    endpoint=args.endpoint,
                    priority=args.priority,
                    health=args.health,
                    desired=args.desired,
                    start_command=args.start_command,
                    stop_command=args.stop_command,
                )
            )
            _json({"tunnel": asdict(tunnel)})
            return 0

        if args.command == "tunnel-list":
            tunnels = store.list_tunnels(args.service)
            _json({"tunnels": [asdict(tunnel) for tunnel in tunnels]})
            return 0

        if args.command == "tunnel-reconcile":
            driver = (
                CommandTunnelDriver()
                if args.apply
                else MemoryTunnelDriver()
            )
            report = IngressAgent(store).reconcile(
                args.service, driver, dry_run=not args.apply
            )
            _json({"report": asdict(report)})
            return 0 if not report.errors else 1

        if args.command == "synthetic-probe":
            healthy = SyntheticProbe(store).probe_service(
                args.service,
                args.url_template,
                timeout=args.timeout,
            )
            _json({"healthy": healthy})
            return 0 if healthy else 1

        if args.command == "mcp-serve":
            mcp_serve(store)
            return 0

        if args.command == "forward-render":
            lease = store.get_lease(args.lease)
            if lease is None:
                raise NotFound(f"lease not found: {args.lease}")
            print(
                render_forward(
                    lease,
                    args.target,
                    target_port=args.target_port,
                    target_port_end=args.target_port_end,
                    table=args.table,
                ),
                end="",
            )
            return 0

        if args.command == "forward-apply":
            lease = store.get_lease(args.lease)
            if lease is None:
                raise NotFound(f"lease not found: {args.lease}")
            plan = make_forward_plan(
                lease,
                args.target,
                target_port=args.target_port,
                target_port_end=args.target_port_end,
            )
            applier = NftablesApplier(path=args.path)
            result = (
                applier.apply([plan])
                if args.apply
                else applier.prepare([plan])
            )
            _json({"result": result.as_dict()})
            return 0

        if args.command == "counter-sync":
            reader = CounterReader()
            counters = (
                reader.read_file(args.file)
                if args.file
                else reader.read_command(args.table)
            )
            result = {
                "counters": [asdict(counter) for counter in counters],
                "recorded": 0,
                "errors": [],
            }
            if args.record:
                result.update(reader.record(store, counters))
            _json(result)
            return 0

        if args.command == "wireguard-peer-render":
            lease = store.get_lease(args.lease)
            if lease is None:
                raise NotFound(f"lease not found: {args.lease}")
            print(
                render_wireguard_peer(
                    lease,
                    WireGuardPeer(
                        public_key=args.public_key,
                        target_ip=args.target,
                        endpoint=args.endpoint,
                        persistent_keepalive=args.keepalive,
                    ),
                ),
                end="",
            )
            return 0

        if args.command == "wireguard-peer-apply":
            lease = store.get_lease(args.lease)
            if lease is None:
                raise NotFound(f"lease not found: {args.lease}")
            applier = WireGuardApplier()
            if args.remove:
                result = applier.remove(
                    args.public_key,
                    args.interface,
                    dry_run=not args.apply,
                )
            else:
                result = applier.apply(
                    WireGuardPeer(
                        public_key=args.public_key,
                        target_ip=args.target,
                        endpoint=args.endpoint,
                        persistent_keepalive=args.keepalive,
                    ),
                    args.interface,
                    dry_run=not args.apply,
                )
            _json({"result": result.as_dict()})
            return 0

        if args.command == "fips-route-apply":
            applier = FipsRouteApplier()
            if args.remove:
                result = applier.remove(
                    args.target,
                    args.interface,
                    dry_run=not args.apply,
                )
            else:
                result = applier.apply(
                    args.target,
                    args.interface,
                    metric=args.metric,
                    dry_run=not args.apply,
                )
            _json({"result": result.as_dict()})
            return 0

        if args.command == "fips-forward-render":
            lease = store.get_lease(args.lease)
            if lease is None:
                raise NotFound(f"lease not found: {args.lease}")
            print(
                render_fips_forward(
                    lease,
                    args.target,
                    target_port=args.target_port,
                    table=args.table,
                ),
                end="",
            )
            return 0

        if args.command == "meter-record":
            meter = MeterStore(store).record(
                args.lease,
                args.direction,
                args.bytes,
                connections=args.connections,
            )
            _json({"meter": asdict(meter)})
            return 0

        if args.command == "meter-list":
            meters = MeterStore(store).list(args.lease)
            _json({"meters": [asdict(meter) for meter in meters]})
            return 0

        if args.command == "receipt-create":
            receipt = ReceiptManager(store).create(args.commit, args.lease)
            _json({"receipt": asdict(receipt)})
            return 0

        if args.command == "receipt-list":
            receipts = ReceiptManager(store).list(args.commit)
            _json({"receipts": [asdict(receipt) for receipt in receipts]})
            return 0

        if args.command == "settle-receipt":
            token = Path(args.token_file).read_text().strip()
            payment = SettlementManager(
                store, CommandCashuGateway(args.command)
            ).settle_receipt(args.receipt, token)
            _json({"payment": asdict(payment)})
            return 0

        if args.command == "dns-reconcile":
            dns = JsonFileDns(args.dns_file)
            result = DnsReconciler(
                store, dns, zone=args.zone, ttl=args.ttl
            ).reconcile(grace_seconds=args.grace)
            _json({"reconcile": asdict(result)})
            return 0

        raise SystemExit(f"unknown command: {args.command}")
    except (
        CommerceError,
        Conflict,
        DataPlaneError,
        NotFound,
        OSError,
        ValueError,
        sqlite3.IntegrityError,
    ) as exc:
        _json({"error": str(exc)})
        return 2
    finally:
        store.close()




def _site_dns(site: dict, args) -> int:
    """Upsert the public dashboard A record.  Fails closed without a token."""

    obs = site["spec"].get("observability", {})
    hostname = obs.get("public_hostname", "")
    if not hostname:
        print("site error: observability.public_hostname is required", file=sys.stderr)
        return 2
    target = args.target or obs.get("dns_target", "")
    if not target:
        for node in site["spec"]["nodes"]:
            if "observability" in node.get("roles", []):
                target = node.get("addresses", {}).get("public", "")
                break
    if not target:
        print("site error: no dns_target and no observability public address", file=sys.stderr)
        return 2

    zone = site["spec"].get("domain") or hostname.split(".", 1)[1]
    proxied = bool(obs.get("dns_proxied", False))
    record = DnsRecord(
        zone=zone,
        name=hostname,
        type=DnsRecordType.A,
        value=target,
        ttl=int(obs.get("dns_ttl", 60)),
    )
    result = {
        "hostname": hostname,
        "type": "A",
        "value": target,
        "ttl": record.ttl,
        "proxied": proxied,
        "zone": zone,
    }
    if args.dry_run:
        _json({**result, "dry_run": True})
        return 0

    token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    zone_id = os.environ.get("CLOUDFLARE_ZONE_ID", "")
    if not token:
        print(
            "site error: CLOUDFLARE_API_TOKEN is not set; export the token used "
            "by tollgate-infrastructure-kit and retry",
            file=sys.stderr,
        )
        return 2
    try:
        CloudflareDns(token, zone, zone_id=zone_id or None).ensure_record(
            record, proxied=proxied
        )
    except Exception as exc:  # noqa: BLE001 - surface the provider error
        print(f"site error: Cloudflare upsert failed: {exc}", file=sys.stderr)
        return 2
    _json({**result, "applied": True})
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
