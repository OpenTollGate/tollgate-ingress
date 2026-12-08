# Control plane — first slice

Status: **implemented and tested (2026-12-08).** This is the lease + DNS
projection core. Quote/commit, per-service metering, receipts, Cashu
entitlement, real DNS provider adapters, health checks and the HTTP/MCP API are
next.

## Why this slice

The product sells a **port lease**: a public IP, protocol and port or range,
mapped to an authorized target, with uniqueness, expiry, quota, DNS and health.
A bonding server is a different product; it aggregates uplinks for egress and
does not publish ports.

The control plane owns the lease. The data plane (FIPS, WireGuard, reverse
proxy) renders forwarding from it. DNS is a projection of the lease, never the
source of truth.

## Objects

| Object | Meaning |
|---|---|
| `Provider` | Operator or provider group; jurisdiction, payment methods, reputation |
| `Service` | What is sold: `ingress`, `egress`, `bonding`, `portal`; public IP, port range, target |
| `Endpoint` | One address at which a service is reachable; path and health |
| `Lease` | One payer, one target, one public IP/protocol/port range, expiry and quota |
| `DnsRecord` | A record derived from an active lease, with an ownership TXT |

The database is SQLite for the first slice. The store interface is small so a
Postgres/API adapter can replace it without changing the allocator or the
reconciler.

## Allocation rules

- A lease is unique per `(public_ip, protocol, overlapping port range)`. The
  check and insert run in one `BEGIN IMMEDIATE` transaction.
- The default is a shared IP with per-forward leases. A dedicated IP is a
  service property, not a separate code path.
- A lease is `active` on allocation. `release` sets `revoked`; expiry sets
  `expired`. Expired and revoked leases do not block a new allocation.
- `ttl_seconds` sets `expires_at`. `renew` extends an active or committed lease.
- `quota_bytes` is optional. When usage reaches the quota, the lease moves to
  `expired`.
- An explicit port, an explicit range, or the first free port in the service
  range are all supported.

## DNS projection

For each active lease with a `dns_name`:

- `A` for an IPv4 public IP, `AAAA` for an IPv6 public IP.
- `TXT` `_lease.<dns_name>` with the lease id. This is the ownership marker.
- `PTR` only when `ptr_name` is set. A shared IP cannot promise per-customer
  reverse DNS.

`DnsReconciler` compares the desired set to the provider's actual records:

1. create missing records;
2. update records whose value or TTL changed;
3. delete records that are owned by us, are no longer desired, and are older
   than the grace period;
4. never delete an unowned record.

That makes teardown survive a crash or a half-finished commit. A production
adapter should also use the TXT marker to mark records as owned when reading
them back.

TLS is not implemented here. The plan is DNS-01 or a wildcard certificate, so an
IP change does not break issuance.

## CLI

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
tollgate-ingress --db ingress.db lease-list
tollgate-ingress --db ingress.db dns-reconcile \
  --zone ingress.example --dns-file dns.json
tollgate-ingress --db ingress.db lease-release --id lease-...
```

Without installing, `PYTHONPATH=src python3 -m tollgate_ingress.cli` works.

## Tests

```sh
make test
```

The suite covers:

- first-free-port allocation; explicit conflict; range overlap;
- release and expiry reuse;
- dedicated IPs not conflicting across addresses;
- renew and quota exhaustion;
- DNS create/update/delete, ownership, grace and PTR;
- the CLI flow.

## What is next

- `Quote` and `Commit`: price, availability, expiry, atomic multi-leg,
  idempotency.
- `Meter` and `Receipt`: directional per-service/per-leg counters, durable
  journal, leg attribution.
- Cashu/L402 entitlement and packages.
- Real DNS adapters: Cloudflare, deSEC, DuckDNS, with per-zone scoped
  credentials.
- HTTP/MCP API on top of the store.
- Health checks and endpoint selection.
- Abuse/AUP controls and rate limits.
- The FIPS and WireGuard data-plane adapters that render a lease into a forward.
