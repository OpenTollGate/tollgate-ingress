"""Endpoint health and selection.

A service can have several endpoints. Only `up` endpoints are candidates; the
highest priority wins, with the endpoint id as a deterministic tie-break. A
prober can be run over all endpoints to update their health before selection.
"""

from __future__ import annotations

import urllib.request
from typing import Callable, Protocol

from .allocator import NotFound
from .models import Endpoint
from .store import Store

HEALTH_STATES = ("up", "down", "unknown")


class Prober(Protocol):
    def probe(self, endpoint: Endpoint) -> bool:
        ...


class EndpointSelector:
    def __init__(self, store: Store):
        self.store = store

    def select(
        self, service_id: str, *, allow_unknown: bool = False
    ) -> Endpoint | None:
        endpoints = self.store.list_endpoints(service_id)
        healthy = [endpoint for endpoint in endpoints if endpoint.health == "up"]
        if not healthy and allow_unknown:
            healthy = [
                endpoint
                for endpoint in endpoints
                if endpoint.health in ("up", "unknown")
            ]
        if not healthy:
            return None
        return max(healthy, key=lambda endpoint: (endpoint.priority, endpoint.id))

    def mark(self, endpoint_id: str, health: str) -> Endpoint:
        if health not in HEALTH_STATES:
            raise ValueError(f"health must be one of {HEALTH_STATES}")
        endpoint = self.store.set_endpoint_health(endpoint_id, health)
        if endpoint is None:
            raise NotFound(f"endpoint not found: {endpoint_id}")
        return endpoint

    def probe_all(self, service_id: str, prober: Prober) -> dict[str, str]:
        results: dict[str, str] = {}
        for endpoint in self.store.list_endpoints(service_id):
            healthy = False
            try:
                healthy = bool(prober.probe(endpoint))
            except Exception:
                healthy = False
            health = "up" if healthy else "down"
            self.store.set_endpoint_health(endpoint.id, health)
            results[endpoint.id] = health
        return results


class HttpProbe:
    def __init__(
        self,
        url_template: str = "https://{host}/",
        *,
        timeout: float = 5.0,
        opener: Callable[..., object] | None = None,
    ):
        self.url_template = url_template
        self.timeout = timeout
        self.opener = opener or urllib.request.urlopen

    def probe(self, endpoint: Endpoint) -> bool:
        host = (
            f"[{endpoint.public_ip}]"
            if ":" in endpoint.public_ip
            else endpoint.public_ip
        )
        url = self.url_template.format(host=host, endpoint=endpoint)
        try:
            self.opener(url, timeout=self.timeout)
            return True
        except Exception:
            return False
