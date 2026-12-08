"""Ingress agent: make-before-break tunnel reconciliation.

A service can have several ingress tunnels. The agent starts every desired,
non-down tunnel before stopping the ones that are no longer desired. That is the
make-before-break rule: a new path is up before the old one is removed.

The driver is pluggable. `MemoryTunnelDriver` is for tests; `CommandTunnelDriver`
runs the `start_command`/`stop_command` stored on a tunnel. The latter is only
used by the explicit `--apply` CLI path.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from typing import Protocol

from .allocator import NotFound
from .health import EndpointSelector, HttpProbe
from .models import Tunnel
from .store import Store


class TunnelDriver(Protocol):
    def is_running(self, tunnel_id: str) -> bool:
        ...

    def start(self, tunnel: Tunnel) -> bool:
        ...

    def stop(self, tunnel: Tunnel) -> bool:
        ...


@dataclass
class ReconcileReport:
    started: list[str] = field(default_factory=list)
    stopped: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    dry_run: bool = False


class MemoryTunnelDriver:
    def __init__(self) -> None:
        self.running: set[str] = set()
        self.events: list[tuple[str, str]] = []

    def is_running(self, tunnel_id: str) -> bool:
        return tunnel_id in self.running

    def start(self, tunnel: Tunnel) -> bool:
        self.running.add(tunnel.id)
        self.events.append(("start", tunnel.id))
        return True

    def stop(self, tunnel: Tunnel) -> bool:
        self.running.discard(tunnel.id)
        self.events.append(("stop", tunnel.id))
        return True


class CommandTunnelDriver:
    def __init__(self, runner=None):
        self.runner = runner or subprocess.run
        self.running: set[str] = set()

    def is_running(self, tunnel_id: str) -> bool:
        return tunnel_id in self.running

    def _run(self, command: str) -> bool:
        if not command:
            return False
        result = self.runner(
            command,
            shell=True,
            check=False,
            capture_output=True,
            text=True,
        )
        return result.returncode == 0

    def start(self, tunnel: Tunnel) -> bool:
        if not self._run(tunnel.start_command):
            return False
        self.running.add(tunnel.id)
        return True

    def stop(self, tunnel: Tunnel) -> bool:
        if not self._run(tunnel.stop_command):
            return False
        self.running.discard(tunnel.id)
        return True


class IngressAgent:
    def __init__(self, store: Store):
        self.store = store

    def plan(self, service_id: str) -> tuple[list[Tunnel], list[Tunnel]]:
        tunnels = self.store.list_tunnels(service_id)
        desired = [
            tunnel
            for tunnel in tunnels
            if tunnel.desired and tunnel.health != "down"
        ]
        desired.sort(key=lambda tunnel: (-tunnel.priority, tunnel.id))
        desired_ids = {tunnel.id for tunnel in desired}
        stale = [tunnel for tunnel in tunnels if tunnel.id not in desired_ids]
        return desired, stale

    def reconcile(
        self,
        service_id: str,
        driver: TunnelDriver,
        *,
        dry_run: bool = False,
    ) -> ReconcileReport:
        desired, stale = self.plan(service_id)
        report = ReconcileReport(dry_run=dry_run)

        # Make before break: start every desired tunnel first.
        for tunnel in desired:
            if not dry_run and driver.is_running(tunnel.id):
                report.kept.append(tunnel.id)
                continue
            if dry_run:
                report.started.append(tunnel.id)
                continue
            try:
                if driver.start(tunnel):
                    report.started.append(tunnel.id)
                else:
                    report.errors.append(f"start failed: {tunnel.id}")
            except Exception as exc:  # pragma: no cover - driver-specific
                report.errors.append(f"start {tunnel.id}: {exc}")

        # Then stop the tunnels that are no longer desired or are down.
        for tunnel in stale:
            if dry_run:
                report.stopped.append(tunnel.id)
                continue
            if not driver.is_running(tunnel.id):
                report.skipped.append(tunnel.id)
                continue
            try:
                if driver.stop(tunnel):
                    report.stopped.append(tunnel.id)
                else:
                    report.errors.append(f"stop failed: {tunnel.id}")
            except Exception as exc:  # pragma: no cover - driver-specific
                report.errors.append(f"stop {tunnel.id}: {exc}")

        return report


class SyntheticProbe:
    def __init__(self, store: Store):
        self.store = store

    def probe_endpoint(
        self,
        endpoint_id: str,
        url_template: str,
        *,
        timeout: float = 5.0,
        opener=None,
    ) -> bool:
        endpoint = self.store.get_endpoint(endpoint_id)
        if endpoint is None:
            raise NotFound(f"endpoint not found: {endpoint_id}")
        healthy = HttpProbe(
            url_template, timeout=timeout, opener=opener
        ).probe(endpoint)
        self.store.set_endpoint_health(
            endpoint_id, "up" if healthy else "down"
        )
        return healthy

    def probe_service(
        self,
        service_id: str,
        url_template: str,
        *,
        timeout: float = 5.0,
        opener=None,
    ) -> bool:
        probe = HttpProbe(url_template, timeout=timeout, opener=opener)
        EndpointSelector(self.store).probe_all(service_id, probe)
        return EndpointSelector(self.store).select(service_id) is not None
