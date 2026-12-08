"""DNS as a projection of leases.

The lease store is the source of truth. The reconciler compares the desired
records for active leases with the provider's actual records, creates or
updates what is missing, and deletes only records it owns (a `_lease.<name>`
TXT carries the lease id). It never deletes an unrelated record.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

from .models import (
    DnsRecord,
    DnsRecordType,
    LeaseState,
    ReconcileResult,
    from_iso,
    to_iso,
    utcnow,
)
from .store import Store


class DnsProvider(ABC):
    @abstractmethod
    def list_records(self, zone: str) -> list[DnsRecord]:
        ...

    @abstractmethod
    def ensure_record(self, record: DnsRecord) -> DnsRecord:
        ...

    @abstractmethod
    def delete_record(
        self, zone: str, name: str, record_type: DnsRecordType | str
    ) -> None:
        ...

    def supports(self, record_type: DnsRecordType) -> bool:
        return True


class MemoryDns(DnsProvider):
    """In-memory provider for tests and dry runs."""

    def __init__(self) -> None:
        self.records: dict[tuple[str, str, DnsRecordType], DnsRecord] = {}

    def list_records(self, zone: str) -> list[DnsRecord]:
        return [
            record
            for (record_zone, _, _), record in self.records.items()
            if record_zone == zone
        ]

    def ensure_record(self, record: DnsRecord) -> DnsRecord:
        self.records[(record.zone, record.name, record.type)] = record
        return record

    def delete_record(
        self, zone: str, name: str, record_type: DnsRecordType | str
    ) -> None:
        value = (
            record_type
            if isinstance(record_type, DnsRecordType)
            else DnsRecordType(str(record_type))
        )
        self.records.pop((zone, name, value), None)


class JsonFileDns(DnsProvider):
    """A small persistent provider for CLI use and local dogfooding."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.records: dict[tuple[str, str, DnsRecordType], DnsRecord] = {}
        if self.path.exists():
            for item in json.loads(self.path.read_text()):
                record = DnsRecord(
                    zone=item["zone"],
                    name=item["name"],
                    type=DnsRecordType(item["record_type"]),
                    value=item["value"],
                    ttl=int(item.get("ttl", 60)),
                    lease_id=item.get("lease_id", ""),
                    owned=bool(item.get("owned", False)),
                    updated_at=from_iso(item.get("updated_at")),
                )
                self.records[(record.zone, record.name, record.type)] = record

    def _flush(self) -> None:
        payload = [
            {
                "zone": record.zone,
                "name": record.name,
                "record_type": record.type.value,
                "value": record.value,
                "ttl": record.ttl,
                "lease_id": record.lease_id,
                "owned": record.owned,
                "updated_at": to_iso(record.updated_at),
            }
            for record in self.records.values()
        ]
        self.path.write_text(json.dumps(payload, indent=2, sort_keys=True))

    def list_records(self, zone: str) -> list[DnsRecord]:
        return [
            record
            for (record_zone, _, _), record in self.records.items()
            if record_zone == zone
        ]

    def ensure_record(self, record: DnsRecord) -> DnsRecord:
        self.records[(record.zone, record.name, record.type)] = record
        self._flush()
        return record

    def delete_record(
        self, zone: str, name: str, record_type: DnsRecordType | str
    ) -> None:
        value = (
            record_type
            if isinstance(record_type, DnsRecordType)
            else DnsRecordType(str(record_type))
        )
        self.records.pop((zone, name, value), None)
        self._flush()


class DnsReconciler:
    def __init__(
        self,
        store: Store,
        dns: DnsProvider,
        zone: str,
        ttl: int = 60,
    ):
        self.store = store
        self.dns = dns
        self.zone = zone
        self.ttl = ttl

    def desired_records(self, now: datetime | None = None) -> list[DnsRecord]:
        when = now or utcnow()
        records: list[DnsRecord] = []
        for lease in self.store.list_leases(state=LeaseState.ACTIVE):
            if not lease.dns_name:
                continue
            record_type = (
                DnsRecordType.AAAA if ":" in lease.public_ip else DnsRecordType.A
            )
            records.append(
                DnsRecord(
                    zone=self.zone,
                    name=lease.dns_name,
                    type=record_type,
                    value=lease.public_ip,
                    ttl=self.ttl,
                    lease_id=lease.id,
                    owned=True,
                    updated_at=when,
                )
            )
            records.append(
                DnsRecord(
                    zone=self.zone,
                    name=f"_lease.{lease.dns_name}",
                    type=DnsRecordType.TXT,
                    value=lease.id,
                    ttl=self.ttl,
                    lease_id=lease.id,
                    owned=True,
                    updated_at=when,
                )
            )
            if lease.ptr_name:
                records.append(
                    DnsRecord(
                        zone=self.zone,
                        name=lease.ptr_name,
                        type=DnsRecordType.PTR,
                        value=lease.dns_name,
                        ttl=self.ttl,
                        lease_id=lease.id,
                        owned=True,
                        updated_at=when,
                    )
                )
        return records

    def reconcile(
        self, now: datetime | None = None, grace_seconds: int = 300
    ) -> ReconcileResult:
        when = now or utcnow()
        result = ReconcileResult()
        desired = {(r.name, r.type): r for r in self.desired_records(when)}
        actual = {(r.name, r.type): r for r in self.dns.list_records(self.zone)}

        for key, record in desired.items():
            try:
                current = actual.get(key)
                if current is None:
                    self.dns.ensure_record(record)
                    result.created += 1
                elif current.value != record.value or current.ttl != record.ttl:
                    self.dns.ensure_record(record)
                    result.updated += 1
                else:
                    result.skipped += 1
            except Exception as exc:  # pragma: no cover - provider-specific
                result.errors.append(f"{record.name}/{record.type.value}: {exc}")

        for key, record in actual.items():
            if key in desired:
                continue
            if not record.owned:
                result.skipped += 1
                continue
            age = (when - record.updated_at).total_seconds()
            if age < grace_seconds:
                result.skipped += 1
                continue
            try:
                self.dns.delete_record(self.zone, record.name, record.type)
                result.deleted += 1
            except Exception as exc:  # pragma: no cover - provider-specific
                result.errors.append(f"{record.name}/{record.type.value}: {exc}")

        return result
