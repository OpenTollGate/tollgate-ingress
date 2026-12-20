from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

from tollgate_ingress.dns_http import CloudflareDns, DeSecDns
from tollgate_ingress.models import DnsRecord, DnsRecordType


class FakeHttp:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[tuple[str, str, dict, bytes | None]] = []

    def request(self, method, url, headers, body=None):
        self.calls.append((method, url, headers, body))
        return self.handler(method, url, headers, body)


def cloudflare_handler(records):
    def handler(method, url, headers, body=None):
        parsed = urlparse(url)
        if "/dns_records" in parsed.path:
            if method == "GET":
                query = parse_qs(parsed.query)
                if "name" in query:
                    matches = [
                        record
                        for record in records
                        if record["name"] == query["name"][0]
                        and record["type"] == query["type"][0]
                    ]
                    return 200, {"result": matches}
                return 200, {"result": records}
            return 200, {"success": True}
        return 404, {"error": "unexpected"}

    return handler


def test_cloudflare_list_marks_owned() -> None:
    records = [
        {
            "id": "r1",
            "type": "A",
            "name": "home.ingress.example",
            "content": "203.0.113.10",
            "ttl": 60,
            "modified_on": "2026-12-08T00:00:00Z",
        },
        {
            "id": "r2",
            "type": "TXT",
            "name": "_lease.home.ingress.example",
            "content": "lease-abc",
            "ttl": 60,
            "modified_on": "2026-12-08T00:00:00Z",
        },
    ]
    http = FakeHttp(cloudflare_handler(records))
    dns = CloudflareDns("token", "ingress.example", http=http, zone_id="zone1")
    listed = {record.type: record for record in dns.list_records("ingress.example")}
    assert listed[DnsRecordType.A].owned is True
    assert listed[DnsRecordType.A].lease_id == "lease-abc"
    assert listed[DnsRecordType.TXT].owned is True


def test_cloudflare_create_and_update() -> None:
    records = [
        {
            "id": "r1",
            "type": "A",
            "name": "home.ingress.example",
            "content": "203.0.113.10",
            "ttl": 60,
            "modified_on": "2026-12-08T00:00:00Z",
        }
    ]
    http = FakeHttp(cloudflare_handler(records))
    dns = CloudflareDns("token", "ingress.example", http=http, zone_id="zone1")

    dns.ensure_record(
        DnsRecord(
            zone="ingress.example",
            name="home.ingress.example",
            type=DnsRecordType.A,
            value="203.0.113.11",
            ttl=60,
        )
    )
    assert any(call[0] == "PUT" for call in http.calls)

    dns.ensure_record(
        DnsRecord(
            zone="ingress.example",
            name="new.ingress.example",
            type=DnsRecordType.A,
            value="203.0.113.12",
            ttl=60,
        )
    )
    assert any(call[0] == "POST" for call in http.calls)

    dns.delete_record(
        "ingress.example", "home.ingress.example", DnsRecordType.A
    )
    assert any(call[0] == "DELETE" for call in http.calls)


def desec_handler(rrsets):
    def handler(method, url, headers, body=None):
        if method == "GET":
            return 200, rrsets
        return 200, {}

    return handler


def test_desec_list_and_write() -> None:
    rrsets = [
        {
            "subname": "home",
            "type": "A",
            "records": ["203.0.113.10"],
            "ttl": 60,
            "updated": "2026-12-08T00:00:00Z",
        },
        {
            "subname": "_lease.home",
            "type": "TXT",
            "records": ["lease-abc"],
            "ttl": 60,
            "updated": "2026-12-08T00:00:00Z",
        },
    ]
    http = FakeHttp(desec_handler(rrsets))
    dns = DeSecDns("token", "ingress.example", http=http)

    listed = {record.type: record for record in dns.list_records("ingress.example")}
    assert listed[DnsRecordType.A].owned is True
    assert listed[DnsRecordType.A].lease_id == "lease-abc"

    dns.ensure_record(
        DnsRecord(
            zone="ingress.example",
            name="home.ingress.example",
            type=DnsRecordType.A,
            value="203.0.113.11",
            ttl=60,
        )
    )
    put = next(call for call in http.calls if call[0] == "PUT")
    assert "/rrsets/home/A/" in put[1]
    assert json.loads(put[3]) == {"records": ["203.0.113.11"], "ttl": 60}

    dns.delete_record(
        "ingress.example", "home.ingress.example", DnsRecordType.A
    )
    assert any(call[0] == "DELETE" for call in http.calls)


def test_cloudflare_ensure_record_proxied_flag() -> None:
    records = []
    http = FakeHttp(cloudflare_handler(records))
    dns = CloudflareDns("token", "ingress.example", http=http, zone_id="zone1")
    rec = DnsRecord(
        zone="ingress.example",
        name="bond.ingress.example",
        type=DnsRecordType.A,
        value="203.0.113.10",
        ttl=60,
    )
    dns.ensure_record(rec, proxied=True)
    post = [call for call in http.calls if call[0] == "POST"][-1]
    payload = json.loads(post[3].decode())
    assert payload["proxied"] is True
    assert payload["name"] == "bond.ingress.example"

    http.calls.clear()
    dns.ensure_record(rec)
    post = [call for call in http.calls if call[0] == "POST"][-1]
    payload = json.loads(post[3].decode())
    assert payload["proxied"] is False
