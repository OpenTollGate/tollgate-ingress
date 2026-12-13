# tollgate-ingress

Control plane and node agent for **paid public ingress**: port leases, DNS/TLS,
per-service metering, Cashu packages, and multi-WAN bonding on Ubuntu and
OpenWrt.

Status: **`node_bond` + control-plane lease/DNS/quote/commit/meter/receipt core,
atomic multi-leg commit, HTTP API, Cloudflare/deSEC adapters, endpoint
health/selection, provider groups/VIPs, the Cashu settlement boundary, command
gateway and test-only mint/wallet deployment, the ingress agent/synthetic
probe, the nftables forward renderer/applier, nftables counter export, the
WireGuard/FIPS profile renderers, the WireGuard peer and FIPS route appliers,
the MicroVpn/Shc allocation adapters, a pinned native Cashu wallet container,
a real Nutshell mint with native NUT-03 redemption, the MCP stdio server, the
probe timer/alert wrapper, a public-ingress dogfood on `hermes-nvme`, a real
two-subflow `node_bond` measurement against the OMR server, and a ConWrt
`paid-ingress` hardware apply through the OMR `vpn` zone implemented
(2026-12-09).** Permanent ingress deployment, billing (after E2-R), and a
Lightning-funded production mint remain.

## What is here

```text
ansible/
  roles/node_bond/        # Ubuntu + OpenWrt multi-WAN MPTCP client
  playbooks/node-bond.yml
  inventory/example.yml
src/tollgate_ingress/     # lease store, allocator, DNS reconciler, CLI
docs/
  PLAN.md                 # the full plan and checklist
  CONTROL-PLANE.md        # lease/DNS core: schema, rules, CLI
  blog/                   # design write-ups
tests/
  test_node_bond_contract.py
  test_leases.py
  test_dns_reconciler.py
  test_cli.py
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
Protocol proposals are **draft PRs for maintainer review**, not changes on the
protocol repo's `main`:

- [#67](https://github.com/OpenTollGate/tollgate/pull/67) — common core + profiles
- [#65](https://github.com/OpenTollGate/tollgate/pull/65) — public ingress + port lease
- [#66](https://github.com/OpenTollGate/tollgate/pull/66) — locator, endpoint sets, provider groups

The earlier unilateral merges #60/#61/#63 were reverted in
[#64](https://github.com/OpenTollGate/tollgate/pull/64).

## node_bond: laptops and routers, same role

`node_bond` runs the same MPTCP proxy and POSIX supervisor on Debian/Ubuntu and
OpenWrt. It discovers uplinks, registers one MPTCP endpoint per adapter, adds
per-source policy routes, and keeps the bond converged. The default `socks` mode
exposes `127.0.0.1:1080`; `tproxy` mode redirects TCP output and forwarded TCP
through `ss-redir` and nftables.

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

### TUN/TPROXY mode

Set `node_bond_mode: tproxy` to redirect TCP output into `ss-redir` instead of
exposing a SOCKS listener. `node_bond_server_ips` must list the bonding server's
IPv4 address so its own connection is excluded. Local subnets are excluded from
`node_bond_tproxy_exclude`. This is TCP-only; see
[`docs/NODE-BOND.md`](docs/NODE-BOND.md) for the safety notes and verification.

## Control plane core (first slice)

The control plane now implements the object the product sells: a **port lease**
and the DNS projection of that lease.

- `Store` — SQLite schema for providers, services, endpoints, leases and DNS
  records.
- `LeaseAllocator` — one `BEGIN IMMEDIATE` check-and-insert; unique per
  `(public_ip, protocol, overlapping range)`; TTL, quota, release and renew.
- `QuoteManager` / `CommitManager` — priced offer, atomic purchase, expiry and
  idempotency; replaying a key returns the original commit and lease.
- `CommitManager.commit_many` — atomic multi-leg purchase; any conflict rolls
  back every lease and leaves every quote open.
- `MeterStore` / `ReceiptManager` — directional bytes and connections, quota
  exhaustion, and a receipt total ready for Cashu settlement.
- `SettlementManager` / `MemoryCashu` — receipt settlement through a gateway;
  the token is hashed, never stored; settled receipts cannot be charged twice.
- `CommandCashuGateway` — delegate redemption to a wallet CLI (token/amount via
  env, JSON result).
- `cashu_fake_mint` Ansible role — test-only fake mint + wallet, deployed on
  `hermes-nvme` and verified through receipt settlement.
- `DnsReconciler` — `A`/`AAAA`, an ownership `TXT`, optional `PTR`; creates,
  updates, and deletes only owned records after a grace period.
- DNS adapters — `MemoryDns`, `JsonFileDns`, `CloudflareDns`, `DeSecDns`.
- `EndpointSelector` / `HttpProbe` — priority selection over `up` endpoints,
  health marking, and a full-path probe.
- `GroupSelector` — provider-group/VIP selection and per-provider settlement
  split.
- `IngressAgent` / `SyntheticProbe` — make-before-break tunnel reconcile and a
  public-path probe that exits non-zero when no endpoint is healthy.
- `ForwardPlan` / `render_forward` — lease → validated IPv4/IPv6 nftables DNAT
  rule for a FIPS or WireGuard target.
- `WireGuardPeer` / `render_wireguard_peer` / `render_fips_forward` — profile
  renderers for WireGuard peers and FIPS targets.
- `NftablesApplier` — write, validate, apply and remove the rendered ruleset.
- `CounterReader` — read `nft -j` counters and record per-lease ingress usage.
- `WireGuardApplier` — build/apply/remove the `wg set` peer command.
- `FipsRouteApplier` — apply/remove the IPv6 host route to a FIPS target.
- `MicroVpnAllocation` / `ShcAllocation` — allocation adapters for the two
  ingress models, both producing `ForwardPlan`s.
- `mcp-serve` — MCP stdio server exposing the control-plane actions.
- CLI — `provider-add`, `service-add`, `lease-allocate`, `lease-list`,
  `lease-release`, `lease-renew`, `quote-create`, `commit-create`,
  `meter-record`, `receipt-create`, `endpoint-add`, `endpoint-select`,
  `group-add`, `vip-add`, `group-select`, `group-settlement`, `tunnel-add`,
  `tunnel-reconcile`, `synthetic-probe`, `forward-render`, `forward-apply`,
  `counter-sync`, `wireguard-peer-render`, `wireguard-peer-apply`,
  `fips-forward-render`, `fips-route-apply`, `settle-receipt`, `mcp-serve`,
  `dns-reconcile`.

```sh
python3 -m pip install -e .

