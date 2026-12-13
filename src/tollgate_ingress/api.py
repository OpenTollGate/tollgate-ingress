"""HTTP API for the control-plane core.

The API is a thin layer over the store, allocator, commerce managers and DNS
reconciler. It is optional: install with `pip install -e .[api]`.

    TOLLGATE_INGRESS_DB=ingress.db \
      uvicorn --factory tollgate_ingress.api:app_factory --reload

For a custom database, build the app with `create_app(store, dns, zone)`.
"""

from __future__ import annotations

import secrets
from dataclasses import asdict
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from .allocator import Conflict, LeaseAllocator, LeaseError, NoPortAvailable, NotFound
from .cashu import CashuGateway, MemoryCashu, SettlementManager
from .commerce import (
    CommitManager,
    CommitRequest,
    CommerceError,
    MeterStore,
    QuoteExpired,
    QuoteManager,
    QuoteNotOpen,
    ReceiptManager,
)
from .dataplane import render_forward
from .dns import DnsProvider, DnsReconciler, MemoryDns
from .groups import GroupSelector
from .health import EndpointSelector
from .profiles import WireGuardPeer, render_fips_forward, render_wireguard_peer
from .models import (
    Endpoint,
    LeaseState,
    MeterDirection,
    Protocol,
    Provider,
    ProviderGroup,
    QuoteState,
    Service,
    ServiceType,
    Tunnel,
    Vip,
)
from .store import Store


class ProviderIn(BaseModel):
    id: str
    name: str
    jurisdiction: str = ""
    payment_methods: list[str] = Field(default_factory=list)
    reputation: float = 0.0


class ServiceIn(BaseModel):
    id: str
    provider_id: str
    type: ServiceType
    protocol: Protocol
    public_ip: str = ""
    port_start: int = 0
    port_end: int = 0
    target: str = ""
    dns_name: str = ""
    tls_mode: str = "none"


class EndpointIn(BaseModel):
    id: str
    service_id: str
    public_ip: str
    path: str = "direct"
    health: Literal["up", "down", "unknown"] = "unknown"
    priority: int = 100


class EndpointHealthIn(BaseModel):
    health: Literal["up", "down", "unknown"]


class ProviderGroupIn(BaseModel):
    id: str
    name: str
    providers: list[str] = Field(default_factory=list)
    dns_name: str = ""
    tier: Literal["floating-ip", "anycast", "dns"] = "dns"


class VipIn(BaseModel):
    id: str
    group_id: str
    address: str
    kind: Literal["floating", "anycast", "dns"] = "dns"
    health: Literal["up", "down", "unknown"] = "unknown"
    priority: int = 100


class VipHealthIn(BaseModel):
    health: Literal["up", "down", "unknown"]


class TunnelIn(BaseModel):
    id: str
    service_id: str
    ingress_id: str
    kind: str = "command"
    endpoint: str
    health: Literal["up", "down", "unknown"] = "unknown"
    priority: int = 100
    desired: bool = True


class QuoteIn(BaseModel):
    service_id: str
    price_msat: int
    rate_msat_per_byte: int = 0
    unit: str = "byte"
    amount: int = 0
    package: str = ""
    ttl_seconds: int = 300


class CommitIn(BaseModel):
    quote_id: str
    payer_id: str
    idempotency_key: str
    public_ip: str | None = None
    protocol: Protocol | None = None
    port: int | None = None
    port_start: int | None = None
    port_end: int | None = None
    target: str | None = None
    ttl_seconds: int | None = None
    quota_bytes: int = 0
    dns_name: str = ""
    dedicated_ip: bool = False
    ptr_name: str = ""


class CommitRequestIn(BaseModel):
    quote_id: str
    public_ip: str | None = None
    protocol: Protocol | None = None
    port: int | None = None
    port_start: int | None = None
    port_end: int | None = None
    target: str | None = None
    ttl_seconds: int | None = None
    quota_bytes: int = 0
    dns_name: str = ""
    dedicated_ip: bool = False
    ptr_name: str = ""


class CommitManyIn(BaseModel):
    payer_id: str
    idempotency_key: str
    requests: list[CommitRequestIn]


class LeaseIn(BaseModel):
    service_id: str
    payer_id: str
    public_ip: str | None = None
    protocol: Protocol | None = None
    port: int | None = None
    port_start: int | None = None
    port_end: int | None = None
    target: str | None = None
    ttl_seconds: int = 3600
    quota_bytes: int = 0
    dns_name: str = ""
    dedicated_ip: bool = False
    ptr_name: str = ""


