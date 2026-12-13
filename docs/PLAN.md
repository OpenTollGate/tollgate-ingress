# TollGate protocol split + ingress/control-plane + Cashu — plan and checklist

**Date:** 2026-12-08  
**Status:** implementation started 2026-12-08. `node_bond` is merged to
`OpenTollGate/tollgate-ingress`; the control plane, DNS reconciler,
FIPS/WireGuard ingress and Cashu entitlement are pending.

## Objective

Make one coherent protocol/product model cover:

1. Router internet access (L2/MAC portal).
2. Paid multi-WAN bonding (Role B upstream peer, per-leg, Cashu).
3. Paid egress (FIPS exit / WireGuard exit; packages; Cashu).
4. Public ingress (public IP/port → FIPS/WireGuard client; port lease; meter; Cashu).
5. Peering/market (quotes, atomic multi-leg, receipts, settlement).
6. Resilient fallback from a non-aggregating or unreachable bond to direct internet
   gateways, automatically.
7. Always-working ingress: independent tunnels to multiple ingress points, carried
   over whatever egress works, with DDNS as the name.

The protocol should be a **narrow common service/lease/quote/meter core with transport
profiles**, not one wire pretending to be all transports. Cashu can be the common
payment/entitlement layer; the TollGate wire cannot be the one protocol for everything.

## Decisions (2026-12-08)

- **Ingress default:** shared public IP + **per-forward leases** (dynamic allocation,
  uniqueness per `(public_ip, protocol, port/range)`). **Dedicated IP** is a premium
  tier, not the default. Rationale: flexible ports, no fixed 1000-port blocks, no
  per-customer IP cost at the base tier.
- **Control-plane repo:** `OpenTollGate/tollgate-ingress` (dedicated repo; does not
  exist yet — `c03rad0r` is org admin; create on implementation). ConWrt consumes it
  for router-side provisioning; the control plane does not live in ConWrt.
- **micro-vpn-ansible latest:** the `npub148alhgz…` ngit repo resolves to the same
  refs already analysed (`cb970c5` master, `ee1c017` payment branch); no newer code.
- **Paid bonding is provider-agnostic:** any bonding server that speaks the common
  paid service/lease protocol can be used. The client discovers several, quotes,
  commits, and fails over.
- **Bonding vs gateways:** if the bond is down, degraded to one subflow, or the
  server is not actually forwarding, the client must fall back to a direct internet
  gateway automatically, and return to the bond when it is healthy.
- **Always-working ingress:** an ingress agent keeps independent tunnels to
  multiple ingress points; the tunnels follow the egress policy, not the bond;
  DDNS is only the name that points at the healthy ingress.
- **Shared layer:** a provider group with health/selection; floating IP/VRRP for
  egress HA, anycast optional for ingress, DNS/rendezvous as the universal tier.

## Implementation status (2026-12-08)

