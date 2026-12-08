# MCP server

A minimal MCP stdio server over the same control-plane actions as the CLI and
HTTP API. It speaks JSON-RPC 2.0 on stdin/stdout:

- `initialize`
- `tools/list`
- `tools/call`
- `ping`

```sh
python -m tollgate_ingress.cli --db ingress.db mcp-serve
```

No network listener, no auth, no arbitrary shell. A local MCP client launches
the command and owns the process.

## Tools

| Tool | Purpose |
|---|---|
| `health` | row counts |
| `services_list` | list services |
| `leases_list` | list leases, optional state/service |
| `lease_allocate` | allocate a public port lease |
| `lease_release` | revoke a lease |
| `forward_render` | nftables DNAT rule |
| `wireguard_peer_render` | WireGuard `[Peer]` stanza |
| `fips_forward_render` | FIPS IPv6 DNAT rule |
| `synthetic_probe` | probe a service's public ingress |
| `dns_reconcile` | reconcile leases into a JSON DNS file |
| `groups_list` | list provider groups |
| `group_select` | select a healthy group VIP |

Each tool has a JSON schema in `tools/list`; `tools/call` returns MCP text
content. A tool failure sets `isError: true` with the message; an unknown tool
is a JSON-RPC `-32602` error.

## Example client config

```json
{
  "mcpServers": {
    "tollgate-ingress": {
      "command": "python",
      "args": ["-m", "tollgate_ingress.cli", "--db", "ingress.db", "mcp-serve"]
    }
  }
}
```

## Scope

- Stdio only.
- No authentication or remote transport.
- The tools do not apply nftables rules, create WireGuard peers, or run
  arbitrary commands. They allocate/release leases and render config.
