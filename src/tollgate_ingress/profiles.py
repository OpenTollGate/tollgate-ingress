"""Ingress profile renderers: WireGuard peers and FIPS targets.

These are the pieces that make a lease usable by a data plane:

- a WireGuard `[Peer]` stanza with a host route to the target;
- an nftables DNAT rule to a FIPS IPv6 target.

They do not create the WireGuard server, the FIPS route, or the FIPS core. They
only render the configuration an operator applies.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass

from .dataplane import render_forward
from .models import Lease

_WG_KEY_RE = re.compile(r"^[A-Za-z0-9+/]{43}=$")
_FIPS_NET = ipaddress.ip_network("fd00::/8")


def validate_wireguard_key(key: str) -> None:
    if not key or not _WG_KEY_RE.fullmatch(key):
        raise ValueError("public_key must be a base64 WireGuard key")


@dataclass
class WireGuardPeer:
    public_key: str
    target_ip: str
    endpoint: str = ""
    persistent_keepalive: int = 0

    def validate(self) -> None:
        validate_wireguard_key(self.public_key)
        address = ipaddress.ip_address(self.target_ip)
        if self.persistent_keepalive < 0 or self.persistent_keepalive > 65535:
            raise ValueError("persistent_keepalive must be 0..65535")
        if self.endpoint:
            host, sep, port = self.endpoint.rpartition(":")
            if not sep or not host or not port.isdigit():
                raise ValueError("endpoint must be host:port")
            if not 1 <= int(port) <= 65535:
                raise ValueError("endpoint port must be 1..65535")
        # Keep the type check close to the renderer so IPv4/IPv6 both work.
        if address.version not in (4, 6):
            raise ValueError("target_ip must be IPv4 or IPv6")


def render_wireguard_peer(lease: Lease, peer: WireGuardPeer) -> str:
    peer.validate()
    address = ipaddress.ip_address(peer.target_ip)
    prefix = "/32" if address.version == 4 else "/128"
    lines = [
        f"# lease {lease.id} public {lease.public_ip} "
        f"{lease.protocol.value}/{lease.port_start}-{lease.port_end}",
        "[Peer]",
        f"PublicKey = {peer.public_key}",
        f"AllowedIPs = {peer.target_ip}{prefix}",
    ]
    if peer.endpoint:
        lines.append(f"Endpoint = {peer.endpoint}")
    if peer.persistent_keepalive:
        lines.append(f"PersistentKeepalive = {peer.persistent_keepalive}")
    return "\n".join(lines) + "\n"


def validate_fips_target(target_ip: str) -> ipaddress.IPv6Address:
    try:
        address = ipaddress.ip_address(target_ip)
    except ValueError as exc:
        raise ValueError(f"FIPS target must be an IPv6 address: {target_ip}") from exc
    if address.version != 6 or address not in _FIPS_NET:
        raise ValueError(f"FIPS target must be in fd00::/8: {target_ip}")
    return address


def render_fips_forward(
    lease: Lease,
    target_ip: str,
    *,
    target_port: int | None = None,
    table: str = "tollgate_ingress",
) -> str:
    validate_fips_target(target_ip)
    return render_forward(
        lease,
        target_ip,
        target_port=target_port,
        table=table,
    )
