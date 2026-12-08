"""Minimal MCP stdio server for the ingress control plane.

Implements the JSON-RPC subset an MCP client needs:

- initialize
- tools/list
- tools/call
- ping

No network transport, no auth, no arbitrary command execution. The tools are
the same operations exposed by the CLI and HTTP API.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Callable, TextIO

from .allocator import LeaseAllocator, NotFound
from .dataplane import render_forward
from .dns import DnsReconciler, JsonFileDns
from .groups import GroupSelector
from .health import EndpointSelector, HttpProbe
from .models import LeaseState
from .profiles import WireGuardPeer, render_fips_forward, render_wireguard_peer
from .store import Store

PROTOCOL_VERSION = "2024-11-05"


def _default(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _json(value: Any) -> str:
    return json.dumps(value, default=_default, indent=2, sort_keys=True)


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], str]

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


def _schema(properties: dict[str, Any], required: list[str] | None = None):
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
    }


def build_tools(store: Store) -> dict[str, Tool]:
    def health(_: dict[str, Any]) -> str:
        return _json(store.counts())

    def services_list(_: dict[str, Any]) -> str:
        return _json([asdict(service) for service in store.list_services()])

    def leases_list(args: dict[str, Any]) -> str:
        state = args.get("state")
        leases = store.list_leases(
            state=LeaseState(state) if state else None,
            service_id=args.get("service_id"),
        )
        return _json([asdict(lease) for lease in leases])

    def lease_allocate(args: dict[str, Any]) -> str:
        lease = LeaseAllocator(store).allocate(
            service_id=args["service_id"],
            payer_id=args["payer_id"],
            public_ip=args.get("public_ip"),
            protocol=args.get("protocol"),
            port=args.get("port"),
            port_start=args.get("port_start"),
            port_end=args.get("port_end"),
            target=args.get("target"),
            ttl_seconds=args.get("ttl_seconds", 3600),
            quota_bytes=args.get("quota_bytes", 0),
            dns_name=args.get("dns_name", ""),
            dedicated_ip=args.get("dedicated_ip", False),
            ptr_name=args.get("ptr_name", ""),
        )
        return _json(asdict(lease))

    def lease_release(args: dict[str, Any]) -> str:
        return _json(asdict(LeaseAllocator(store).release(args["lease_id"])))

    def forward_render(args: dict[str, Any]) -> str:
        lease = store.get_lease(args["lease_id"])
        if lease is None:
            raise NotFound(f"lease not found: {args['lease_id']}")
        return render_forward(
            lease,
            args["target"],
            target_port=args.get("target_port"),
            target_port_end=args.get("target_port_end"),
            table=args.get("table", "tollgate_ingress"),
        )

    def wireguard_peer_render(args: dict[str, Any]) -> str:
        lease = store.get_lease(args["lease_id"])
        if lease is None:
            raise NotFound(f"lease not found: {args['lease_id']}")
        return render_wireguard_peer(
            lease,
            WireGuardPeer(
                public_key=args["public_key"],
                target_ip=args["target"],
                endpoint=args.get("endpoint", ""),
                persistent_keepalive=args.get("keepalive", 0),
            ),
        )

    def fips_forward_render(args: dict[str, Any]) -> str:
        lease = store.get_lease(args["lease_id"])
        if lease is None:
            raise NotFound(f"lease not found: {args['lease_id']}")
        return render_fips_forward(
            lease,
            args["target"],
            target_port=args.get("target_port"),
            table=args.get("table", "tollgate_ingress"),
        )

    def synthetic_probe(args: dict[str, Any]) -> str:
        probe = HttpProbe(
            args.get("url_template", "https://{host}/"),
            timeout=args.get("timeout", 5.0),
        )
        EndpointSelector(store).probe_all(args["service_id"], probe)
        return _json(
            {
                "healthy": EndpointSelector(store).select(args["service_id"])
                is not None
            }
        )

    def dns_reconcile(args: dict[str, Any]) -> str:
        dns = JsonFileDns(
            args.get("dns_file", "tollgate-ingress-dns.json")
        )
        result = DnsReconciler(
            store,
            dns,
            zone=args["zone"],
            ttl=args.get("ttl", 60),
        ).reconcile(grace_seconds=args.get("grace_seconds", 300))
        return _json(asdict(result))

    def groups_list(_: dict[str, Any]) -> str:
        return _json(
            [asdict(group) for group in store.list_provider_groups()]
        )

    def group_select(args: dict[str, Any]) -> str:
        vip = GroupSelector(store).select(args["group_id"])
        return _json(asdict(vip) if vip else None)

    tools = [
        Tool("health", "Control-plane row counts", _schema({}), health),
        Tool("services_list", "List services", _schema({}), services_list),
        Tool(
            "leases_list",
            "List leases",
            _schema(
                {
                    "state": {"type": "string"},
                    "service_id": {"type": "string"},
                }
            ),
            leases_list,
        ),
        Tool(
            "lease_allocate",
            "Allocate a public port lease",
            _schema(
                {
                    "service_id": {"type": "string"},
                    "payer_id": {"type": "string"},
                    "public_ip": {"type": "string"},
                    "protocol": {"type": "string"},
                    "port": {"type": "integer"},
                    "port_start": {"type": "integer"},
                    "port_end": {"type": "integer"},
                    "target": {"type": "string"},
                    "ttl_seconds": {"type": "integer"},
                    "quota_bytes": {"type": "integer"},
                    "dns_name": {"type": "string"},
                    "dedicated_ip": {"type": "boolean"},
                    "ptr_name": {"type": "string"},
                },
                ["service_id", "payer_id"],
            ),
            lease_allocate,
        ),
        Tool(
            "lease_release",
            "Release a lease",
            _schema({"lease_id": {"type": "string"}}, ["lease_id"]),
            lease_release,
        ),
        Tool(
            "forward_render",
            "Render the nftables DNAT rule for a lease",
            _schema(
                {
                    "lease_id": {"type": "string"},
                    "target": {"type": "string"},
                    "target_port": {"type": "integer"},
                    "target_port_end": {"type": "integer"},
                    "table": {"type": "string"},
                },
                ["lease_id", "target"],
            ),
            forward_render,
        ),
        Tool(
            "wireguard_peer_render",
            "Render a WireGuard [Peer] stanza",
            _schema(
                {
                    "lease_id": {"type": "string"},
                    "target": {"type": "string"},
                    "public_key": {"type": "string"},
                    "endpoint": {"type": "string"},
                    "keepalive": {"type": "integer"},
                },
                ["lease_id", "target", "public_key"],
            ),
            wireguard_peer_render,
        ),
        Tool(
            "fips_forward_render",
            "Render a FIPS IPv6 DNAT rule",
            _schema(
                {
                    "lease_id": {"type": "string"},
                    "target": {"type": "string"},
                    "target_port": {"type": "integer"},
                    "table": {"type": "string"},
                },
                ["lease_id", "target"],
            ),
            fips_forward_render,
        ),
        Tool(
            "synthetic_probe",
            "Probe a service's public ingress",
            _schema(
                {
                    "service_id": {"type": "string"},
                    "url_template": {"type": "string"},
                    "timeout": {"type": "number"},
                },
                ["service_id"],
            ),
            synthetic_probe,
        ),
        Tool(
            "dns_reconcile",
            "Reconcile leases into a JSON DNS file",
            _schema(
                {
                    "zone": {"type": "string"},
                    "dns_file": {"type": "string"},
                    "ttl": {"type": "integer"},
                    "grace_seconds": {"type": "integer"},
                },
                ["zone"],
            ),
            dns_reconcile,
        ),
        Tool("groups_list", "List provider groups", _schema({}), groups_list),
        Tool(
            "group_select",
            "Select a healthy group VIP",
            _schema({"group_id": {"type": "string"}}, ["group_id"]),
            group_select,
        ),
    ]
    return {tool.name: tool for tool in tools}


def handle_request(store: Store, request: dict[str, Any]) -> dict[str, Any] | None:
    if request.get("jsonrpc") != "2.0":
        return {
            "jsonrpc": "2.0",
            "id": request.get("id"),
            "error": {"code": -32600, "message": "invalid request"},
        }

    method = request.get("method")
    request_id = request.get("id")

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": "tollgate-ingress",
                    "version": "0.1.0",
                },
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "tools": [tool.public() for tool in build_tools(store).values()]
            },
        }

    if method == "tools/call":
        params = request.get("params") or {}
        name = params.get("name")
        arguments = params.get("arguments") or {}
        tool = build_tools(store).get(name)
        if tool is None:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {
                    "code": -32602,
                    "message": f"unknown tool: {name}",
                },
            }
        try:
            text = tool.handler(arguments)
            result = {
                "content": [{"type": "text", "text": text}],
                "isError": False,
            }
        except Exception as exc:
            result = {
                "content": [{"type": "text", "text": str(exc)}],
                "isError": True,
            }
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": -32601, "message": f"unknown method: {method}"},
    }


def serve(
    store: Store,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> None:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            stdout.write(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "parse error"},
                    }
                )
                + "\n"
            )
            stdout.flush()
            continue
        response = handle_request(store, request)
        if response is not None:
            stdout.write(json.dumps(response) + "\n")
            stdout.flush()
