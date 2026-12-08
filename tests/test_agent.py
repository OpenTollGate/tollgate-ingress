from __future__ import annotations

import pytest

from tollgate_ingress import (
    CommandTunnelDriver,
    Endpoint,
    IngressAgent,
    MemoryTunnelDriver,
    NotFound,
    Protocol,
    Provider,
    Service,
    ServiceType,
    Store,
    SyntheticProbe,
    Tunnel,
)


@pytest.fixture()
def store(tmp_path):
    db = Store(tmp_path / "agent.db")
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


def add_tunnel(store, tunnel_id, priority, health="up", desired=True):
    store.add_tunnel(
        Tunnel(
            id=tunnel_id,
            service_id="s1",
            ingress_id=f"ing-{tunnel_id}",
            kind="command",
            endpoint=f"{tunnel_id}.example",
            priority=priority,
            health=health,
            desired=desired,
            start_command=f"start {tunnel_id}",
            stop_command=f"stop {tunnel_id}",
        )
    )


def test_plan_and_make_before_break(store) -> None:
    add_tunnel(store, "t1", 100)
    add_tunnel(store, "t2", 50)
    add_tunnel(store, "t3", 10, desired=False)
    add_tunnel(store, "t4", 200, health="down")

    agent = IngressAgent(store)
    desired, stale = agent.plan("s1")
    assert [tunnel.id for tunnel in desired] == ["t1", "t2"]
    assert {tunnel.id for tunnel in stale} == {"t3", "t4"}

    driver = MemoryTunnelDriver()
    driver.running.add("t3")
    report = agent.reconcile("s1", driver)
    assert report.started == ["t1", "t2"]
    assert report.stopped == ["t3"]
    assert report.skipped == ["t4"]
    assert driver.events == [("start", "t1"), ("start", "t2"), ("stop", "t3")]

    again = agent.reconcile("s1", driver)
    assert again.kept == ["t1", "t2"]
    assert again.started == []


def test_dry_run_does_not_touch_driver(store) -> None:
    add_tunnel(store, "t1", 100)
    add_tunnel(store, "t2", 50, desired=False)
    driver = MemoryTunnelDriver()
    report = IngressAgent(store).reconcile("s1", driver, dry_run=True)
    assert report.dry_run is True
    assert report.started == ["t1"]
    assert report.stopped == ["t2"]
    assert driver.events == []


def test_command_driver(store) -> None:
    class Result:
        returncode = 0

    class Runner:
        def __init__(self):
            self.commands = []

        def __call__(self, command, **kwargs):
            self.commands.append(command)
            return Result()

    runner = Runner()
    driver = CommandTunnelDriver(runner)
    tunnel = Tunnel(
        id="t1",
        service_id="s1",
        ingress_id="ing",
        kind="command",
        endpoint="example",
        start_command="up",
        stop_command="down",
    )
    assert driver.start(tunnel) is True
    assert driver.is_running("t1") is True
    assert driver.stop(tunnel) is True
    assert driver.is_running("t1") is False
    assert runner.commands == ["up", "down"]

    empty = Tunnel(
        id="t2",
        service_id="s1",
        ingress_id="ing",
        kind="command",
        endpoint="example",
    )
    assert driver.start(empty) is False


def test_synthetic_probe_marks_health(store) -> None:
    store.add_endpoint(
        Endpoint(id="e1", service_id="s1", public_ip="203.0.113.10", path="direct")
    )
    store.add_endpoint(
        Endpoint(id="e2", service_id="s1", public_ip="203.0.113.11", path="fips")
    )

    def opener(url, timeout=None):
        if "203.0.113.10" in url:
            return object()
        raise OSError("down")

    probe = SyntheticProbe(store)
    assert probe.probe_service("s1", "https://{host}/", opener=opener) is True
    health = {endpoint.id: endpoint.health for endpoint in store.list_endpoints("s1")}
    assert health == {"e1": "up", "e2": "down"}
    assert probe.probe_endpoint("e2", "https://{host}/", opener=opener) is False
    with pytest.raises(NotFound):
        probe.probe_endpoint("missing", "https://{host}/", opener=opener)