tollgate-ingress --db ingress.db init
tollgate-ingress --db ingress.db provider-add --id lab --name "Lab" --payment cashu
tollgate-ingress --db ingress.db service-add \
  --id web --provider lab --type ingress --protocol tcp \
  --public-ip 203.0.113.10 --port-start 10000 --port-end 10010 \
  --target fd00::1:8080 --dns-name home.ingress.example
tollgate-ingress --db ingress.db lease-allocate \
  --service web --payer npub1example --ttl 3600
tollgate-ingress --db ingress.db quote-create \
  --service web --price-msat 1000 --rate-msat-per-byte 2 --ttl 300
tollgate-ingress --db ingress.db commit-create \
  --quote quote-... --payer npub1example --idempotency-key order-1
tollgate-ingress --db ingress.db meter-record \
  --lease lease-... --direction egress --bytes 100
tollgate-ingress --db ingress.db receipt-create \
  --commit commit-... --lease lease-...
tollgate-ingress --db ingress.db dns-reconcile \
  --zone ingress.example --dns-file dns.json
```

### HTTP API

```sh
python3 -m pip install -e '.[api]'
TOLLGATE_INGRESS_DB=ingress.db \
TOLLGATE_INGRESS_TOKEN="$(openssl rand -hex 32)" \
TOLLGATE_INGRESS_CASHU_COMMAND=/opt/tollgate/ingress/cdk-redeem.sh \
  uvicorn --factory tollgate_ingress.api:app_factory --host 127.0.0.1 --port 8099
```

`TOLLGATE_INGRESS_TOKEN` is **required**: the API leases ports and settles
payments, so it refuses to start unauthenticated. Send
`Authorization: Bearer <token>` on every request; `/health` is the only
exempt route. `TOLLGATE_INGRESS_CASHU_COMMAND` selects the wallet adapter
(the `CommandCashuGateway` contract: token in `CASHU_TOKEN`, amount in
`CASHU_AMOUNT_MSAT`, a JSON object with `ok`/`mint`/`amount_msat`/`detail` on
stdout). Without it the in-memory test gateway is used.

The API exposes providers, services, quotes, commits (including
`/v1/commits/bulk`), leases, meters, receipts, endpoints and DNS reconciliation
under `/v1`, with explicit `404`/`409`/`410`/`400` errors. See
[`docs/CONTROL-PLANE.md`](docs/CONTROL-PLANE.md) for the route table.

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
