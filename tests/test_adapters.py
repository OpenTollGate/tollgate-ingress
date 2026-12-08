from __future__ import annotations

import pytest

from tollgate_ingress import (
    MicroVpnAllocation,
    ShcAllocation,
    ShcForward,
)


def test_microvpn_single_port_and_block() -> None:
    one = MicroVpnAllocation(
        client_index=1,
        internal_port=1000,
        target_ip="10.254.1.1",
        public_ip="203.0.113.10",
    )
    plan = one.to_plan()
    assert (plan.port_start, plan.port_end) == (1000, 1000)
    assert (plan.target_port, plan.target_port_end) == (1000, 1000)

    block = one.to_block_plan()
    assert (block.port_start, block.port_end) == (1000, 1999)
    assert (block.target_port, block.target_port_end) == (1000, 1999)

    two = MicroVpnAllocation(
        client_index=2,
        internal_port=2000,
        target_ip="10.254.2.1",
        public_ip="203.0.113.10",
    )
    assert two.to_plan().port_start == 2000


def test_microvpn_limits() -> None:
    with pytest.raises(ValueError):
        MicroVpnAllocation(
            client_index=65,
            internal_port=65000,
            target_ip="10.254.65.1",
            public_ip="203.0.113.10",
        ).to_plan()
    with pytest.raises(ValueError):
        MicroVpnAllocation(
            client_index=1,
            internal_port=2000,
            target_ip="10.254.1.1",
            public_ip="203.0.113.10",
        ).to_plan()
    with pytest.raises(ValueError):
        MicroVpnAllocation(
            client_index=1,
            internal_port=1000,
            target_ip="10.254.1.1",
            public_ip="203.0.113.10",
            protocol="sctp",
        ).to_plan()


def test_shc_forward_and_range() -> None:
    one = ShcForward(
        public_ip="203.0.113.10",
        public_port_start=443,
        public_port_end=443,
        target_ip="10.0.0.2",
        target_port=8443,
    )
    plan = one.to_plan()
    assert (plan.port_start, plan.port_end) == (443, 443)
    assert (plan.target_port, plan.target_port_end) == (8443, 8443)

    ranged = ShcForward(
        public_ip="203.0.113.10",
        public_port_start=8000,
        public_port_end=8002,
        target_ip="10.0.0.2",
        target_port=9000,
    ).to_plan()
    assert (ranged.port_start, ranged.port_end) == (8000, 8002)
    assert (ranged.target_port, ranged.target_port_end) == (9000, 9002)


def test_shc_allocation_limits_and_overlap() -> None:
    forwards = [
        ShcForward(
            public_ip="203.0.113.10",
            public_port_start=10000 + i,
            public_port_end=10000 + i,
            target_ip="10.0.0.2",
            target_port=8000 + i,
        )
        for i in range(64)
    ]
    allocation = ShcAllocation(public_ip="203.0.113.10", forwards=forwards)
    assert len(allocation.to_plans()) == 64

    with pytest.raises(ValueError):
        ShcAllocation(
            public_ip="203.0.113.10",
            forwards=forwards
            + [
                ShcForward(
                    public_ip="203.0.113.10",
                    public_port_start=10100,
                    public_port_end=10100,
                    target_ip="10.0.0.2",
                    target_port=8100,
                )
            ],
        ).validate()

    with pytest.raises(ValueError):
        ShcAllocation(
            public_ip="203.0.113.10",
            forwards=[
                forwards[0],
                ShcForward(
                    public_ip="203.0.113.10",
                    public_port_start=10000,
                    public_port_end=10000,
                    target_ip="10.0.0.2",
                    target_port=9000,
                ),
            ],
        ).validate()
