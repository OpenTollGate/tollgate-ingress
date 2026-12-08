"""Render a lease into an nftables DNAT rule.

The control plane owns the lease; this module produces the forwarding rule that
a public ingress host applies. It is intentionally only a renderer: applying
rules is an explicit operator action (`nft -f`), not something the API does.

IPv4 and IPv6 are supported. The public and target addresses must be the same
family; a FIPS target is an IPv6 address.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
from dataclasses import dataclass

from .models import Lease

_TABLE_RE = re.compile(r"^[A-Za-z0-9_]+$")
_COMMENT_RE = re.compile(r"[^A-Za-z0-9_.:-]+")


@dataclass
class ForwardPlan:
    public_ip: str
    protocol: str
    port_start: int
    port_end: int
    target_ip: str
    target_port: int
    target_port_end: int
    lease_id: str = ""
    table: str = "tollgate_ingress"
    count_egress: bool = True
    mark: int | None = None

    def validate(self) -> None:
        if self.protocol not in ("tcp", "udp", "any"):
            raise ValueError("protocol must be tcp, udp or any")
        addresses = {}
        for label, value in (
            ("public_ip", self.public_ip),
            ("target_ip", self.target_ip),
        ):
            try:
                addresses[label] = ipaddress.ip_address(value)
            except ValueError as exc:
                raise ValueError(f"{label} must be an IP address: {value}") from exc
        if addresses["public_ip"].version != addresses["target_ip"].version:
            raise ValueError(
                "public_ip and target_ip must be the same address family"
            )
        for label, value in (
            ("port_start", self.port_start),
            ("port_end", self.port_end),
            ("target_port", self.target_port),
            ("target_port_end", self.target_port_end),
        ):
            if not 1 <= value <= 65535:
                raise ValueError(f"{label} must be between 1 and 65535")
        if self.port_end < self.port_start:
            raise ValueError("port_end must be >= port_start")
        if self.target_port_end < self.target_port:
            raise ValueError("target_port_end must be >= target_port")
        source_span = self.port_end - self.port_start
        target_span = self.target_port_end - self.target_port
        if source_span != target_span:
            raise ValueError(
                "target port range must have the same length as the public range"
            )
        if not _TABLE_RE.fullmatch(self.table):
            raise ValueError("table must be alphanumeric/underscore")
        if self.mark is not None and not 1 <= int(self.mark) <= 0xFFFFFFFF:
            raise ValueError("mark must be between 1 and 0xffffffff")

    def effective_mark(self) -> int:
        if self.mark is not None:
            return int(self.mark) & 0xFFFFFFFF
        seed = self.lease_id or f"{self.public_ip}:{self.port_start}"
        mark = int.from_bytes(
            hashlib.sha256(seed.encode()).digest()[:4], "big"
        )
        return mark or 1

    def comment(self, suffix: str = "") -> str:
        if not self.lease_id:
            return ""
        safe = _COMMENT_RE.sub("_", self.lease_id)
        return f' comment "lease {safe}{suffix}"'


def _rule_lines(plan: ForwardPlan) -> list[str]:
    protocols = ("tcp", "udp") if plan.protocol == "any" else (plan.protocol,)
    source_ports = (
        str(plan.port_start)
        if plan.port_start == plan.port_end
        else f"{plan.port_start}-{plan.port_end}"
    )
    target_ports = (
        str(plan.target_port)
        if plan.target_port == plan.target_port_end
        else f"{plan.target_port}-{plan.target_port_end}"
    )
    family = "ip" if ipaddress.ip_address(plan.public_ip).version == 4 else "ip6"
    target = plan.target_ip if family == "ip" else f"[{plan.target_ip}]"
    mark = (
        f" ct mark set 0x{plan.effective_mark():08x}"
        if plan.count_egress
        else ""
    )
    return [
        f"\t\t{family} daddr {plan.public_ip} {protocol} dport {source_ports} "
        f"counter{mark} dnat to {target}:{target_ports}"
        f"{plan.comment()}"
        for protocol in protocols
    ]


def _egress_lines(plan: ForwardPlan) -> list[str]:
    return [
        f"\t\tct direction reply ct mark 0x{plan.effective_mark():08x} "
        f"counter{plan.comment(' egress')}"
    ]


def _chain_lines(plan: ForwardPlan) -> list[str]:
    lines = [
        "\tchain prerouting {",
        "\t\ttype nat hook prerouting priority dstnat; policy accept;",
        *_rule_lines(plan),
        "\t}",
    ]
    if plan.count_egress:
        lines.extend(
            [
                "\tchain postrouting {",
                "\t\ttype filter hook postrouting priority srcnat; policy accept;",
                *_egress_lines(plan),
                "\t}",
            ]
        )
    return lines


def render_nftables(plan: ForwardPlan) -> str:
    plan.validate()
    lines = [
        f"table inet {plan.table} {{",
        *_chain_lines(plan),
        "}",
    ]
    return "\n".join(lines) + "\n"


def render_table(
    plans: list[ForwardPlan],
    *,
    table: str | None = None,
) -> str:
    if not plans:
        raise ValueError("at least one forward plan is required")
    table_name = table or plans[0].table
    if not _TABLE_RE.fullmatch(table_name):
        raise ValueError("table must be alphanumeric/underscore")
    seen_marks: dict[int, str] = {}
    for plan in plans:
        plan.validate()
        mark = plan.effective_mark()
        owner = plan.lease_id or f"{plan.public_ip}:{plan.port_start}"
        if mark in seen_marks and seen_marks[mark] != owner:
            raise ValueError(
                f"conntrack mark collision: {owner} and {seen_marks[mark]}"
            )
        seen_marks[mark] = owner
    lines = [f"table inet {table_name} {{"]
    lines.append("\tchain prerouting {")
    lines.append("\t\ttype nat hook prerouting priority dstnat; policy accept;")
    for plan in plans:
        lines.extend(_rule_lines(plan))
    lines.append("\t}")
    if any(plan.count_egress for plan in plans):
        lines.append("\tchain postrouting {")
        lines.append(
            "\t\ttype filter hook postrouting priority srcnat; policy accept;"
        )
        for plan in plans:
            if plan.count_egress:
                lines.extend(_egress_lines(plan))
        lines.append("\t}")
    lines.append("}")
    return "\n".join(lines) + "\n"


def make_forward_plan(
    lease: Lease,
    target_ip: str,
    *,
    target_port: int | None = None,
    target_port_end: int | None = None,
    table: str = "tollgate_ingress",
) -> ForwardPlan:
    start = target_port if target_port is not None else lease.port_start
    span = lease.port_end - lease.port_start
    end = (
        target_port_end
        if target_port_end is not None
        else int(start) + span
    )
    plan = ForwardPlan(
        public_ip=lease.public_ip,
        protocol=lease.protocol.value,
        port_start=lease.port_start,
        port_end=lease.port_end,
        target_ip=target_ip,
        target_port=int(start),
        target_port_end=int(end),
        lease_id=lease.id,
        table=table,
    )
    plan.validate()
    return plan


def render_forward(
    lease: Lease,
    target_ip: str,
    *,
    target_port: int | None = None,
    target_port_end: int | None = None,
    table: str = "tollgate_ingress",
) -> str:
    return render_nftables(
        make_forward_plan(
            lease,
            target_ip,
            target_port=target_port,
            target_port_end=target_port_end,
            table=table,
        )
    )
