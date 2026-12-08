# Allocation adapters

Two ingress providers use different allocation models. Both produce
`ForwardPlan`s; the control plane does not care which model allocated the port.

## micro-vpn-ansible

- Each client gets a `/30` VPN subnet (`10.254.N.0/30`, host `10.254.N.1`).
- Each client gets a fixed 1000-port public block:
  client 1: `1000–1999`, client 2: `2000–2999`, …
- Public port = internal port; the target is the client's WireGuard address.
- Payment is a one-time Cashu/L402 config fee, not per-port usage.

**Port-space limit:** the public port is 16-bit. With 1000-port blocks starting
at 1000, only **64 clients** fit on one public IP
(`(65535 - 1000 + 1) // 1000`). The upstream “253 clients” figure needs
multiple public IPs or smaller blocks. `MicroVpnAllocation` rejects
`client_index > 64`.

```python
MicroVpnAllocation(
    client_index=1, internal_port=1000,
    target_ip="10.254.1.1", public_ip="203.0.113.10",
).to_plan()
```

## SHC VPN

- Dedicated public IPv4 per subscription.
- Per-forward allocation: protocol, public port/range, target device, target
  port.
- Up to 64 forwards per subscription; ranges are allowed.
- `ShcAllocation` enforces non-overlapping public ranges and the 64-forward
  cap.

```python
ShcForward(
    public_ip="203.0.113.10", public_port_start=443, public_port_end=443,
    target_ip="10.0.0.2", target_port=8443,
).to_plan()
```

## Scope

The adapters model allocation and produce forwarding plans. They do not call
the micro-vpn/SHC APIs, create WireGuard peers, or apply nftables rules.
