from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from tollgate_ingress import MemoryCashu, MemoryDns, Store  # noqa: E402
from tollgate_ingress.api import create_app  # noqa: E402


@pytest.fixture()
def client(tmp_path):
    store = Store(tmp_path / "api.db")
    app = create_app(store, MemoryDns(), "ingress.example")
    with TestClient(app) as test_client:
        yield test_client
    store.close()


def _seed(client: TestClient) -> str:
    assert client.post(
        "/v1/providers",
        json={"id": "p1", "name": "Test", "payment_methods": ["cashu"]},
    ).status_code == 201
    assert client.post(
        "/v1/services",
        json={
            "id": "s1",
            "provider_id": "p1",
            "type": "ingress",
            "protocol": "tcp",
            "public_ip": "203.0.113.10",
            "port_start": 10000,
            "port_end": 10000,
            "target": "fd00::1:8080",
            "dns_name": "home.ingress.example",
        },
    ).status_code == 201
    response = client.post(
        "/v1/quotes",
        json={
            "service_id": "s1",
            "price_msat": 1000,
            "rate_msat_per_byte": 2,
            "ttl_seconds": 300,
        },
    )
    assert response.status_code == 201
    return response.json()["id"]


def test_api_flow(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    quote_id = _seed(client)

    commit = client.post(
        "/v1/commits",
        json={
            "quote_id": quote_id,
            "payer_id": "npub1test",
            "idempotency_key": "order-1",
        },
    )
    assert commit.status_code == 201
    payload = commit.json()
    lease_id = payload["leases"][0]["id"]
    commit_id = payload["commit"]["id"]
    assert payload["leases"][0]["port_start"] == 10000

    replay = client.post(
        "/v1/commits",
        json={
            "quote_id": quote_id,
            "payer_id": "npub1test",
            "idempotency_key": "order-1",
        },
    )
    assert replay.status_code == 201
    assert replay.json()["leases"][0]["id"] == lease_id

    meter = client.post(
        "/v1/meters",
        json={"lease_id": lease_id, "direction": "egress", "bytes": 100},
    )
    assert meter.status_code == 201
    assert meter.json()["bytes"] == 100

    receipt = client.post(
        "/v1/receipts",
        json={"commit_id": commit_id, "lease_id": lease_id},
    )
    assert receipt.status_code == 201
    assert receipt.json()["msat"] == 1200

    reconcile = client.post(
        "/v1/dns/reconcile", json={"zone": "ingress.example"}
    )
    assert reconcile.status_code == 200
    assert reconcile.json()["created"] == 2

    released = client.delete(f"/v1/leases/{lease_id}")
    assert released.status_code == 200
    assert released.json()["state"] == "revoked"


def test_endpoint_flow(client: TestClient) -> None:
    _seed(client)
    assert client.post(
        "/v1/endpoints",
        json={
            "id": "e1",
            "service_id": "s1",
            "public_ip": "203.0.113.10",
            "path": "direct",
            "priority": 100,
            "health": "up",
        },
    ).status_code == 201
    assert client.post(
        "/v1/endpoints",
        json={
            "id": "e2",
            "service_id": "s1",
            "public_ip": "203.0.113.11",
            "path": "fips",
            "priority": 50,
            "health": "up",
        },
    ).status_code == 201

    listed = client.get("/v1/services/s1/endpoints")
    assert listed.status_code == 200
    assert len(listed.json()) == 2

    selected = client.get("/v1/services/s1/endpoints/select")
    assert selected.status_code == 200
    assert selected.json()["id"] == "e1"

    assert client.post(
        "/v1/endpoints/e1/health", json={"health": "down"}
    ).status_code == 200
    selected = client.get("/v1/services/s1/endpoints/select")
    assert selected.json()["id"] == "e2"

    assert client.post(
        "/v1/endpoints/e2/health", json={"health": "down"}
    ).status_code == 200
    assert client.get("/v1/services/s1/endpoints/select").status_code == 404


def test_bulk_commit(client: TestClient) -> None:
    first_quote = _seed(client)
    assert client.post(
        "/v1/services",
        json={
            "id": "s2",
            "provider_id": "p1",
            "type": "ingress",
            "protocol": "tcp",
            "public_ip": "203.0.113.11",
            "port_start": 10000,
            "port_end": 10000,
            "target": "fd00::2:8080",
        },
    ).status_code == 201
    second_quote = client.post(
        "/v1/quotes",
        json={"service_id": "s2", "price_msat": 2000, "ttl_seconds": 300},
    ).json()["id"]

    response = client.post(
        "/v1/commits/bulk",
        json={
            "payer_id": "npub1test",
            "idempotency_key": "bulk-1",
            "requests": [
                {"quote_id": first_quote},
                {"quote_id": second_quote},
            ],
        },
    )
    assert response.status_code == 201
    leases = response.json()["leases"]
    assert len(leases) == 2
    assert {lease["service_id"] for lease in leases} == {"s1", "s2"}

    replay = client.post(
        "/v1/commits/bulk",
        json={
            "payer_id": "npub1test",
            "idempotency_key": "bulk-1",
            "requests": [
                {"quote_id": first_quote},
                {"quote_id": second_quote},
            ],
        },
    )
    assert [lease["id"] for lease in replay.json()["leases"]] == [
        lease["id"] for lease in leases
    ]


def test_settlement_api(tmp_path) -> None:
    store = Store(tmp_path / "settle.db")
    gateway = MemoryCashu()
    app = create_app(store, MemoryDns(), "ingress.example", gateway)
    with TestClient(app) as client:
        quote_id = _seed(client)
        commit = client.post(
            "/v1/commits",
            json={
                "quote_id": quote_id,
                "payer_id": "npub1test",
                "idempotency_key": "settle-1",
            },
        ).json()
        lease_id = commit["leases"][0]["id"]
        commit_id = commit["commit"]["id"]
        client.post(
            "/v1/meters",
            json={"lease_id": lease_id, "direction": "egress", "bytes": 100},
        )
        receipt = client.post(
            "/v1/receipts",
            json={"commit_id": commit_id, "lease_id": lease_id},
        ).json()
        gateway.register("cashuA-test", receipt["msat"], "mint.test")

        settled = client.post(
            f"/v1/receipts/{receipt['id']}/settle",
            json={"token": "cashuA-test"},
        )
        assert settled.status_code == 201
        assert settled.json()["state"] == "settled"

        replay = client.post(
            f"/v1/receipts/{receipt['id']}/settle",
            json={"token": "other-token"},
        )
        assert replay.json()["id"] == settled.json()["id"]

        payments = client.get(f"/v1/receipts/{receipt['id']}/payments")
        assert payments.status_code == 200
        assert len(payments.json()) == 1
    store.close()


def test_group_api(client: TestClient) -> None:
    quote_id = _seed(client)
    assert client.post(
        "/v1/groups",
        json={
            "id": "g1",
            "name": "EU ingress",
            "providers": ["p1", "p2"],
            "tier": "dns",
        },
    ).status_code == 201
    assert client.post(
        "/v1/vips",
        json={
            "id": "v1",
            "group_id": "g1",
            "address": "203.0.113.10",
            "kind": "dns",
            "priority": 10,
            "health": "up",
        },
    ).status_code == 201
    assert client.post(
        "/v1/vips",
        json={
            "id": "v2",
            "group_id": "g1",
            "address": "203.0.113.11",
            "kind": "dns",
            "priority": 100,
            "health": "up",
        },
    ).status_code == 201

    selected = client.get("/v1/groups/g1/select")
    assert selected.status_code == 200
    assert selected.json()["id"] == "v2"

    assert client.post(
        "/v1/vips/v2/health", json={"health": "down"}
    ).status_code == 200
    assert client.get("/v1/groups/g1/select").json()["id"] == "v1"

    commit = client.post(
        "/v1/commits",
        json={
            "quote_id": quote_id,
            "payer_id": "npub1test",
            "idempotency_key": "group-settle",
        },
    ).json()
    lease_id = commit["leases"][0]["id"]
    commit_id = commit["commit"]["id"]
    client.post(
        "/v1/meters",
        json={"lease_id": lease_id, "direction": "egress", "bytes": 100},
    )
    receipt = client.post(
        "/v1/receipts",
        json={"commit_id": commit_id, "lease_id": lease_id},
    ).json()

    split = client.get("/v1/groups/g1/settlement")
    assert split.status_code == 200
    assert split.json() == {"p1": receipt["msat"]}


def test_tunnel_api(client: TestClient) -> None:
    _seed(client)
    created = client.post(
        "/v1/tunnels",
        json={
            "id": "t1",
            "service_id": "s1",
            "ingress_id": "ing-a",
            "kind": "command",
            "endpoint": "ing-a.example",
            "priority": 100,
            "health": "up",
        },
    )
    assert created.status_code == 201
    assert created.json()["desired"] is True
    listed = client.get("/v1/services/s1/tunnels")
    assert listed.status_code == 200
    assert [tunnel["id"] for tunnel in listed.json()] == ["t1"]


def test_forward_api(client: TestClient) -> None:
    quote_id = _seed(client)
    commit = client.post(
        "/v1/commits",
        json={
            "quote_id": quote_id,
            "payer_id": "npub1test",
            "idempotency_key": "forward-1",
        },
    ).json()
    lease_id = commit["leases"][0]["id"]
    response = client.get(
        f"/v1/leases/{lease_id}/forward",
        params={"target": "10.0.0.2", "target_port": 8080},
    )
    assert response.status_code == 200
    assert "dnat to 10.0.0.2:8080" in response.text


def test_profile_api(client: TestClient) -> None:
    quote_id = _seed(client)
    commit = client.post(
        "/v1/commits",
        json={
            "quote_id": quote_id,
            "payer_id": "npub1test",
            "idempotency_key": "profile-1",
        },
    ).json()
    lease_id = commit["leases"][0]["id"]
    key = "A" * 43 + "="

    wg = client.get(
        f"/v1/leases/{lease_id}/wireguard-peer",
        params={"target": "10.0.0.2", "public_key": key},
    )
    assert wg.status_code == 200
    assert "AllowedIPs = 10.0.0.2/32" in wg.text

    assert client.post(
        "/v1/services",
        json={
            "id": "s6",
            "provider_id": "p1",
            "type": "ingress",
            "protocol": "tcp",
            "public_ip": "2001:db8::10",
            "port_start": 10000,
            "port_end": 10000,
            "target": "fd00::1:8080",
        },
    ).status_code == 201
    fips_quote = client.post(
        "/v1/quotes",
        json={"service_id": "s6", "price_msat": 1000, "ttl_seconds": 300},
    ).json()["id"]
    fips_commit = client.post(
        "/v1/commits",
        json={
            "quote_id": fips_quote,
            "payer_id": "npub1test",
            "idempotency_key": "profile-fips",
        },
    ).json()
    fips = client.get(
        f"/v1/leases/{fips_commit['leases'][0]['id']}/fips-forward",
        params={"target": "fd00::1", "target_port": 8080},
    )
    assert fips.status_code == 200
    assert "dnat to [fd00::1]:8080" in fips.text


def test_api_errors(client: TestClient) -> None:
    assert client.get("/v1/quotes/missing").status_code == 404
    quote_id = _seed(client)
    assert client.post(
        "/v1/leases",
        json={"service_id": "s1", "payer_id": "holder", "port": 10000},
    ).status_code == 201

    conflict = client.post(
        "/v1/commits",
        json={
            "quote_id": quote_id,
            "payer_id": "payer",
            "idempotency_key": "order-conflict",
            "port": 10000,
        },
    )
    assert conflict.status_code == 409
    assert "error" in conflict.json()
