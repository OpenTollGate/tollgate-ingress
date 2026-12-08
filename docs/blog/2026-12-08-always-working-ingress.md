# Always-working ingress: paid ports, bonding, and DNS as a locator

*2026-12-08 — design note for the [tollgate-ingress](https://github.com/OpenTollGate/tollgate-ingress) work.*

## The problem

TollGate can sell internet access, but the ecosystem has grown three overlapping
products with three different mental models:

- L2/MAC captive portals for router access;
- `tollgate-net` Role B peers for bonding;
- Cashu/L402 packages for egress and ingress.

Each works. None expresses the object a customer actually buys when they want to
host something: **a public port leased to an authorized device, with uniqueness,
DNS, TLS, a meter, and a payment**.

## Egress is not ingress

Egress gives a device a public source address. Ingress gives the public a way
*in*. A FIPS exit, a WireGuard exit, and a bonding server are egress.
micro-vpn-ansible, SHC VPN, and a reverse proxy are ingress. Confusing them
produces bad designs: a FIPS exit cannot host content, and a bonding server
cannot publish a port.

That is why the plan treats them as profiles over one service/lease core, not as
one wire trying to do everything.

## The split: a core and profiles

[Proposal #67](https://github.com/OpenTollGate/tollgate/pull/67) splits TollGate
into a transport-independent core — identity, provider, service, endpoint,
lease, quote/commit, meter, receipt, admission, discovery — and profiles:

`l2-portal`, `upstream-peer`, `fips-exit`, `wireguard-exit`, `ingress`,
`direct-ingress`, `bonding-market`, `http-l402`.

TIP-01/02 stay as the portal profile; `tollgate-net` stays as the upstream-peer
profile. Nothing is removed.

## Port leases

[Proposal #65](https://github.com/OpenTollGate/tollgate/pull/65) adds the missing
object: public IP + protocol + port/range + target + expiry + quota + DNS/TLS +
health, unique per `(public_ip, protocol, port/range)`. The default is **shared
IP + per-forward leases**; dedicated IPs are a premium tier. That replaces
micro-vpn's fixed 1000-port blocks and generalizes SHC's per-forward model.

## DDNS is a locator, not a transport

DDNS updates the name when an address changes. It does not make a CGNAT host
reachable, and it does not repair a bond that is up but not forwarding.

- Direct public IPv4: DDNS + port forward + ACME DNS-01 is real ingress.
- Public IPv6: AAAA + firewall pinhole is real ingress, even behind CGNATv4.
- CGNAT/captive: DDNS can only point at a VPS/FIPS/SHC ingress.
- Egress: DDNS cannot make the exit's source IP stable; that needs a provider
  floating IP/VIP.

The lease database is the source of truth; DNS is a projection. A reconciler
creates, updates, and deletes records from lease lifecycle events, with an
ownership TXT so teardown survives crashes. TLS uses DNS-01 or a wildcard; PTR
only on dedicated IPs.

## Always-working ingress

The guarantee: public users reach the service whenever at least one egress
gateway and at least one ingress endpoint are healthy.

An ingress agent keeps independent tunnels to multiple ingress points in
different failure domains. The tunnels are normal client connections to public
endpoints, routed over whatever egress currently works — not pinned inside the
bond. If the bond fails, egress falls back to a direct gateway, the tunnel
reconnects, and ingress returns. Health checks probe the full path (public port
→ ingress → tunnel → home service), and DNS publishes the healthy set with a
30–60 s TTL. Direct public IPv4/IPv6 at home is the last resort.

## Multi-provider bonding

Cashu makes bonding servers interchangeable at the payment layer, but not at the
data plane: each server terminates MPTCP and reassembles its own session.
Multiple providers give failover, not cross-server aggregation.

Resilience comes from a **provider group**: floating IP/VRRP for fast failover
within a provider; anycast for cross-provider ingress, where an ASN/IP space
exists; health-checked DNS/rendezvous as the universal tier. Egress needs a
stable source IP for allowlisting, so floating IP is the reliable tier;
cross-provider anycast egress is harder because of NAT and return-path symmetry.
Leases are tied to the service/VIP, receipts carry `served_by`, and the group
settles per serving provider.

## Laptops are nodes too

The GL-MT6000 is not required for bonding. A Linux laptop with multiple
USB-C/Thunderbolt Ethernet adapters can run the same proxy-terminated MPTCP
client as the router. The fleet already has the pieces: x280 is Ubuntu 24.04
with MPTCP enabled and multiple `enx*` adapters; the MT6000 runs
OpenMPTCProuter with MPTCP subflows; `ss-local --mptcp` exists on both.

The caveat is physical: multiple adapters on the same switch or ISP are one
bottleneck, not a bond. A Thunderbolt dock may share one upstream. USB power,
suspend/resume, and Wi-Fi roaming need a reconnect supervisor. Laptops are
portable nodes, not 24/7 routers; the GL-MT6000 remains the always-on node.

The implementation is one role for both platforms:
[`ansible/roles/node_bond`](https://github.com/OpenTollGate/tollgate-ingress/tree/main/ansible/roles/node_bond).
It detects Debian vs OpenWrt, installs the toolchain, registers one MPTCP
endpoint per uplink, adds per-source policy routes, and keeps the proxy
converged. On Ubuntu it uses systemd; on OpenWrt, procd + cron. The same POSIX
supervisor runs on both. The current role exposes the bonded proxy as a local
SOCKS listener; a system-wide TUN/TPROXY steering adapter is the next step.

## Cashu everywhere, one wire not everywhere

Cashu can pay for router access, bonding legs, egress data, ingress ports, and
top-ups. The TollGate wire cannot be the one protocol for all of it; a narrow
core plus profiles can.

## Code and next steps

- Plan and checklist:
  [`docs/PLAN.md`](https://github.com/OpenTollGate/tollgate-ingress/blob/main/docs/PLAN.md)
- Protocol drafts: [#67](https://github.com/OpenTollGate/tollgate/pull/67),
  [#65](https://github.com/OpenTollGate/tollgate/pull/65),
  [#66](https://github.com/OpenTollGate/tollgate/pull/66)
- Node role:
  [`node_bond`](https://github.com/OpenTollGate/tollgate-ingress/tree/main/ansible/roles/node_bond)
- Bonding server:
  [`felixfelix-bot/tg-mptcp-server`](https://github.com/felixfelix-bot/tg-mptcp-server)
- Router bonding:
  [`felixfelix-bot/mt6000-mptcp-bonding`](https://github.com/felixfelix-bot/mt6000-mptcp-bonding),
  [`c03rad0r/mt3000-multiwan-bonding`](https://github.com/c03rad0r/mt3000-multiwan-bonding)
- FIPS egress:
  [`fr34aky/fips-exit`](https://github.com/fr34aky/fips-exit),
  [`felixfelix-bot/fips-exit-gate`](https://github.com/felixfelix-bot/fips-exit-gate)
- Ingress reference:
  [micro-vpn-ansible](https://gitworkshop.dev/npub148alhgz53wvh3wgtj8fxpdz47fesn78eft2dsmq8xa68eq5uewks0nh5r8/relay.ngit.dev/micro-vpn-ansible),
  [`Amperstrand/conwrt`](https://github.com/Amperstrand/conwrt)
- Cashu toolkit:
  [`Amperstrand/shc-toolkit`](https://github.com/Amperstrand/shc-toolkit)
- Protocol implementations:
  [`OpenTollGate/tollgate-module-basic-go`](https://github.com/OpenTollGate/tollgate-module-basic-go),
  [`OpenTollGate/tollgate-rs`](https://github.com/OpenTollGate/tollgate-rs)

Next: land the control plane and DNS reconciler, implement the FIPS ingress
profile without touching FIPS core, add the ConWrt `port_forward`/`paid_ingress`
presets, and verify the bond on x280 and the MT6000 before quoting any
throughput multiplier.
