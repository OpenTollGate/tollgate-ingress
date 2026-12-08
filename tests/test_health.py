from __future__ import annotations

import pytest

from tollgate_ingress import (
    Endpoint,
    EndpointSelector,
    HttpProbe,
    Protocol,
    Provider,
    Service,
    ServiceType,
    Store,
)


@pytest.fixture()
def store(tmp_path):
    db = Store(tmp_path / "health.db")
    db.initialize()
    db.add_provider(Provider(id="p1", name="Test"))
    db.add_service(
        Service(
            id="s1",
            provider_id="p1",
            type=ServiceType.INGRESS,
            protocol=Protocol.TCP,
            public_ip="203.0.113.10",
            port_start=10000,
            port_end=10000,
            target="fd00::1:8080",
        )
    )
    yield db
    db.close()


def add_endpoint(store, endpoint_id, priority, health):
    store.add_endpoint(
        Endpoint(
            id=endpoint_id,
            service_id="s1",
            public_ip="203.0.113.10",
            path="direct",
            priority=priority,
            health=health,
        )
    )


def test_select_highest_priority_up(store) -> None:
    add_endpoint(store, "e1", 10, "up")
    add_endpoint(store, "e2", 100, "up")
    selected = EndpointSelector(store).select("s1")
    assert selected.id == "e2"


def test_select_ignores_down_and_unknown(store) -> None:
    add_endpoint(store, "e1", 10, "up")
    add_endpoint(store, "e2", 100, "down")
    add_endpoint(store, "e3", 200, "unknown")
    assert EndpointSelector(store).select("s1").id == "e1"
    assert EndpointSelector(store).select("s1", allow_unknown=True).id == "e1"


def test_select_none_when_all_down(store) -> None:
    add_endpoint(store, "e1", 10, "down")
    assert EndpointSelector(store).select("s1") is None


def test_mark_changes_selection(store) -> None:
    add_endpoint(store, "e1", 10, "up")
    add_endpoint(store, "e2", 100, "up")
    selector = EndpointSelector(store)
    assert selector.select("s1").id == "e2"
    selector.mark("e2", "down")
    assert selector.select("s1").id == "e1"


def test_probe_all_updates_health(store) -> None:
    add_endpoint(store, "e1", 10, "unknown")
    add_endpoint(store, "e2", 100, "unknown")

    class Prober:
        def probe(self, endpoint):
            return endpoint.id == "e1"

    results = EndpointSelector(store).probe_all("s1", Prober())
    assert results == {"e1": "up", "e2": "down"}
    assert EndpointSelector(store).select("s1").id == "e1"


def test_http_probe_uses_host_and_timeout() -> None:
    seen = []

    def opener(url, timeout=None):
        seen.append((url, timeout))
        return object()

    endpoint = Endpoint(
        id="e1",
        service_id="s1",
        public_ip="203.0.113.10",
        path="direct",
        health="up",
    )
    assert HttpProbe("https://{host}:8443/health", timeout=2, opener=opener).probe(
        endpoint
    )
    assert seen == [("https://203.0.113.10:8443/health", 2)]


def test_http_probe_handles_failure_and_ipv6() -> None:
    def failing(url, timeout=None):
        raise OSError("down")

    endpoint = Endpoint(
        id="e2",
        service_id="s1",
        public_ip="fd00::1",
        path="direct",
        health="up",
    )
    seen = []

    def opener(url, timeout=None):
        seen.append(url)
        raise OSError("down")

    probe = HttpProbe("https://{host}/", opener=opener)
    assert probe.probe(endpoint) is False
    assert seen == ["https://[fd00::1]/"]
