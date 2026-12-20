"""HTTP DNS providers: Cloudflare and deSEC.

Both adapters implement the same `DnsProvider` interface as `MemoryDns` and
`JsonFileDns`. They mark records as owned when a `_lease.<name>` TXT exists, so
the reconciler can delete only our records.

Credentials are passed in, never read from git. Use a token scoped to the zone.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Protocol

from .dns import DnsProvider
from .models import DnsRecord, DnsRecordType, from_iso, utcnow


class HttpClient(Protocol):
    def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None = None,
    ) -> tuple[int, Any]:
        ...


class UrllibHttp:
    def request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None = None,
    ) -> tuple[int, Any]:
        request = urllib.request.Request(
            url, data=body, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                raw = response.read()
                return response.status, json.loads(raw or b"{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                payload = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                payload = {"error": raw.decode("utf-8", "replace")}
            return exc.code, payload


def _mark_owned(records: list[DnsRecord]) -> list[DnsRecord]:
    """Mark records that have a `_lease.<name>` TXT marker."""
    markers = {
        record.name: record.value
        for record in records
        if record.type is DnsRecordType.TXT and record.name.startswith("_lease.")
    }
    for record in records:
        if (
            record.type is DnsRecordType.TXT
            and record.name.startswith("_lease.")
            and record.value.startswith("lease-")
        ):
            record.owned = True
        marker = markers.get(f"_lease.{record.name}")
        if marker:
            record.owned = True
            record.lease_id = marker
    return records


class CloudflareDns(DnsProvider):
    API = "https://api.cloudflare.com/client/v4"

    def __init__(
        self,
        token: str,
        zone: str,
        *,
        http: HttpClient | None = None,
        zone_id: str | None = None,
    ):
        self.token = token
        self.zone = zone
        self.http = http or UrllibHttp()
        self._zone_id = zone_id

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> Any:
        body = json.dumps(payload).encode() if payload is not None else None
        status, data = self.http.request(
            method, self.API + path, self._headers(), body
        )
        if status >= 400:
            raise RuntimeError(f"Cloudflare {method} {path}: {status} {data}")
        return data

    def _resolve_zone(self) -> str:
        if self._zone_id:
            return self._zone_id
        data = self._request(
            "GET", f"/zones?name={urllib.parse.quote(self.zone)}"
        )
        result = data.get("result") or []
        if not result:
            raise RuntimeError(f"Cloudflare zone not found: {self.zone}")
        self._zone_id = result[0]["id"]
        return self._zone_id

    def _find(self, name: str, record_type: DnsRecordType) -> dict[str, Any] | None:
        zone_id = self._resolve_zone()
        query = urllib.parse.urlencode(
            {"name": name, "type": record_type.value}
        )
        data = self._request(
            "GET", f"/zones/{zone_id}/dns_records?{query}"
        )
        result = data.get("result") or []
        return result[0] if result else None

    def list_records(self, zone: str) -> list[DnsRecord]:
        zone_id = self._resolve_zone()
        data = self._request(
            "GET", f"/zones/{zone_id}/dns_records?per_page=100"
        )
        records = []
        for item in data.get("result") or []:
            records.append(
                DnsRecord(
                    zone=zone,
                    name=item["name"],
                    type=DnsRecordType(item["type"]),
                    value=item["content"],
                    ttl=int(item.get("ttl", 60)),
                    updated_at=from_iso(item.get("modified_on")) or utcnow(),
                )
            )
        return _mark_owned(records)

    def ensure_record(self, record: DnsRecord, *, proxied: bool = False) -> DnsRecord:
        zone_id = self._resolve_zone()
        payload = {
            "type": record.type.value,
            "name": record.name,
            "content": record.value,
            "ttl": record.ttl,
            # Default DNS-only: public dashboards are served by Caddy with its
            # own certificate. Sites that opt in via observability.dns_proxied
            # use the Cloudflare orange cloud (e.g. when the origin is not
            # reachable from some client networks).
            "proxied": bool(proxied),
        }
        existing = self._find(record.name, record.type)
        if existing:
            self._request(
                "PUT", f"/zones/{zone_id}/dns_records/{existing['id']}", payload
            )
        else:
            self._request("POST", f"/zones/{zone_id}/dns_records", payload)
        return record

    def delete_record(
        self, zone: str, name: str, record_type: DnsRecordType | str
    ) -> None:
        value = (
            record_type
            if isinstance(record_type, DnsRecordType)
            else DnsRecordType(str(record_type))
        )
        existing = self._find(name, value)
        if existing:
            zone_id = self._resolve_zone()
            self._request(
                "DELETE", f"/zones/{zone_id}/dns_records/{existing['id']}"
            )


class DeSecDns(DnsProvider):
    API = "https://desec.io/api/v1/domains"

    def __init__(
        self,
        token: str,
        zone: str,
        *,
        http: HttpClient | None = None,
    ):
        self.token = token
        self.zone = zone
        self.http = http or UrllibHttp()

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Token {self.token}",
            "Content-Type": "application/json",
        }

    def _request(
        self, method: str, path: str, payload: Any | None = None
    ) -> Any:
        body = json.dumps(payload).encode() if payload is not None else None
        status, data = self.http.request(
            method,
            f"{self.API}/{self.zone}/rrsets/{path}",
            self._headers(),
            body,
        )
        if status >= 400:
            raise RuntimeError(f"deSEC {method} {path}: {status} {data}")
        return data

    def _subname(self, name: str) -> str:
        if name == self.zone:
            return "@"
        suffix = "." + self.zone
        return name[: -len(suffix)] if name.endswith(suffix) else name

    def list_records(self, zone: str) -> list[DnsRecord]:
        data = self._request("GET", "")
        records = []
        for rrset in data or []:
            subname = rrset["subname"]
            name = zone if subname == "@" else f"{subname}.{zone}"
            for value in rrset.get("records") or []:
                records.append(
                    DnsRecord(
                        zone=zone,
                        name=name,
                        type=DnsRecordType(rrset["type"]),
                        value=value,
                        ttl=int(rrset.get("ttl", 60)),
                        updated_at=from_iso(rrset.get("updated")) or utcnow(),
                    )
                )
        return _mark_owned(records)

    def ensure_record(self, record: DnsRecord) -> DnsRecord:
        subname = self._subname(record.name)
        self._request(
            "PUT",
            f"{urllib.parse.quote(subname)}/{record.type.value}/",
            {"records": [record.value], "ttl": record.ttl},
        )
        return record

    def delete_record(
        self, zone: str, name: str, record_type: DnsRecordType | str
    ) -> None:
        value = (
            record_type
            if isinstance(record_type, DnsRecordType)
            else DnsRecordType(str(record_type))
        )
        subname = self._subname(name)
        self._request(
            "DELETE", f"{urllib.parse.quote(subname)}/{value.value}/"
        )
