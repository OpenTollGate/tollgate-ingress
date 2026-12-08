"""Allocation adapters for micro-vpn-ansible and SHC VPN.

Both models produce `ForwardPlan`s; the control plane does not care which
provider allocated the port. The adapter documents the constraints:

- micro-vpn: one `/30` per client and a fixed 1000-port block per client.
  Because the public port is 16-bit, only 64 clients fit on one public IP with
  1000-port blocks. The upstream "253 clients" figure needs multiple IPs or
  smaller blocks.
- SHC: dedicated IP and per-forward allocation, up to 64 forwards per
  subscription.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .dataplane import ForwardPlan

MICROVPN_BASE_PORT = 1000
MICROVPN_BLOCK = 1000
MICROVPN_MAX_CLIENTS = (65535 - MICROVPN_BASE_PORT + 1) // MICROVPN_BLOCK


@dataclass
class MicroVpnAllocation:
    client_index: int
    internal_port: int
    target_ip: str
    public_ip: str
    protocol: str = "tcp"

    def _block(self) -> tuple[int, int]:
        if not 1 <= self.client_index <= MICROVPN_MAX_CLIENTS:
            raise ValueError(
                f"client_index must be 1..{MICROVPN_MAX_CLIENTS} for one public IP"
            )
        start = MICROVPN_BASE_PORT + (self.client_index - 1) * MICROVPN_BLOCK
        return start, start + MICROVPN_BLOCK - 1

    def validate(self) -> None:
        start, end = self._block()
        if not start <= self.internal_port <= end:
            raise ValueError(
                f"internal_port must be in the client block {start}-{end}"
            )
        if self.protocol not in ("tcp", "udp"):
            raise ValueError("protocol must be tcp or udp")
        if not self.public_ip or not self.target_ip:
            raise ValueError("public_ip and target_ip are required")

    def to_plan(self) -> ForwardPlan:
        self.validate()
        return ForwardPlan(
            public_ip=self.public_ip,
            protocol=self.protocol,
            port_start=self.internal_port,
            port_end=self.internal_port,
            target_ip=self.target_ip,
            target_port=self.internal_port,
            target_port_end=self.internal_port,
            lease_id=f"microvpn-{self.client_index}-{self.internal_port}",
        )

    def to_block_plan(self) -> ForwardPlan:
        self.validate()
        start, end = self._block()
        return ForwardPlan(
            public_ip=self.public_ip,
            protocol=self.protocol,
            port_start=start,
            port_end=end,
            target_ip=self.target_ip,
            target_port=start,
            target_port_end=end,
            lease_id=f"microvpn-{self.client_index}-block",
        )


@dataclass
class ShcForward:
    public_ip: str
    public_port_start: int
    public_port_end: int
    target_ip: str
    target_port: int
    protocol: str = "tcp"
    dedicated_ip: bool = True

    def validate(self) -> None:
        if self.protocol not in ("tcp", "udp"):
            raise ValueError("protocol must be tcp or udp")
        if not 1 <= self.public_port_start <= self.public_port_end <= 65535:
            raise ValueError("invalid public port range")
        if not 1 <= self.target_port <= 65535:
            raise ValueError("target_port must be 1..65535")
        if not self.public_ip or not self.target_ip:
            raise ValueError("public_ip and target_ip are required")

    def to_plan(self) -> ForwardPlan:
        self.validate()
        span = self.public_port_end - self.public_port_start
        return ForwardPlan(
            public_ip=self.public_ip,
            protocol=self.protocol,
            port_start=self.public_port_start,
            port_end=self.public_port_end,
            target_ip=self.target_ip,
            target_port=self.target_port,
            target_port_end=self.target_port + span,
            lease_id=(
                f"shc-{self.public_ip}-"
                f"{self.public_port_start}-{self.public_port_end}"
            ),
        )


@dataclass
class ShcAllocation:
    public_ip: str
    forwards: list[ShcForward] = field(default_factory=list)
    max_forwards: int = 64

    def validate(self) -> None:
        if len(self.forwards) > self.max_forwards:
            raise ValueError(
                f"SHC allows at most {self.max_forwards} forwards per subscription"
            )
        ranges: list[tuple[int, int]] = []
        for forward in self.forwards:
            forward.validate()
            if forward.public_ip != self.public_ip:
                raise ValueError("all forwards must use the subscription public IP")
            for start, end in ranges:
                if not (
                    forward.public_port_end < start
                    or forward.public_port_start > end
                ):
                    raise ValueError("overlapping public port ranges")
            ranges.append((forward.public_port_start, forward.public_port_end))

    def to_plans(self) -> list[ForwardPlan]:
        self.validate()
        return [forward.to_plan() for forward in self.forwards]
