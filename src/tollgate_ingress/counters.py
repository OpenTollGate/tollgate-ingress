"""Read nftables per-rule counters and record them in the meter.

The rendered rules carry `counter` and `comment "lease <id>"` for ingress and
`comment "lease <id> egress"` for the reverse path. `nft -j list table` exposes
both; this module sums them by lease and direction and records the meter.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .allocator import NotFound
from .apply import DataPlaneError
from .commerce import MeterStore
from .store import Store


@dataclass
class LeaseCounter:
    lease_id: str
    bytes: int
    packets: int
    direction: str = "ingress"


def parse_nft_json(payload: dict) -> list[LeaseCounter]:
    totals: dict[tuple[str, str], tuple[int, int]] = {}
    for item in payload.get("nftables") or []:
        rule = item.get("rule")
        if not rule:
            continue
        # nft -j puts the comment on the rule; accept the expression form too
        # for fixtures and older dumps.
        comment = rule.get("comment")
        counter = None
        for expr in rule.get("expr") or []:
            if "counter" in expr:
                counter = expr["counter"]
            if "comment" in expr and not comment:
                comment = expr["comment"]
        if not comment or not comment.startswith("lease "):
            continue
        lease_id = comment[len("lease ") :].strip()
        direction = "ingress"
        if lease_id.endswith(" egress"):
            direction = "egress"
            lease_id = lease_id[: -len(" egress")].strip()
        if not lease_id:
            continue
        values = counter or {}
        byte_count = int(values.get("bytes", 0))
        packet_count = int(values.get("packets", 0))
        key = (lease_id, direction)
        old_bytes, old_packets = totals.get(key, (0, 0))
        totals[key] = (
            old_bytes + byte_count,
            old_packets + packet_count,
        )
    return [
        LeaseCounter(
            lease_id=lease_id,
            bytes=byte_count,
            packets=packet_count,
            direction=direction,
        )
        for (lease_id, direction), (byte_count, packet_count) in sorted(
            totals.items()
        )
    ]


class CounterReader:
    def __init__(self, runner=None):
        self.runner = runner or subprocess.run

    def read_command(self, table: str = "tollgate_ingress") -> list[LeaseCounter]:
        result = self.runner(
            ["nft", "-j", "list", "table", "inet", table],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise DataPlaneError(
                f"nft list table failed: {result.stderr.strip()}"
            )
        return parse_nft_json(json.loads(result.stdout or "{}"))

    def read_file(self, path: str | Path) -> list[LeaseCounter]:
        return parse_nft_json(json.loads(Path(path).read_text()))

    def record(
        self,
        store: Store,
        counters: list[LeaseCounter],
        *,
        now=None,
    ) -> dict:
        errors = []
        recorded = 0
        for counter in counters:
            try:
                MeterStore(store).record(
                    counter.lease_id,
                    counter.direction,
                    counter.bytes,
                    packets=counter.packets,
                    now=now,
                )
                recorded += 1
            except NotFound as exc:
                errors.append(str(exc))
            except Exception as exc:  # pragma: no cover - defensive
                errors.append(f"{counter.lease_id}: {exc}")
        return {"recorded": recorded, "errors": errors}

    def sync(
        self,
        store: Store,
        table: str = "tollgate_ingress",
        *,
        now=None,
    ) -> dict:
        counters = self.read_command(table)
        result = self.record(store, counters, now=now)
        result["counters"] = [asdict(counter) for counter in counters]
        return result
