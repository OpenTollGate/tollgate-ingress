from __future__ import annotations

import io
import json

import pytest

from tollgate_ingress import (
    Protocol,
    Provider,
    Service,
    ServiceType,
    Store,
)
from tollgate_ingress.mcp import handle_request, serve


@pytest.fixture()
def store(tmp_path):
    db = Store(tmp_path / "mcp.db")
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
            target="10.0.0.2:8080",
        )
    )
    yield db
    db.close()


def request(store, method, params=None, request_id=1):
    return handle_request(
        store,
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            **(params or {}),
        },
    )


def call(store, name, arguments=None):
    response = request(
        store,
        "tools/call",
        {"params": {"name": name, "arguments": arguments or {}}},
    )
    assert response is not None
    assert "result" in response
    return response["result"]


def test_initialize_and_tools_list(store) -> None:
    response = request(store, "initialize", {"params": {}})
    assert response["result"]["protocolVersion"] == "2024-11-05"
    listed = request(store, "tools/list")
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert {"health", "lease_allocate", "forward_render"} <= names


def test_tool_calls(store) -> None:
    health = call(store, "health")
    assert health["isError"] is False
    assert json.loads(health["content"][0]["text"])["services"] == 1

    lease = call(
        store,
        "lease_allocate",
        {"service_id": "s1", "payer_id": "npub1test"},
    )
    assert lease["isError"] is False
    lease_data = json.loads(lease["content"][0]["text"])
    assert lease_data["port_start"] == 10000

    forward = call(
        store,
        "forward_render",
        {
            "lease_id": lease_data["id"],
            "target": "10.0.0.2",
            "target_port": 8080,
        },
    )
    assert forward["isError"] is False
    assert "dnat to 10.0.0.2:8080" in forward["content"][0]["text"]


def test_unknown_method_and_tool(store) -> None:
    unknown = request(store, "does/not/exist")
    assert unknown["error"]["code"] == -32601

    missing = request(
        store,
        "tools/call",
        {"params": {"name": "missing", "arguments": {}}},
    )
    assert missing["error"]["code"] == -32602
    assert "unknown tool" in missing["error"]["message"]


def test_stdio_loop(store) -> None:
    stdin = io.StringIO(
        "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
                json.dumps(
                    {"jsonrpc": "2.0", "method": "notifications/initialized"}
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "health", "arguments": {}},
                    }
                ),
            ]
        )
        + "\n"
    )
    stdout = io.StringIO()
    serve(store, stdin=stdin, stdout=stdout)
    lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert [line["id"] for line in lines] == [1, 2]
    assert lines[0]["result"]["serverInfo"]["name"] == "tollgate-ingress"
