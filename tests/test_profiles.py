from __future__ import annotations

import pytest

from tollgate_ingress import (
    Lease,
    LeaseState,
    Protocol,
    WireGuardPeer,
    render_fips_forward,
    render_wireguard_peer,
    validate_fips_target,
)

KEY = "A" * 43 + "="


def make_lease():
    return Lease(
        id="lease-abc",
        service_id="s1",
        payer_id="payer",
        public_ip="203.0.113.10",
        protocol=Protocol.TCP,
        port_start=10000,
        port_end=10000,
        target="fd00::1:8080",
        state=LeaseState.ACTIVE,
        expires_at=None,
    )


def test_wireguard_peer_ipv4() -> None:
    stanza = render_wireguard_peer(
        make_lease(),
        WireGuardPeer(
            public_key=KEY,
            target_ip="10.0.0.2",
            endpoint="vpn.example:51820",
            persistent_keepalive=25,
        ),
    )
    assert "[Peer]" in stanza
    assert f"PublicKey = {KEY}" in stanza
    assert "AllowedIPs = 10.0.0.2/32" in stanza
    assert "Endpoint = vpn.example:51820" in stanza
    assert "PersistentKeepalive = 25" in stanza


def test_wireguard_peer_ipv6() -> None:
    stanza = render_wireguard_peer(
        make_lease(),
        WireGuardPeer(public_key=KEY, target_ip="fd00::2"),
    )
    assert "AllowedIPs = fd00::2/128" in stanza


def test_wireguard_peer_validation() -> None:
    with pytest.raises(ValueError):
        render_wireguard_peer(
            make_lease(), WireGuardPeer(public_key="bad", target_ip="10.0.0.2")
        )
    with pytest.raises(ValueError):
        render_wireguard_peer(
            make_lease(),
            WireGuardPeer(
                public_key=KEY, target_ip="10.0.0.2", endpoint="missing-port"
            ),
        )
    with pytest.raises(ValueError):
        render_wireguard_peer(
            make_lease(),
            WireGuardPeer(
                public_key=KEY, target_ip="10.0.0.2", persistent_keepalive=70000
            ),
        )


def test_fips_forward_and_validation() -> None:
    lease = make_lease()
    lease.public_ip = "2001:db8::10"
    script = render_fips_forward(lease, "fd00::1", target_port=8080)
    assert "ip6 daddr 2001:db8::10" in script
    assert "dnat to [fd00::1]:8080" in script
    assert validate_fips_target("fd00::1").version == 6

    with pytest.raises(ValueError):
        validate_fips_target("2001:db8::1")
    with pytest.raises(ValueError):
        validate_fips_target("10.0.0.2")
