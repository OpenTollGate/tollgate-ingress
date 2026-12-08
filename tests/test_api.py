from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from tollgate_ingress import MemoryDns, Store  # noqa: E402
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
