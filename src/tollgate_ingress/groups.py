"""Provider groups and VIP selection.

A provider group is a set of providers sharing a service name or VIP. The
group selector picks the highest-priority healthy VIP; settlement splits the
receipts by the provider that served each one.
"""

from __future__ import annotations

from .allocator import NotFound
from .models import Receipt, Vip
from .store import Store

HEALTH_STATES = ("up", "down", "unknown")
GROUP_TIERS = ("floating-ip", "anycast", "dns")
VIP_KINDS = ("floating", "anycast", "dns")


class GroupSelector:
    def __init__(self, store: Store):
        self.store = store

    def select(
        self, group_id: str, *, allow_unknown: bool = False
    ) -> Vip | None:
        if self.store.get_provider_group(group_id) is None:
            raise NotFound(f"provider group not found: {group_id}")
        vips = self.store.list_vips(group_id)
        healthy = [vip for vip in vips if vip.health == "up"]
        if not healthy and allow_unknown:
            healthy = [
                vip for vip in vips if vip.health in ("up", "unknown")
            ]
        if not healthy:
            return None
        return max(healthy, key=lambda vip: (vip.priority, vip.id))

    def mark(self, vip_id: str, health: str) -> Vip:
        if health not in HEALTH_STATES:
            raise ValueError(f"health must be one of {HEALTH_STATES}")
        vip = self.store.set_vip_health(vip_id, health)
        if vip is None:
            raise NotFound(f"vip not found: {vip_id}")
        return vip

    def settlement(
        self, group_id: str, receipts: list[Receipt]
    ) -> dict[str, int]:
        group = self.store.get_provider_group(group_id)
        if group is None:
            raise NotFound(f"provider group not found: {group_id}")
        allowed = set(group.providers)
        return settlement_split(
            [receipt for receipt in receipts if receipt.provider_id in allowed]
        )


def settlement_split(receipts: list[Receipt]) -> dict[str, int]:
    """Sum receipt msat by serving provider."""
    split: dict[str, int] = {}
    for receipt in receipts:
        split[receipt.provider_id] = (
            split.get(receipt.provider_id, 0) + receipt.msat
        )
    return split