class MeterIn(BaseModel):
    lease_id: str
    direction: MeterDirection
    bytes: int
    connections: int = 0


class ReceiptIn(BaseModel):
    commit_id: str
    lease_id: str


class DnsReconcileIn(BaseModel):
    zone: str = ""
    ttl: int = 60
    grace_seconds: int = 300


class SettleIn(BaseModel):
    token: str


def _out(value: Any) -> Any:
    return jsonable_encoder(asdict(value))


def create_app(
    store: Store,
    dns: DnsProvider | None = None,
    zone: str = "",
    cashu: CashuGateway | None = None,
    token: str = "",
) -> FastAPI:
    store.initialize()
    dns = dns or MemoryDns()
    cashu = cashu or MemoryCashu()
    app = FastAPI(title="tollgate-ingress", version="0.1.0")

    # Authenticate every route except the liveness probe. The control plane
    # hands out leases and settles money, so it must never be exposed openly;
    # an empty token disables auth only for embedding/tests, and app_factory
    # refuses to start without one (see below).
    @app.middleware("http")
    async def _require_bearer(request: Request, call_next):
        if not token or request.url.path == "/health":
            return await call_next(request)
        header = request.headers.get("authorization", "")
        scheme, _, presented = header.partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(
            presented.strip(), token
        ):
            return JSONResponse(
                status_code=401,
                content={"error": "unauthorized"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        return await call_next(request)

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound) -> JSONResponse:
        return JSONResponse(status_code=404, content={"error": str(exc)})

    @app.exception_handler(Conflict)
    async def _conflict(_: Request, exc: Conflict) -> JSONResponse:
        return JSONResponse(status_code=409, content={"error": str(exc)})

    @app.exception_handler(NoPortAvailable)
    async def _no_port(_: Request, exc: NoPortAvailable) -> JSONResponse:
        return JSONResponse(status_code=409, content={"error": str(exc)})

    @app.exception_handler(QuoteNotOpen)
    async def _quote_not_open(_: Request, exc: QuoteNotOpen) -> JSONResponse:
        return JSONResponse(status_code=409, content={"error": str(exc)})

    @app.exception_handler(QuoteExpired)
    async def _quote_expired(_: Request, exc: QuoteExpired) -> JSONResponse:
        return JSONResponse(status_code=410, content={"error": str(exc)})

    @app.exception_handler(CommerceError)
    async def _commerce(_: Request, exc: CommerceError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @app.exception_handler(LeaseError)
    async def _lease(_: Request, exc: LeaseError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @app.exception_handler(ValueError)
    async def _value(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "zone": zone, "counts": store.counts()}

    @app.get("/v1/providers")
    def list_providers() -> list[Any]:
        return [_out(provider) for provider in store.list_providers()]

    @app.post("/v1/providers", status_code=201)
    def add_provider(body: ProviderIn) -> Any:
        return _out(store.add_provider(Provider(**body.model_dump())))

    @app.get("/v1/services")
    def list_services() -> list[Any]:
        return [_out(service) for service in store.list_services()]

    @app.post("/v1/services", status_code=201)
    def add_service(body: ServiceIn) -> Any:
        return _out(store.add_service(Service(**body.model_dump())))

    @app.get("/v1/services/{service_id}/endpoints")
    def list_endpoints(service_id: str) -> list[Any]:
        return [
            _out(endpoint) for endpoint in store.list_endpoints(service_id)
        ]

    @app.post("/v1/endpoints", status_code=201)
    def add_endpoint(body: EndpointIn) -> Any:
        return _out(store.add_endpoint(Endpoint(**body.model_dump())))

    @app.post("/v1/endpoints/{endpoint_id}/health")
    def mark_endpoint(endpoint_id: str, body: EndpointHealthIn) -> Any:
        return _out(EndpointSelector(store).mark(endpoint_id, body.health))

    @app.get("/v1/services/{service_id}/endpoints/select")
    def select_endpoint(
        service_id: str, allow_unknown: bool = False
    ) -> Any:
        endpoint = EndpointSelector(store).select(
            service_id, allow_unknown=allow_unknown
        )
        if endpoint is None:
            raise NotFound(f"no healthy endpoint for service: {service_id}")
        return _out(endpoint)

    @app.get("/v1/tunnels")
    def list_tunnels() -> list[Any]:
        return [_out(tunnel) for tunnel in store.list_tunnels()]

    @app.post("/v1/tunnels", status_code=201)
    def add_tunnel(body: TunnelIn) -> Any:
        return _out(store.add_tunnel(Tunnel(**body.model_dump())))

    @app.get("/v1/services/{service_id}/tunnels")
    def list_service_tunnels(service_id: str) -> list[Any]:
        return [_out(tunnel) for tunnel in store.list_tunnels(service_id)]

    @app.get("/v1/groups")
    def list_groups() -> list[Any]:
        return [
            _out(group) for group in store.list_provider_groups()
        ]

    @app.post("/v1/groups", status_code=201)
    def add_group(body: ProviderGroupIn) -> Any:
        return _out(
            store.add_provider_group(ProviderGroup(**body.model_dump()))
        )

    @app.get("/v1/groups/{group_id}/vips")
    def list_group_vips(group_id: str) -> list[Any]:
        return [_out(vip) for vip in store.list_vips(group_id)]

    @app.post("/v1/vips", status_code=201)
    def add_vip(body: VipIn) -> Any:
        return _out(store.add_vip(Vip(**body.model_dump())))

    @app.post("/v1/vips/{vip_id}/health")
    def mark_vip(vip_id: str, body: VipHealthIn) -> Any:
        return _out(GroupSelector(store).mark(vip_id, body.health))

    @app.get("/v1/groups/{group_id}/select")
    def select_vip(
        group_id: str, allow_unknown: bool = False
    ) -> Any:
        vip = GroupSelector(store).select(
            group_id, allow_unknown=allow_unknown
        )
        if vip is None:
            raise NotFound(f"no healthy VIP for group: {group_id}")
        return _out(vip)

    @app.get("/v1/groups/{group_id}/settlement")
    def group_settlement(group_id: str) -> dict[str, int]:
        return GroupSelector(store).settlement(
            group_id, store.list_receipts()
        )

    @app.get("/v1/quotes")
    def list_quotes(state: QuoteState | None = None) -> list[Any]:
        return [_out(quote) for quote in QuoteManager(store).list(state)]

    @app.get("/v1/quotes/{quote_id}")
    def get_quote(quote_id: str) -> Any:
        quote = store.get_quote(quote_id)
        if quote is None:
            raise NotFound(f"quote not found: {quote_id}")
        return _out(quote)

    @app.post("/v1/quotes", status_code=201)
    def create_quote(body: QuoteIn) -> Any:
        quote = QuoteManager(store).create(
            service_id=body.service_id,
            price_msat=body.price_msat,
            rate_msat_per_byte=body.rate_msat_per_byte,
            unit=body.unit,
            amount=body.amount,
            package=body.package,
            ttl_seconds=body.ttl_seconds,
        )
        return _out(quote)

    @app.get("/v1/commits")
    def list_commits() -> list[Any]:
        return [_out(commit) for commit in store.list_commits()]

    @app.post("/v1/commits", status_code=201)
    def commit(body: CommitIn) -> dict[str, Any]:
        created, leases = CommitManager(store).commit(**body.model_dump())
        return {
            "commit": _out(created),
            "leases": [_out(lease) for lease in leases],
        }

    @app.post("/v1/commits/bulk", status_code=201)
    def commit_bulk(body: CommitManyIn) -> dict[str, Any]:
        requests = [
            CommitRequest(**request.model_dump()) for request in body.requests
        ]
        created, leases = CommitManager(store).commit_many(
            body.payer_id, body.idempotency_key, requests
        )
        return {
            "commit": _out(created),
            "leases": [_out(lease) for lease in leases],
        }

    @app.get("/v1/leases")
    def list_leases(
        state: LeaseState | None = None, service_id: str | None = None
    ) -> list[Any]:
        return [
            _out(lease)
            for lease in store.list_leases(state=state, service_id=service_id)
        ]

    @app.post("/v1/leases", status_code=201)
    def allocate(body: LeaseIn) -> Any:
        lease = LeaseAllocator(store).allocate(**body.model_dump())
        return _out(lease)

    @app.get("/v1/leases/{lease_id}")
    def get_lease(lease_id: str) -> Any:
        lease = store.get_lease(lease_id)
        if lease is None:
            raise NotFound(f"lease not found: {lease_id}")
        return _out(lease)

    @app.delete("/v1/leases/{lease_id}")
    def release(lease_id: str) -> Any:
        return _out(LeaseAllocator(store).release(lease_id))

    @app.get(
        "/v1/leases/{lease_id}/forward",
        response_class=PlainTextResponse,
    )
    def render_lease_forward(
        lease_id: str,
        target: str,
        target_port: int | None = None,
        target_port_end: int | None = None,
        table: str = "tollgate_ingress",
    ) -> str:
        lease = store.get_lease(lease_id)
        if lease is None:
            raise NotFound(f"lease not found: {lease_id}")
        return render_forward(
            lease,
            target,
            target_port=target_port,
            target_port_end=target_port_end,
            table=table,
        )

    @app.get(
        "/v1/leases/{lease_id}/wireguard-peer",
        response_class=PlainTextResponse,
    )
    def render_lease_wireguard_peer(
        lease_id: str,
        target: str,
        public_key: str,
        endpoint: str = "",
        keepalive: int = 0,
    ) -> str:
        lease = store.get_lease(lease_id)
        if lease is None:
            raise NotFound(f"lease not found: {lease_id}")
        return render_wireguard_peer(
            lease,
            WireGuardPeer(
                public_key=public_key,
                target_ip=target,
                endpoint=endpoint,
                persistent_keepalive=keepalive,
            ),
        )

    @app.get(
        "/v1/leases/{lease_id}/fips-forward",
        response_class=PlainTextResponse,
    )
    def render_lease_fips_forward(
        lease_id: str,
        target: str,
        target_port: int | None = None,
        table: str = "tollgate_ingress",
    ) -> str:
        lease = store.get_lease(lease_id)
        if lease is None:
            raise NotFound(f"lease not found: {lease_id}")
        return render_fips_forward(
            lease,
            target,
            target_port=target_port,
            table=table,
        )

    @app.get("/v1/leases/{lease_id}/meters")
    def list_meters(lease_id: str) -> list[Any]:
        return [_out(meter) for meter in MeterStore(store).list(lease_id)]

    @app.post("/v1/meters", status_code=201)
    def record_meter(body: MeterIn) -> Any:
        return _out(
            MeterStore(store).record(
                lease_id=body.lease_id,
                direction=body.direction,
                byte_count=body.bytes,
                connections=body.connections,
            )
        )

    @app.get("/v1/receipts")
    def list_receipts(commit_id: str | None = None) -> list[Any]:
        return [_out(receipt) for receipt in ReceiptManager(store).list(commit_id)]

    @app.post("/v1/receipts", status_code=201)
    def create_receipt(body: ReceiptIn) -> Any:
        return _out(
            ReceiptManager(store).create(
                commit_id=body.commit_id, lease_id=body.lease_id
            )
        )

    @app.post("/v1/receipts/{receipt_id}/settle", status_code=201)
    def settle_receipt(receipt_id: str, body: SettleIn) -> Any:
        return _out(
            SettlementManager(store, cashu).settle_receipt(
                receipt_id, body.token
            )
        )

    @app.get("/v1/receipts/{receipt_id}/payments")
    def list_payments(receipt_id: str) -> list[Any]:
        return [
            _out(payment)
            for payment in SettlementManager(store, cashu).list(receipt_id)
        ]

    @app.post("/v1/dns/reconcile")
    def reconcile_dns(body: DnsReconcileIn) -> Any:
        target_zone = body.zone or zone
        if not target_zone:
            raise ValueError("a zone is required")
        result = DnsReconciler(
            store, dns, zone=target_zone, ttl=body.ttl
        ).reconcile(grace_seconds=body.grace_seconds)
        return _out(result)

    return app


def app_factory() -> FastAPI:
    """Build the app for `uvicorn --factory tollgate_ingress.api:app_factory`.

    `TOLLGATE_INGRESS_TOKEN` is required: the API leases ports and settles
    payments, so it must not start unauthenticated. `TOLLGATE_INGRESS_CASHU_COMMAND`
    selects the real wallet adapter instead of the in-memory test gateway.
    """
    import os

    from .cashu import CommandCashuGateway

    token = os.environ.get("TOLLGATE_INGRESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "TOLLGATE_INGRESS_TOKEN is required; refusing to serve an "
            "unauthenticated control plane"
        )
    db = os.environ.get("TOLLGATE_INGRESS_DB", "tollgate-ingress.db")
    cashu = None
    command = os.environ.get("TOLLGATE_INGRESS_CASHU_COMMAND", "").strip()
    if command:
        cashu = CommandCashuGateway(
            command=command,
            timeout=int(os.environ.get("TOLLGATE_INGRESS_CASHU_TIMEOUT", "60")),
        )
    return create_app(Store(db), cashu=cashu, token=token)
