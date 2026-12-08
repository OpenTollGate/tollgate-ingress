from __future__ import annotations

import shutil
import subprocess

import pytest

from tollgate_ingress import (
    ForwardPlan,
    Lease,
    LeaseAllocator,
    LeaseState,
    Protocol,
    Provider,
    Service,
    ServiceType,
    Store,
    render_forward,
    render_nftables,
)
from tollgate_ingress.cli import main


def make_lease(protocol=Protocol.TCP, start=10000, end=10000):
    return Lease(
        id="lease-abc",
        service_id="s1",
        payer_id="payer",
        public_ip="203.0.113.10",
        protocol=protocol,
        port_start=start,
        port_end=end,
        target="fd00::1:8080",
        state=LeaseState.ACTIVE,
        expires_at=None,
    )


def test_single_port_rule() -> None:
    script = render_forward(make_lease(), "10.0.0.2", target_port=8080)
    assert "table inet tollgate_ingress {" in script
    assert "ip daddr 203.0.113.10 tcp dport 10000" in script
    assert "ct mark set 0x" in script
    assert "dnat to 10.0.0.2:8080 comment \"lease lease-abc\"" in script
    assert "chain postrouting {" in script
    assert "ct mark 0x" in script
    assert "lease lease-abc egress" in script


def test_ipv6_fips_rule() -> None:
    lease = make_lease()
    lease.public_ip = "2001:db8::10"
    script = render_forward(lease, "fd00::1", target_port=8080)
    assert "ip6 daddr 2001:db8::10 tcp dport 10000" in script
    assert "ct mark set 0x" in script
    assert "dnat to [fd00::1]:8080" in script
    assert "lease lease-abc egress" in script


def test_range_and_any_protocol() -> None:
    lease = make_lease(Protocol.ANY, 10000, 10005)
    script = render_forward(lease, "10.0.0.2", target_port=8080)
    assert "tcp dport 10000-10005" in script
    assert "udp dport 10000-10005" in script
    assert "dnat to 10.0.0.2:8080-8085" in script


def test_invalid_plans() -> None:
    base = dict(
        public_ip="203.0.113.10",
        protocol="tcp",
        port_start=10000,
        port_end=10000,
        target_ip="10.0.0.2",
        target_port=8080,
        target_port_end=8080,
    )
    with pytest.raises(ValueError):
        render_nftables(
            ForwardPlan(
                **{
                    **base,
                    "public_ip": "2001:db8::10",
                    "target_ip": "10.0.0.2",
                }
            )
        )
    with pytest.raises(ValueError):
        render_nftables(ForwardPlan(**{**base, "target_ip": "host.example"}))
    with pytest.raises(ValueError):
        render_nftables(ForwardPlan(**{**base, "port_start": 0}))
    with pytest.raises(ValueError):
        render_nftables(ForwardPlan(**{**base, "protocol": "sctp"}))
    with pytest.raises(ValueError):
        render_nftables(ForwardPlan(**{**base, "table": "bad table"}))
    with pytest.raises(ValueError):
        render_nftables(
            ForwardPlan(**{**base, "port_end": 10005, "target_port_end": 8081})
        )
    with pytest.raises(ValueError):
        render_nftables(ForwardPlan(**{**base, "mark": 0}))


def test_nft_syntax(tmp_path) -> None:
    if not shutil.which("nft"):
        pytest.skip("nft not installed")
    path = tmp_path / "forward.nft"

    def check(script: str) -> None:
        path.write_text(script)
        result = subprocess.run(
            ["nft", "-c", "-f", str(path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 and (
            "Operation not permitted" in result.stderr
            or "cache initialization failed" in result.stderr
        ):
            pytest.skip("nft syntax check needs privileges")
        assert result.returncode == 0, result.stderr

    check(
        render_forward(
            make_lease(Protocol.ANY, 10000, 10005),
            "10.0.0.2",
            target_port=8080,
        )
    )
    ipv6 = make_lease(Protocol.ANY, 10000, 10005)
    ipv6.public_ip = "2001:db8::10"
    check(render_forward(ipv6, "fd00::1", target_port=8080))


def test_cli_forward_render(tmp_path, capsys) -> None:
    db_path = tmp_path / "forward.db"
    store = Store(db_path)
    store.initialize()
    store.add_provider(Provider(id="p1", name="Test"))
    store.add_service(
        Service(
            id="s1",
            provider_id="p1",
            type=ServiceType.INGRESS,
            protocol=Protocol.TCP,
            public_ip="203.0.113.10",
            port_start=10000,
            port_end=10000,
            target="fd00::1:8080",
        )
    )
    lease = LeaseAllocator(store).allocate("s1", "payer")
    store.close()

    assert (
        main(
            [
                "--db",
                str(db_path),
                "forward-render",
                "--lease",
                lease.id,
                "--target",
                "10.0.0.2",
                "--target-port",
                "8080",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "dnat to 10.0.0.2:8080" in out