- `OpenTollGate/tollgate-ingress` created (public, default `main`).
- [PR #1](https://github.com/OpenTollGate/tollgate-ingress/pull/1) merged as
  `ca70019`: cross-platform `node_bond` role, POSIX supervisor, Ubuntu/OpenWrt
  adapters, contract tests, CI, `docs/PLAN.md`, and the blog post.
- [PR #62](https://github.com/OpenTollGate/tollgate/pull/62) merged as
  `63ec91f`: the post is linked from the TollGate "Additional reading" index.
- Blog:
  [Always-working ingress](https://github.com/OpenTollGate/tollgate-ingress/blob/main/docs/blog/2026-12-08-always-working-ingress.md).
- `OpenTollGate/tollgate/main` was restored by reverting the unilateral merges
  (#64). The proposals are draft PRs #67 (core), #65 (ingress) and #66
  (locator) for maintainer review; no protocol changes are on main.
- Control-plane core: SQLite lease store, allocator, DNS reconciler,
  quote/commit, atomic multi-leg commit, directional meters, receipts, Cashu
  settlement boundary, CLI, HTTP API, Cloudflare/deSEC adapters, endpoint
  health/selection, provider groups/VIPs, ingress agent/synthetic probe,
  nftables forward renderer (IPv4/IPv6), nftables applier, nftables counter
  export, WireGuard/FIPS profile renderers, WireGuard peer applier, MCP stdio
  server, a probe systemd timer/alert wrapper, the FIPS route applier,
  MicroVpn/Shc allocation adapters, a Cashu command gateway, a test-only fake
  mint/wallet deployment, a pinned Python 3.12 native Cashu wallet container,
  a public-ingress dogfood on `hermes-nvme`, and a real two-subflow
  `node_bond` measurement against the OMR server; 120 tests (+1 privileged nft
  skip, +1 docker-gated wallet skip) in `src/tollgate_ingress` and `tests/`;
  documented in `docs/CONTROL-PLANE.md`, `docs/INGRESS-AGENT.md`,
  `docs/DATAPLANE.md`, `docs/PROFILES.md`, `docs/ADAPTERS.md`,
  `docs/CASHU.md`, `docs/OMR-TOKEN-ROTATION.md`, `docs/MCP.md` and
  `docs/VERIFICATION.md`.
- `node_bond` TUN/TPROXY mode: `ss-redir`, nftables output redirect, forwarded
  TPROXY, fwmark/local route, server/local-subnet exclusions, and
  `nft -c` validation; documented in `docs/NODE-BOND.md`.
- Verified on x280 (Ubuntu 24.04, MPTCP on): two endpoints and per-source rules,
  main default unchanged, teardown clean. MT6000: supervisor syntax and
  read-only status.
- ConWrt `port-forward` PR #1058 merged as `69e03e77` on `master`;
  `paid-ingress` + AAAA DDNS PR #1059 open.
- Real `node_bond` measurement on cobrador -> OMR `167.235.218.44:65101`:
  two MPTCP subflows established (token `ba3a51e9`), 20 MB proxied transfer
  8.76 MB/s vs 6.52 MB/s direct. The paths share the house upstream, so this is
  not a 2x aggregation proof.
- `tg-mptcp-server` `tollgate_provider` role merged (`afefb0a`); E2-R passed
  and the billing-ready default merged (`d115dce`).
- ConWrt paid-ingress merged via #1122; token-auth follow-up #1207 merged
  (`882f18a`).
- OMR Shadowsocks libev 65101 key rotated after an accidental print; MT6000
  uses shadowsocks-rust 65280 and stayed up.
- Not yet applied to the fleet with a real paid server; FIPS/WireGuard ingress,
  a funded Cashu mint with a NUT-03 swap call, and billing are still pending.
  The E2-R two-independent-uplink bench is still pending (x280 asleep).

## Current models (what exists)

- **L2/MAC portal** — `tollgate-module-basic-go`, `ndsctl`, `:2121`; time/data
  packages; router internet access.
- **Role B upstream peer** — `tollgate-rs` `tollgate-net`, port `4747`; pubkey,
  directional per-peer byte counters, rate/access, Cashu; peering/bonding.
- **L402/Cashu packages** — micro-vpn-ansible, `fips-exit-gate`, `nostr-vpn`
  exit marketplace; HTTP 402/macaroon/package purchase.
- **Paid multi-WAN plan** — `ho-work/docs/plans/mptcp-tollgate-paid-bonding-prompt.md`;
  Role B, PR-3 `tg-mptcp-server`; PR-2 `tollgate-module-basic-go`; E2-R gate;
  no billing until green.
- **FIPS egress** — `fr34aky/fips-exit`, `felixfelix-bot/fips-exit`, `fips-exit-gate`;
  paid egress packages; no public ingress.
- **Ingress products** — micro-vpn-ansible (fixed 1000-port ranges; Cashu/L402
  config paywall); SHC VPN (dedicated IPv4; per-forward; API/MCP; FIPS mesh access).

## Where the protocol is over-specified

| Over-specified | Why it hurts | Move to |
|---|---|---|
| L2/MAC/`ndsctl` in the core | A public VPS has no L2/MAC; the paid multi-WAN plan rejects extending `:2121` for a bonding server | `l2-portal` profile |
| IP address as payer identity | A multi-address bond is several addresses; plain-IP identity is a defect for it | Core pubkey/FIPS/WireGuard identity, MAC/IP aliases |
| Port numbers as protocol constants (`:2121`, `:4747`) | Deployment choices, not semantics | Profile/transport config |
| nftables map syntax / `from_payer_weight` defaults | `update @map` is `EOPNOTSUPP`; maps are mechanism; the weight default has a trap | Core directional per-service/per-leg counters; gateway uses named counters/quotas |
| “TollGate does not influence routing” | Wrong for MPTCP bonding, which needs per-leg price/rate/attribution and leg selection | Core routing intent or a separate routing orchestrator |
| Price/budget outside the channel as a complete design | No quote → commit → lease handshake for ports/services; no atomic multi-leg | Core quote/commit/lease; price may stay outside the channel |
| Two peer models with no reconciliation | Cashu/HTTP `:2121` and `tollgate-net` differ in identity/wire/pricing/settlement | One entitlement/meter core; both are profiles |
| Per-peer session state as the only state | Restart is not a blip; unknown peers are silently dropped; no leases/top-ups/receipts | Core durable sessions/leases, errors, receipts |

## Where it is under-specified

- **Service catalog** — egress data, ingress port, bonding leg, router access.
- **Port/ingress lease** — public IP/port/protocol, target FIPS/WireGuard device,
  uniqueness, expiry, DNS/reverse DNS, TLS/ACME, health check.
- **Quotes/commitment** — price/rate/package, availability, quote expiry, atomic
  purchase, rollback, top-up.
- **Per-service/per-leg metering** — ingress vs egress, per port, per subflow/leg,
  post-conntrack, retransmit accounting, durable journaling, receipts.
- **Atomic multi-leg purchase** — several upstream legs, leg attribution, rollover.
- **MPTCP participation** — per-upstream bytes while the kernel migrates bytes;
  the reference says TollGate does not influence routing.
- **Identity proof** — pubkey + transport binding (FIPS/npub, WireGuard, mTLS);
  MAC/IP aliases; multi-address; per-leg.
- **Durability/errors** — restart, lease expiry, exhausted budget, top-up,
  unknown-peer error, replay/idempotency.
- **Discovery/advertising** — capability/service/endpoint/price/package/port-range
  tags; versioned; extension path; the advert parser’s `switch tag[0]` with no
  default is fragile.
- **Abuse/AUP/privacy** — source filtering, rate limits, DDoS, exit-host/LAN
  isolation, logging posture.
- **Settlement** — refunds, receipts, leg-attributed settlement, mint trust,
  Cashu replay/double-spend, offline top-up.

## Proposed shape

### Common core messages

- **Identity** — canonical payer/service identity (pubkey/FIPS npub/WireGuard),
  proof/binding, aliases.
- **Provider** — operator identity/attestation, jurisdiction, endpoints,
  services, payment methods, reputation.
- **Service** — `{egress | ingress | bonding | portal}`, provider, endpoints,
  target, protocol/port, DNS/TLS, health, AUP.
- **Endpoint** — `{ingress_id, public_ip, path, health, priority}`; a service may
  have several; DNS publishes the healthy subset.
- **Lease** — `{public_ip, protocol, port|range, target, expiry, quota,
  unique_constraint, dns}`.
- **DNS** — `{mode, provider, zone, name, ttl, acme, reverse}`; a projection of
  the lease, never the source of truth.
- **Quote** — `{service, price/rate, package, availability, expiry}`.
- **Commit** — atomic purchase of one or more services/legs; rollback; idempotency.
- **Meter** — directional per-service/per-leg/per-port counters; aggregation
  state (bonded/degraded/single); durable; post-conntrack; receipts.
- **Receipt** — leg-attributed; settlement; refund; replay-safe.
- **Admission** — access, rate, top-up, exhausted, unknown-peer error.
- **Discovery** — versioned capability advert (egress/ingress/bonding, endpoint,
  price, packages, port ranges).
- **Error** — explicit.

### Profiles

- `l2-portal` — MAC/`ndsctl`/`:2121`.
- `upstream-peer` — pubkey/`4747`, per-leg counters, rate, routing intent, bond.
- `fips-exit` — FIPS source identity, packages, paid egress.
- `wireguard-exit` — WireGuard/AmneziaWG exit, packages.
- `ingress` — public port lease → FIPS/WireGuard target, meter, DNS/TLS, health.
- `direct-ingress` — public IPv4/IPv6 at home + DDNS + port forward; no VPS.
- `bonding-market` — provider discovery/selection over the `upstream-peer` profile.
- `http-l402` — config/package purchase.

## Locator layer — DDNS, direct ingress, multi-ingress failover

### Principle

DNS is a **locator**, not a transport. It answers “which address should the client
connect to?”; it does not make a CGNAT host reachable or repair a sick bond. The
**lease/endpoint database is the source of truth; DNS is a projection of it.**

### Where DDNS fits

| Home connectivity | DDNS role |
|---|---|
| Public dynamic IPv4 | Primary ingress: DDNS A + port forward + ACME DNS-01 |
| Public IPv6 (even behind CGNATv4) | Primary ingress: AAAA + firewall pinhole |
| CGNAT / captive portal (current fleet paths) | Locator only for a VPS/FIPS/SHC ingress |
| VPS bond | Locator for “the ingress address moved”; health failover needs a second endpoint |
| FIPS exit | Largely redundant: FIPS identity is the npub and discovery is the Nostr advert |

For **egress**, DDNS is not the mechanism: the client’s source address is the
exit’s, and exit discovery is pubkey/Nostr-based. DDNS is only for legacy
HTTP/SOCKS clients that need a hostname.

### Failure-domain rule

A fallback only helps if it is in a **different failure domain**. If home reaches
the world only through the bond VPS, DDNS pointing at a second VPS does not help.
The fallback set must include at least one of:

- a direct public IPv4/IPv6 path at home;
- a second ingress provider reached by an independent tunnel;
- a direct internet gateway that bypasses the bond.

### Endpoint set and DNS projection

```text
service → lease → endpoints[
  {ingress_id, public_ip, path: direct|bond|fips|shc, health, priority}
]
```

- Publish healthy endpoints (priority/weighted), or a CNAME to a
  control-plane-managed name.
- Health checks run from the control plane and from the client; one monitor’s
  view is not enough.
- TTL 30–60 s for failover names, 300 s for stable names. DNS failover is
  1–5 minutes with caches; do not promise instant.

### Lease lifecycle → DNS/ACME/PTR

| Lease event | DNS action |
|---|---|
| `quote` | optional name hold; no records |
| `commit` | create A/AAAA/CNAME, ownership TXT (`_lease.<name>` = lease_id + controller), request cert via DNS-01 |
| `renew` / endpoint change | update record/TTL if the endpoint moved |
| `expire` / `revoke` | delete A/AAAA/CNAME, TXT, PTR; stop cert renewal |

- **Reconciler/GC:** compare desired leases to the zone; delete only records
  tagged with our ownership TXT and older than a grace period. Teardown must
  survive crashes, lost API calls, and half-finished commits.
- **Provider adapter:** `ensure_record`, `delete_record`, `get_record`,
  `supports(ptr, acme_dns01)`, per-zone scoped credentials. One adapter serves
  DNS and ACME DNS-01.
- **PTR/reverse DNS:** only on dedicated IPs; never promise per-customer PTR on a
  shared IP.
- **TLS:** DNS-01 avoids the “IP changed, HTTP-01 broke” trap; wildcard
  `*.ingress.<zone>` cuts issuance volume. BYO names use CNAME delegation of
  `_acme-challenge`.
- **Credentials:** DNS tokens can hijack a zone; scope per zone, never return them
  in the lease/API, and never accept customer provider credentials without
  explicit delegation.

## Always-working ingress

### Goal and guarantee

Public users must reach the service whenever **at least one egress gateway** and
**at least one ingress endpoint** are healthy. The guarantee is explicit; when
there is no working gateway or no healthy ingress, alert instead of pretending.

### Architecture

```text
home service
  ├─ ingress agent ── tunnel A ──► ingress A (provider 1) ── public name/VIP
  │                └─ tunnel B ──► ingress B (provider 2) ── public name
  └─ direct public IPv4/IPv6 (if available) ──► AAAA/A
```

### Ingress agent

- Maintains **N independent tunnels** (WireGuard, FIPS, SSH -R, FRP) to N ingress
  points; active/standby or active/active for HTTP.
- **Make-before-break:** bring the standby up and verify it before tearing down
  the primary; hysteresis to stop flapping.
- **Full-path health:** probe public port → ingress → tunnel → home service, not
  just “ingress host is up.”
- **Tunnels ride the egress policy:** a tunnel is a normal client connection to a
  public endpoint, routed via whatever gateway currently works. Do not pin it
  inside the bond. A bond failure then triggers the egress fallback, the tunnel
  reconnects over the fallback gateway, and ingress returns.
- **Independent failure domains:** ingress A and B must differ by provider,
  region and upstream; otherwise they fail together. Direct public IPv4/IPv6 at
  home is the strongest independent last resort.
- **Egress and ingress are separate policy domains:** egress selects the bond or
  gateway; ingress publishes a healthy endpoint set. They share physical WANs but
  not a single default route or a single tunnel.

### Control plane and DNS

- Health checks from the control plane and at least one external vantage; one
  monitor’s view is not enough.
- Publish the healthy set as A/AAAA/CNAME with TTL 30–60 s; optional VIP/anycast
  for faster failover within a provider.
- TLS via DNS-01 or a wildcard cert; never tie the certificate to one ingress IP.
- PTR only on dedicated IPs.

### Failure behaviour

| Failure | Result |
|---|---|
| Bond down / not aggregating | egress falls back; ingress tunnel reconnects over the fallback gateway |
| Ingress A down | health removes A; DNS publishes B; agent promotes B |
| Ingress A address changes | DDNS updates the name; agent reconnects |
| All third-party ingress down | direct public IPv4/IPv6 last resort |
| Home has no public IP and all ingress down | alert; cannot serve ingress |
| TLS/ACME | DNS-01/wildcard survives IP changes |

### Verification

- Kill the bond: public name still serves through the fallback egress.
- Kill ingress A: public name serves through B within the TTL.
- Change an ingress IP: DDNS updates; tunnel reconnects.
- Remove all third-party ingress: direct IPv6 path serves.
- No healthy ingress: synthetic probe alerts.

## Laptop-native bonding and cross-platform nodes

The GL-MT6000 is not required for bonding. A Linux laptop with multiple
USB-C/Thunderbolt Ethernet adapters can run the same proxy-terminated MPTCP
client as the router, provided:

- kernel MPTCP is enabled (`net.mptcp.enabled=1`);
- `iproute2` supports `ip mptcp` (`ip-full` on OpenWrt);
- `ss-local --mptcp` (shadowsocks-libev) or an equivalent MPTCP-capable proxy;
- each adapter has a genuinely independent upstream (different gateway/ISP);
- a `tg-mptcp-server` or OpenMPTCProuter/OMR server is reachable.

x280 is already Ubuntu 24.04 with MPTCP on, multiple `enx*` adapters, and
`ss-local --mptcp`; the MT6000 runs OpenMPTCProuter with MPTCP subflows.

What works:

- laptop Wi-Fi + USB-C Ethernet + USB LTE as multiple subflows;
- per-source policy routing so each subflow leaves the right adapter;
- `backup` marking for weak or metered links;
- the same supervisor on Ubuntu and OpenWrt.

What does not:

- multiple adapters on the same switch/ISP — same bottleneck, no resilience;
- Thunderbolt docks that share one upstream;
- suspend/resume and Wi-Fi roaming without a reconnect supervisor;
- laptops as 24/7 routers (power/thermal/sleep); the GL-MT6000 remains the
  always-on node.

Planned `node_bond` role in `OpenTollGate/tollgate-ingress`:

- `tasks/main.yml` detects Debian vs OpenWrt;
- `tasks/debian.yml`: apt, sysctl, systemd service/timer;
- `tasks/openwrt.yml`: apk/opkg, procd init, cron;
- shared `node-bond-supervisor.sh` discovers uplinks, adds MPTCP endpoints and
  per-source policy routes, sets limits, restarts the proxy when the endpoint
  set changes, and supports `status`/`teardown`;
- `ss-local --mptcp` for `socks` mode and `ss-redir --mptcp` plus nftables for
  `tproxy` mode on both platforms;
- `socks` exposes `127.0.0.1:1080`; `tproxy` redirects TCP output and forwarded
  TCP, excluding the server IP and local subnets;
- secrets only in a root-only config rendered from Ansible Vault/extra vars.

## Reproducible delivery: Ansible and default branches

Every change is an Ansible role/playbook or a checked-in config template. No
manual `ip`/`uci` state is the source of truth; the supervisor reconciles live
state to the checked-in intent.

- **Ubuntu nodes:** `hermes-orchestration` (`master`) and the shared
  `tollgate-ingress` role.
- **OpenWrt routers:** `hermes-fleet` (`main`), `e750-repair` (`main`),
  `c03rad0r/mt3000-multiwan-bonding` (`main`).
- **Control plane / node agent:** `OpenTollGate/tollgate-ingress` (`main`).
- **Server:** `felixfelix-bot/tg-mptcp-server` (`main`).
- **Protocol/blog:** `OpenTollGate/tollgate` (`main`).
- **Router provisioning:** `Amperstrand/conwrt` (`master`).
- Changes land via PR and merge to the default branch; each PR states the
  hardware/mock verification and the rollback path.
- Credentials never enter git: Ansible Vault, `--extra-vars`, or a root-only
  file; CI checks for secret patterns.

## Repositories and default branches

| Repo | Default | Purpose |
|---|---|---|
| `OpenTollGate/tollgate-ingress` | `main` | control plane, `node_bond`, DNS/lease/meter |
| `OpenTollGate/tollgate` | `main` | protocol proposals #67/#65/#66 (drafts), blog |
| `hermes-orchestration` | `master` | x280 Ubuntu roles |
| `hermes-fleet` | `main` | MT6000 OpenWrt roles |
| `e750-repair` | `main` | E750 upstream supervisor |
| `c03rad0r/mt3000-multiwan-bonding` | `main` | OpenWrt bonding lab/status |
| `felixfelix-bot/tg-mptcp-server` | `main` | MPTCP/Shadowsocks server |
| `Amperstrand/conwrt` | `master` | router provisioning presets |
| micro-vpn-ansible | `master` | reference ingress |

## Multi-provider paid bonding and bond-vs-gateway fallback

### Provider-agnostic market

Cashu makes the bonding server interchangeable at the payment/entitlement layer:
any server that implements the common `bonding` service + quote/commit + per-leg
meter can be used. The client keeps a provider registry:

- discovery: Nostr adverts filtered by `service=bonding`, plus a curated allowlist;
- health: measured from the client and an independent vantage;
- selection: price, measured throughput/latency, capacity, jurisdiction,
  reputation/attestation, payment method;
- quotes: keep at least one warm standby quote;
- settlement: Cashu packages for trial/one-off; channels for steady state.

**Constraint and shared layer:** multiple bonding servers give
**redundancy/failover**, not cross-server aggregation. Each server terminates
MPTCP and reassembles its own proxy session; subflows split across different
servers do not recombine. Cross-provider resilience therefore needs a **provider
group**:

| Tier | Mechanism | Failover | Continuity | Scope |
|---|---|---|---|---|
| 1 | Floating IP / VRRP | seconds | new flows; existing flows drop unless state is replicated | one provider/region |
| 2 | Anycast /32 + BGP | seconds–minutes | new flows; a flow may move instance | needs ASN/IP space/cooperative |
| 3 | Health-checked DNS / rendezvous + client reconnect | TTL-bound (30–60 s; 1–5 min real) | reconnect | any providers |

- **Egress** needs a stable source IP for allowlisting: floating IP/VRRP is the
  reliable tier; cross-provider anycast egress is harder because of NAT and
  return-path symmetry.
- **Ingress** is naturally anycast-friendly: users connect to a VIP and the
  network picks a healthy ingress.
- The lease/entitlement is tied to the **service name/VIP**, not a server; each
  serving provider reports bytes and receipts carry `served_by`; the group needs
  a settlement split so a failover does not double-charge or invalidate a package.
- **First version:** DNS/rendezvous + per-provider floating IP; anycast is the
  next tier.

**Privacy:** a paid bond server sees the traffic it carries. Selection must
surface jurisdiction, operator identity/attestation, and AUP; do not treat
“cheapest” as “best.”

### When is the bond actually working?

Do not trust “tunnel up.” Prove aggregation:

- ≥2 subflows with non-zero byte deltas over a window;
- server-side reassembly confirmation (subflow count/heartbeat through the bond);
- end-to-end probe through the bond, not just a tunnel ping;
- throughput, loss and latency within bounds;
- `bond-health.json` `bonded`/`available` plus per-WAN `endpoint`/counters.

If the server is reachable but only one subflow is active, it is **degraded to
single path**, not bonded.

### Fallback ladder (automatic, hysteretic)

1. Bonded MPTCP via provider A (multi-leg).
2. Single-path via provider A (still paid, but not multi-leg).
3. Bonded/single via provider B.
4. Direct internet gateway egress (StarGate/EnterSSID/E750/other), no bond.
5. Local-only + alert.

- Switch back only after N healthy ticks **and** aggregation proof.
- Policy-route by destination/service so management, ingress tunnels and the
  control plane stay reachable during a switch.
- Billing follows carried legs: do not charge multi-leg when only one leg is
  active; do not charge a bond the client has bypassed.

### Gateway fallback is already partly built

The fleet already has interface-level fallback: the x280 egress supervisor picks
any working interface; the MT6000 WAN policy manages StarGate/EnterSSID/E750.
The missing piece is **bond-aware** fallback: detect “bond server up but not
aggregating / not forwarding” and route around it to the best direct gateway.

## Draft PR plan

### 1. `OpenTollGate/tollgate` — protocol split (docs/spec, draft)

Proposed draft PR title: **“Protocol: common service/lease/quote/meter core + transport
profiles (ingress, egress, bonding, portal)”**

Contents:
- Problem statement: the over/under-specification table.
- Core messages and profiles.
- Identity proof and multi-address/per-leg.
- Port/ingress lease, quote/commit, atomic multi-leg.
- Metering semantics (directional, per-service/per-leg, durable, receipts).
- Routing intent for MPTCP vs separate orchestrator.
- Discovery/versioning, abuse/AUP, settlement.
- Migration/compatibility: keep existing L2 and `tollgate-net` as profiles.
- Links to the paid multi-WAN open items and the FIPS ingress proposal.

Possible smaller draft PRs if the spec repo prefers one topic per PR:
- **A.** Common core + profiles (the split).
- **B.** Service catalog + port lease + quote/commit.
- **C.** Metering, leg attribution, durability, receipts.
- **D.** Discovery/versioning + abuse/AUP + settlement.

### 2. `fips-exit-gate` — ingress service (draft PR, code + tests)

- New ingress service type: public IP/port → authorized FIPS client/address/port.
- Port lease/allocation; uniqueness; expiry; range support.
- Per-service ingress/egress counters; packages/quota; Cashu/L402; portal.
- DNS/reverse DNS/TLS/ACME; health checks.
- Abuse controls: source filtering, rate limits, DDoS, exit-host/LAN isolation.
- No FIPS core change.
- Tests: unit, nftables shape, agent/backend, E2E with a test FIPS client.
- Docs: operator, customer, API.

### 3. SHC VPN — Cashu/L402 (draft PR; needs repo access)

- Add Cashu/L402 as an alternate payment/entitlement for VPN subscriptions/port
  forwards; reuse the micro-vpn Cashu mint/L402 pattern and `shc-toolkit/tollgate`.
- Verify whether SHC VPN already has Cashu; if so, document and skip.
- The SHC VPN backend repo is not public; access required.

### 4. micro-vpn-ansible — latest branch diff (read-only)

- Clone/diff `deployment-new-version-with-payment` (Dhananjay’s branch) vs master.
- Identify new payment/port features; compare with SHC; decide whether any are worth
  upstreaming.
- Master model: WireGuard, `/30` per client, deterministic 1000-port ranges,
  Cashu/L402 config paywall, Cashu mint, Redis, nginx L402, 253 clients max.

### 5. `tg-mptcp-server` / paid multi-WAN

- Keep as the bonding server profile: Role B, `tollgate-net`, port 4747, per-peer
  bytes/rate, Cashu; PR-3 in the paid plan; E2-R gate; no billing until green.
- Not an ingress/port product; no FIPS; no port allocation.

### 6. `OpenTollGate/tollgate-ingress` — dedicated control plane (new repo)

Create the repo (org admin confirmed; does not exist yet) and build:

- common core from #67: identity, provider, service, endpoint, lease,
  quote/commit, meter, receipt, admission, discovery;
- port allocation DB with `(public_ip, protocol, port/range)` uniqueness;
  shared-IP per-forward default, dedicated-IP tier;
- DNS adapter + reconciler (ownership TXT, TTL, ACME DNS-01, PTR on dedicated);
- Cashu/L402 entitlement and packages; per-service/per-leg metering;
- API/MCP; health checks; abuse/AUP policy;
- data-plane adapters: FIPS ingress, WireGuard ingress, reverse proxy,
  MPTCP/Shadowsocks bond (`tg-mptcp-server`) as the outbound profile;
- bonding-provider registry + selection + failover to direct gateways.

### 7. `Amperstrand/conwrt` — router-side provisioning (draft PRs)

- `port_forward` use case + parity goldens (there is no general inbound
  port-forward preset in `scripts/use_cases/` today).
- Extend `ddns.py` with AAAA/IPv6, TTL, and direct-ingress mode.
- Add a `paid_ingress` preset that installs the `tollgate-ingress` agent and wires
  UCI (lease heartbeat, port forward, DDNS, Cashu client).
- Align `crates/conwrt-agent-proto/src/leases.rs` semantics (exclusive/shared,
  heartbeat expiry, owner-restricted release) with the control-plane lease;
  document the mapping, do not duplicate the wire.
- ConWrt remains the provisioning/health layer; the control plane stays in
  `tollgate-ingress`.

### 8. Protocol follow-ups (#67/#65/#66)

- #67: add `Provider`, `Endpoint`, `DNS` to the core; add the direct-ingress and
  bonding-market profiles.
- #65: add endpoint sets, DNS projection/reconciler lifecycle, TTL/failover,
  ACME DNS-01, PTR-on-dedicated-only.
- #66: locator, endpoint sets, provider groups/VIPs, and the multi-provider
  shared layer.
- Keep all docs-only; maintainers decide whether they become TIPs.

## Protocol proposals (draft; not on main)

- [#67](https://github.com/OpenTollGate/tollgate/pull/67) — **Proposal: common
  service/lease/quote/meter core + transport profiles**.
- [#65](https://github.com/OpenTollGate/tollgate/pull/65) — **Proposal: public
  ingress service and port lease**.
- [#66](https://github.com/OpenTollGate/tollgate/pull/66) — **Proposal: locator,
  endpoint sets, and provider groups**.
- The previous merges #60/#61/#63 were reverted in #64. The protocol repo main
  is unchanged and these drafts are for maintainer review.

## micro-vpn-ansible branch diff (2026-12-08)

- `master` = `cb970c5`; `deployment-new-version-with-payment` = `ee1c017`.
- 151 files, +14,044/−2,474. The branch is a large unmerged deployment/payment
  branch, not a small payment-only patch.
- It adds `roles/cdk-mint` (CDK mintd), changes `nginx-l402-baremetal`,
  `config-api`, `payment-infrastructure`, adds tests, local inventory, SSH/deployment
  plans, and changes `group_vars` (10 clients, `vps_public_port_start: 1000`).
- **Port forwarding:** master uses iptables range DNAT
  (`--dport ${START}:${END}`); the branch replaces it with **per-port loops**
  (`for port in $(seq ...)`) for TCP and UDP, both DNAT and INPUT. This fixes a
  range-forwarding issue but creates ~4,000 rules per client (2 DNAT + 2 INPUT per port × 1000;
  up to ~1M for 253 clients). It is still the fixed 1000-port-range model; no dynamic per-port
  lease, reverse DNS, health, dedicated IP, or per-service meter.
- The Cashu/L402 config paywall remains; the branch moves the mint to CDK and
  improves the payment/deployment path. That is the feature worth comparing with
  SHC; the per-port loop is not a long-term allocation model.
- The branch is not merged to `master`; it should be reviewed/merged or the
  payment and port-forwarding fixes extracted.

## Checklist

### Done

- [x] Plan, decisions, repo access, spec layout, and the micro-vpn diff.
- [x] Reverted the unilateral protocol merges (#64); proposals restored as
      drafts #67/#65/#66. No protocol changes are on main.
- [x] `tollgate-ingress` repo, `node_bond` role, supervisor, and tests.
- [x] x280 supervisor validation; MT6000 syntax and read-only status.
- [x] Laptop/cross-platform docs, teardown, and contract suite.
- [x] Blog, TollGate index link, and live `tollgate-thoughts` note.
- [x] Control-plane lease/DNS core: store, allocator, DNS reconciler, CLI.
- [x] Quote/commit, directional meters, and receipts.
- [x] HTTP API over the store (providers, services, quotes, commits, leases,
      meters, receipts, DNS).
- [x] Real DNS adapters: Cloudflare and deSEC, with ownership markers.
- [x] Endpoint health, probing and priority selection.
- [x] Atomic multi-leg commit with per-lease quote attribution.
- [x] Cashu settlement boundary: receipt → gateway → payment record; token
      hashed, duplicate settlement refused.
- [x] TUN/TPROXY steering for laptops; TCP output and forwarded TCP.
- [x] Provider-group/VIP selection and per-provider settlement split.
- [x] Ingress agent with make-before-break tunnel reconcile and a synthetic
      public-path probe.
- [x] Data-plane renderer: lease → validated nftables DNAT rule for a FIPS or
      WireGuard target, IPv4 and IPv6.
- [x] WireGuard peer and FIPS target profile renderers.
- [x] MCP stdio server over the control-plane actions.
- [x] nftables applier: write, `nft -c` validate, replace the table, remove.
- [x] nftables counter export: sum per-lease ingress **and egress**
      bytes/packets into the meter.
- [x] WireGuard peer applier: `wg set` apply/remove, dry-run by default.
- [x] Synthetic probe systemd timer and optional alert command.
- [x] Container-level verification: real `nft -c/-f`, ingress/egress counters,
      real `wg set`/remove, and real FIPS route add/remove.
- [x] FIPS route applier: `ip -6 route replace/del` to `fd00::/8`, dry-run by
      default.
- [x] MicroVpn/Shc allocation adapters; flagged the 64-client port-space limit.
- [x] Cashu command gateway (wallet CLI via env + JSON); native NUT-03 client
      remains blocked on a mint endpoint and buildable library.
- [x] Test-only fake Cashu mint + wallet deployed on `hermes-nvme`; end-to-end
      receipt settlement verified.
- [x] Native Cashu wallet container (`python:3.12`, `cashu==0.16.5`) built,
      deployed on `hermes-nvme`, mint-pinned, and used for a settled receipt.
- [x] Public ingress dogfood on `hermes-nvme`: external HTTP 200, ingress/egress
      counters, full cleanup.
- [x] OMR admin JWT rotated; router token updated; tunnel stayed up.
- [x] Checklist converted to this live tracker.

### Next (unblocked, in order)

- [x] **P1** Test-funded Cashu mint + native NUT-03 swap: Nutshell 0.22.1 with
      FakeWallet on `hermes-nvme`; 1000 sat minted, 997 sat swapped, replay
      rejected; control-plane receipt 500 sat settled.
- [ ] **P1** Real Lightning-funded mint (replace FakeWallet with LND/CLN and
      add TLS/public URL); the NUT-03 gateway does not change.
- [ ] **P1** L402 packages/top-ups.
- [x] **P1** Real `node_bond` measurement against the OMR server: two subflows,
      MPTCP token, 20 MB transfer, cleanup.
- [x] **P1** E2-R two-independent-uplink bench on x280: Wi-Fi
      `80.187.120.102` + USB LTE `9.246.43.229`; `ip mptcp monitor` showed
      `SF_ESTABLISHED` on `192.168.1.250`, `ss -Mti` showed `tcp-ulp-mptcp`
      on both sockets, the OMR server saw both public IPs, and a 50 MB
      download returned HTTP 200 at 8.25 MB/s. Cleanup restored limits/routes/
      ACL.
- [x] **P2** ConWrt `port-forward` use case + ops/registry tests (PR #1058).
- [x] **P2** ConWrt `port-forward` merged as `69e03e77`.
- [ ] **P2** ConWrt `port-forward` hardware apply.
- [x] **P2** ConWrt `ddns.py` AAAA/IPv6 and direct/non-default WAN interface
      (`ip_version`, `ip_network`). DNS TTL is provider-side; ddns-scripts does
      not manage it.
- [x] **P2** ConWrt `paid-ingress` preset: port forward + DDNS + procd lease
      agent polling `GET /v1/leases/{id}`, fail-open on fetch errors.
- [x] **P2** ConWrt `paid-ingress` hardware apply on the MT6000 with a live
      LAN control plane: `src=vpn` DNAT returned HTTP 200 via the OMR tunnel;
      lease revoke removed the redirect and nft rule. Fixed the agent's
      hardcoded `wan` zone; PR #1059 updated.
- [ ] **P2** ConWrt `port-forward` hardware apply (the paid-ingress apply covers
      the DNAT path).
- [x] **P2** OMR Shadowsocks 65101 key rotated after accidental exposure;
      configs mode 0600; router unaffected.
- [x] **P2** OMR admin API key rotated; new key in
      `/root/openmptcprouter_admin_api_key.txt` mode 0600; admin sessions
      invalidated; router uses the separate `openmptcprouter` user and stayed
      up.
- [x] **P2** Merge ConWrt #1059 (superseded by owner PR #1122) and
      `tg-mptcp-server` #1 as `felixfelix-bot` from x280.
- [x] **P2** ConWrt `paid-ingress` bearer-token support after the control plane
      added `TOLLGATE_INGRESS_TOKEN` (#1207 merged as `882f18a`).
- [ ] **P2** Permanent ingress deployment on a dedicated host with DNS/TLS and
      a Cashu package.
- [ ] **P2** Per-port/per-service accounting breakdown.
- [ ] **P2** FIPS ingress PR in `fips-exit-gate`; no FIPS core change.
- [ ] **P2** Micro-vpn/SHC provider API integration.
- [x] **P2** `tg-mptcp-server` `tollgate_provider` role: `bonding` service
      registration, heartbeat, per-client meter deltas, Cashu advertised,
      merged as `afefb0a`; billing-ready default after E2-R merged as
      `d115dce` (#5).
- [ ] **P2** `tg-mptcp-server` per-lease credentials and Role B/peer identity;
      deploy the provider with a live control-plane URL (role remains disabled).
- [ ] **P2** MCP network transport/auth if needed.
- [ ] **P2** DuckDNS adapter if that provider is needed.
- [ ] **P3** Dogfood a VPS public port with a Cashu package; measure.

### Blocked / external

- [ ] Protocol drafts #67/#65/#66 — maintainer review/merge; do not merge
      unilaterally.
- [ ] Production Cashu mint adapter — needs a funded mint/Lightning backend
      and a buildable secp256k1/Cashu library (the `cashu` PyPI build fails
      here). The test mint path is done.
- [x] Real `node_bond` measurement against the OMR server — done; the paid
      provider role is merged and billing-ready.
- [ ] Fleet ingress host apply — needs a designated host.
- [ ] SHC VPN Cashu/L402 PR — private backend access.
- [x] E2-R billing gate — passed 2026-12-13; provider default is billing-ready,
      role still disabled until an operator enables it. E5 remains.
- [ ] House-LAN cable — physical dependency.
- [ ] `hermes-lan` AP channel fix — MT6000 policy change and apply.
- [ ] E750 4G — SIM/modem; hotspot SSID/PSK.
- [ ] Cross-provider anycast — ASN/IP space or cooperative.

## Access / blockers

- `OpenTollGate/tollgate` push/fork: `c03rad0r` has admin access.
- `OpenTollGate/tollgate-ingress`: public, `main`; `c03rad0r` is org admin.
- Cross-provider anycast needs an ASN/IP space/cooperative; floating IP needs a
  provider that offers it. DNS/rendezvous is the baseline.
- `fips-exit-gate`: public, but PR requires fork/branch.
- `Amperstrand/conwrt`: public, PR from a branch cut from `origin/master`;
  hardware-safe CI only.
- SHC VPN: private repo access needed.
- micro-vpn-ansible: ngit repo; `relay.ngit.dev` / `git.coinos.io`; clone/diff.
- FIPS exit ingress: needs a public IP; CGNAT exits cannot provide ingress.
- The paid multi-WAN plan’s E2-R remains the architecture gate for billing.

## Verification (after implementation)

- Protocol: draft PR(s) with the common core/profiles and the over/under table.
- FIPS ingress: public port → FIPS client; port lease; meter; Cashu; DNS/TLS;
  abuse; no exit-host/LAN exposure; tests.
- Control plane: identity, service, lease, quote/commit, meter, receipt, discovery;
  adapters for FIPS/WireGuard/MPTCP.
- micro-vpn/SHC: Cashu/L402; port allocation; no port collisions.
- Paid bond: Role B, per-leg counters, E2-R; no billing until green.
- Multi-provider: discovery/quote/commit, standby provider, switch on failure.
- Bond health: degraded (one subflow) → direct gateway; recovery → bond.
- node_bond: Ubuntu and OpenWrt via the same supervisor; `ss-local --mptcp`;
  endpoints/rules converge; `state=absent` cleans up; no main-route change.
- DDNS: create/update/delete on lease lifecycle; reconciler removes tagged
  orphans; TTL/ACME/DNS-01; PTR only on dedicated IPs.
- Always-working ingress: bond down → tunnel reconnects over the fallback
  gateway; ingress A down → B serves; direct IPv6 last resort; no healthy
  ingress alerts.
- Provider group: VIP/floating-IP failover; lease survives; settlement per
  serving provider.
- Dogfood: VPS public IP/port → home content; Cashu package; measured.
