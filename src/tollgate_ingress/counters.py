"""Read nftables per-rule counters and record them in the meter.

The rendered rules carry `counter` and `comment "lease <id>"`. `nft -j list
table` exposes both; this module sums them by lease and records ingress bytes
and packets.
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


def parse_nft_json(payload: dict) -> list[LeaseCounter]:
    totals: dict[str, tuple[int, int]] = {}
    for item in payload.get("nftables") or []:
        rule = item.get("rule")
        if not rule:
            continue
        comment = None
        counter = None
        for expr in rule.get("expr") or []:
            if "counter" in expr:
                counter = expr["counter"]
            if "comment" in expr:
                comment = expr["comment"]
        if not comment or not comment.startswith("lease "):
            continue
        lease_id = comment[len("lease ") :].strip()
        if not lease_id:
            continue
        values = counter or {}
        byte_count = int(values.get("bytes", 0))
        packet_count = int(values.get("packets", 0))
        old_bytes, old_packets = totals.get(lease_id, (0, 0))
        totals[lease_id] = (
            old_bytes + byte_count,
            old_packets + packet_count,
        )
    return [
        LeaseCounter(lease_id=lease_id, bytes=byte_count, packets=packet_count)
        for lease_id, (byte_count, packet_count) in sorted(totals.items())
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
                    "ingress",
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
