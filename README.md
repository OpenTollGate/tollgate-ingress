# tollgate-ingress

Control plane and node agent for **paid public ingress**: port leases, DNS/TLS,
per-service metering, Cashu packages, and multi-WAN bonding on Ubuntu and
OpenWrt.

Status: **scaffold + cross-platform `node_bond` role implemented (2026-12-08).**
The control plane, DNS reconciler, FIPS/WireGuard ingress data planes, and
Cashu/L402 entitlement are designed in [`docs/PLAN.md`](docs/PLAN.md) and are
tracked there as checklist items.

## What is here

```text
ansible/
  roles/node_bond/        # Ubuntu + OpenWrt multi-WAN MPTCP client
  playbooks/node-bond.yml
  inventory/example.yml
docs/
  PLAN.md                 # the full plan and checklist
  blog/                   # design write-ups
tests/
  test_node_bond_contract.py
```

## The problem

TollGate can sell router internet access, paid egress, and (with this project)
public ingress. The missing abstraction is a **port lease**: a public
IP/protocol/port or range, mapped to an authorized device, with uniqueness,
expiry, DNS/TLS, health, a meter, and a payment. A bonding server is a different
product: it aggregates uplinks for egress and does not publish inbound ports.

The plan splits the protocol into a transport-independent service/lease/quote/
meter core plus profiles (`l2-portal`, `upstream-peer`, `fips-exit`,
`wireguard-exit`, `ingress`, `direct-ingress`, `bonding-market`, `http-l402`).
Protocol drafts:

- [OpenTollGate/tollgate#60](https://github.com/OpenTollGate/tollgate/pull/60) —
  common core + profiles
- [OpenTollGate/tollgate#61](https://github.com/OpenTollGate/tollgate/pull/61) —
  public ingress + port lease

## node_bond: laptops and routers, same role

`node_bond` runs the same `ss-local --mptcp` proxy and the same POSIX supervisor
on Debian/Ubuntu and OpenWrt. It discovers uplinks, registers one MPTCP endpoint
per adapter, adds per-source policy routes, and keeps the bond converged. The
current role exposes the bonded proxy as a SOCKS listener on `127.0.0.1:1080`;
system-wide TUN/TPROXY steering is the next adapter.

This works on a laptop with multiple USB-C/Thunderbolt Ethernet adapters, as
long as each adapter has an independent upstream. Multiple adapters on the same
switch or ISP are one bottleneck, not a bond.

```sh
cd ansible
ansible-playbook playbooks/node-bond.yml --limit laptop \
  -e node_bond_server_host=mptcp.example.net \
  -e @secrets.yml

# revert
ansible-playbook playbooks/node-bond.yml --limit laptop -e node_bond_state=absent
```

Required variables:

| Variable | Meaning |
|---|---|
| `node_bond_server_host` | MPTCP/Shadowsocks server |
| `node_bond_server_port` | default `65101` |
| `node_bond_password` | Vault/extra var; never committed |
| `node_bond_interfaces` | optional explicit list; empty = auto-discover |
| `node_bond_backup_interfaces` | weak/metered adapters to mark `backup` |

The role renders `/etc/node-bond/ss-local.json` (0600) and
`/etc/node-bond/bond.conf` (0644, no secrets), installs
`/usr/sbin/node-bond-supervisor.sh`, and uses systemd on Ubuntu or procd + cron
on OpenWrt.

## Design summary

- **Port leases:** shared IP + per-forward leases by default; dedicated IP as a
  premium tier; uniqueness per `(public_ip, protocol, port/range)`.
- **DDNS is a locator, not a transport:** the lease/endpoint database is the
  source of truth; DNS is a projection. Direct public IPv4/IPv6 is a first-class
  ingress; CGNAT needs a VPS/FIPS/SHC ingress.
- **Always-working ingress:** an ingress agent keeps independent tunnels to
  multiple ingress points; tunnels ride the current egress fallback, so a bond
  failure does not necessarily kill ingress. Full-path health and a 30–60 s DNS
  TTL select the healthy endpoint.
- **Multi-provider bonding:** Cashu makes paid servers interchangeable at the
  entitlement layer; providers give failover, not cross-server aggregation.
  Floating IP/VRRP, optional anycast, and DNS/rendezvous are the shared layer.
- **Cashu everywhere:** router access, bonding legs, egress data, ingress ports.
  The TollGate wire is not one protocol for all of it; a narrow core plus
  profiles is.

## Security

- No private keys, `nsec`, PSKs, or passwords in git.
- The only secret file is rendered `0600` from Vault/extra vars.
- The supervisor changes MPTCP endpoints and per-source tables only; it does not
  replace the main default route.
- OpenWrt support requires Python 3 for Ansible file modules; the role installs
  it when missing.

## License

MIT. See [`LICENSE`](LICENSE).
