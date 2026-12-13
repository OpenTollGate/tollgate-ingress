from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from tollgate_ingress import MemoryDns, Store  # noqa: E402
from tollgate_ingress.api import create_app  # noqa: E402


@pytest.fixture()
def client(tmp_path):
    store = Store(tmp_path / "auth.db")
    app = create_app(store, MemoryDns(), "ingress.example", token="s3cret")
    with TestClient(app) as test_client:
        yield test_client
    store.close()


def test_health_is_open(client: TestClient) -> None:
    assert client.get("/health").status_code == 200


def test_api_requires_bearer(client: TestClient) -> None:
    response = client.get("/v1/providers")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json() == {"error": "unauthorized"}


def test_wrong_token_is_rejected(client: TestClient) -> None:
    response = client.get(
        "/v1/providers", headers={"Authorization": "Bearer nope"}
    )
    assert response.status_code == 401


def test_bearer_allows_api(client: TestClient) -> None:
    headers = {"Authorization": "Bearer s3cret"}
    assert client.get("/v1/providers", headers=headers).status_code == 200
    created = client.post(
        "/v1/providers",
        headers=headers,
        json={"id": "p1", "name": "Test", "payment_methods": ["cashu"]},
    )
    assert created.status_code == 201


def test_app_factory_requires_token(monkeypatch, tmp_path) -> None:
    from tollgate_ingress.api import app_factory

    monkeypatch.delenv("TOLLGATE_INGRESS_TOKEN", raising=False)
    monkeypatch.setenv("TOLLGATE_INGRESS_DB", str(tmp_path / "f.db"))
    with pytest.raises(RuntimeError, match="TOLLGATE_INGRESS_TOKEN"):
        app_factory()


def test_app_factory_uses_command_gateway(monkeypatch, tmp_path) -> None:
    import tollgate_ingress.api as api_mod
    from tollgate_ingress.cashu import CommandCashuGateway

    captured: dict = {}

    def fake_create_app(store, dns=None, zone="", cashu=None, token="", **kwargs):
        captured["cashu"] = cashu
        captured["token"] = token
        captured["db"] = store
        return object()

    monkeypatch.setattr(api_mod, "create_app", fake_create_app)
    monkeypatch.setenv("TOLLGATE_INGRESS_TOKEN", "s3cret")
    monkeypatch.setenv("TOLLGATE_INGRESS_DB", str(tmp_path / "f.db"))
    monkeypatch.setenv("TOLLGATE_INGRESS_CASHU_COMMAND", "/bin/false")
    api_mod.app_factory()
    assert isinstance(captured["cashu"], CommandCashuGateway)
    assert captured["cashu"].command == "/bin/false"
    assert captured["token"] == "s3cret"
