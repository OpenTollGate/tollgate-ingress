# Control plane — first slice

Status: **implemented and tested (2026-12-08).** This is the lease + DNS
projection core plus quote/commit, directional meters, receipts, the HTTP API,
Cloudflare/deSEC adapters, endpoint health/selection, provider groups/VIPs, and
the Cashu settlement boundary. A real mint adapter and the MCP server are next.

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
| `ProviderGroup` | A set of providers sharing a service name/VIP |
| `Vip` | A stable address owned by a group: floating, anycast or DNS |
| `Lease` | One payer, one target, one public IP/protocol/port range, expiry and quota |
| `Quote` | A priced offer: flat price, optional per-byte rate, package, expiry |
| `Commit` | An atomic purchase of a quote; idempotency key; links to leases |
| `Meter` | Directional bytes and connections for a lease |
| `Receipt` | A snapshot of usage and price for one lease, ready for settlement |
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

## Quote, commit, meter, receipt

- `QuoteManager.create` records a flat `price_msat`, an optional
  `rate_msat_per_byte`, a unit, an amount, a package name and an expiry.
- `CommitManager.commit` is the purchase. It checks the quote is open and not
  expired, allocates the lease and links it in one `BEGIN IMMEDIATE`
  transaction. It returns the commit and its leases.
- `CommitManager.commit_many` buys several quotes in the same transaction. Any
  conflict rolls back every lease and leaves every quote open.
  `commit_quotes` records the set, and `commit_leases.quote_id` attributes each
  lease to its quote so a receipt uses the right price.
- `idempotency_key` is unique. Replaying the same key returns the original
  commit and leases; it does not allocate a second port.
- `MeterStore.record` increments directional `ingress`/`egress` bytes and
  connections, updates the lease total, and moves the lease to `expired` when
  the quota is reached.
- `ReceiptManager.create` sums the two directions and computes
  `msat = price_msat + rate_msat_per_byte * (bytes_in + bytes_out)`.
- A quote can be committed only once. A failed allocation rolls the transaction
  back and leaves the quote open.

## Cashu settlement

`SettlementManager` takes a receipt id and a Cashu token, asks a
`CashuGateway` to redeem the receipt total, and records a `CashuPayment`. The
token itself is never stored: only a SHA-256 hash, the mint, the amount, the
state and the gateway's detail. A settled receipt is never charged twice; a
failed attempt can be retried with a new token.

`MemoryCashu` is the test/dry-run gateway. A real adapter implements
`CashuGateway.redeem` (a NUT-03 swap or a Lightning-backed payment) and returns
the same `CashuResult`.

`CommandCashuGateway` delegates to an operator-provided wallet command. The
command receives `CASHU_TOKEN` and `CASHU_AMOUNT_MSAT` in its environment (not
on the command line) and prints `{"ok": true, "mint": "...", ...}`:

```sh
tollgate-ingress --db ingress.db settle-receipt \
  --receipt receipt-... \
  --token-file token.txt \
  --command /usr/local/bin/wallet-redeem
```

A native NUT-03 client is still the pending piece; it needs a mint endpoint and
a buildable secp256k1/Cashu library.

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

## DNS providers

- `MemoryDns` / `JsonFileDns` — tests and local runs.
- `CloudflareDns(token, zone)` — Cloudflare API with a bearer token; the zone
  id is resolved from the zone name unless supplied.
- `DeSecDns(token, zone)` — deSEC rrsets API with a `Token` header.

Both HTTP adapters derive `owned` from the `_lease.<name>` TXT marker, so the
reconciler can delete only records created by this control plane. Tokens must be
scoped to the zone and are never read from git.

## Endpoint health and selection

An `Endpoint` is one address at which a service is reachable: path, priority and
health. `EndpointSelector.select` picks the highest-priority `up` endpoint, with
the endpoint id as a deterministic tie-break. `allow_unknown` includes
`unknown` when nothing is confirmed up.

`probe_all` runs a `Prober` over every endpoint and updates health. `HttpProbe`
is a simple full-path probe with an injectable opener; the ingress agent or a
timer can run it. `mark` sets `up`/`down`/`unknown` from an external check.

## Provider groups and VIPs

A `ProviderGroup` lists providers and a service name. Each `Vip` carries an
address, a kind (`floating`, `anycast`, `dns`), health and priority.
`GroupSelector.select` picks the highest-priority healthy VIP, with
`allow_unknown` for the first probe. `GroupSelector.settlement` sums receipt
`msat` by `provider_id`, restricted to the group's providers.

The group model is link-state; the operational floating IP/anycast or DNS
records are still provider-specific.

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
tollgate-ingress --db ingress.db quote-create \
  --service web --price-msat 1000 --rate-msat-per-byte 2 --ttl 300
tollgate-ingress --db ingress.db commit-create \
  --quote quote-... --payer npub1example --idempotency-key order-1
tollgate-ingress --db ingress.db meter-record \
  --lease lease-... --direction egress --bytes 100
tollgate-ingress --db ingress.db receipt-create \
  --commit commit-... --lease lease-...
tollgate-ingress --db ingress.db endpoint-add \
  --id e1 --service web --public-ip 203.0.113.10 --priority 100 --health up
tollgate-ingress --db ingress.db endpoint-select --service web
tollgate-ingress --db ingress.db dns-reconcile \
  --zone ingress.example --dns-file dns.json
tollgate-ingress --db ingress.db lease-release --id lease-...
```

Without installing, `PYTHONPATH=src python3 -m tollgate_ingress.cli` works.

## HTTP API

```sh
python3 -m pip install -e '.[api]'
TOLLGATE_INGRESS_DB=ingress.db \
  uvicorn --factory tollgate_ingress.api:app_factory
```

Endpoints:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | status and row counts |
| `GET/POST` | `/v1/providers` | list/add a provider |
| `GET/POST` | `/v1/services` | list/add a service |
| `GET/POST` | `/v1/quotes` | list/create a quote |
| `GET` | `/v1/quotes/{id}` | read a quote |
| `GET/POST` | `/v1/commits` | list/commit a quote |
| `POST` | `/v1/commits/bulk` | atomic multi-leg commit |
| `GET/POST` | `/v1/leases` | list/allocate a lease |
| `GET/DELETE` | `/v1/leases/{id}` | read/revoke a lease |
| `GET` | `/v1/leases/{id}/meters` | directional meters |
| `POST` | `/v1/meters` | record usage |
| `GET/POST` | `/v1/receipts` | list/create a receipt |
| `POST` | `/v1/receipts/{id}/settle` | redeem a Cashu token |
| `GET` | `/v1/receipts/{id}/payments` | settlement attempts |
| `GET` | `/v1/services/{id}/endpoints` | list endpoints |
| `POST` | `/v1/endpoints` | add an endpoint |
| `POST` | `/v1/endpoints/{id}/health` | set endpoint health |
| `GET` | `/v1/services/{id}/endpoints/select` | select the best healthy endpoint |
| `GET/POST` | `/v1/groups` | list/add provider groups |
| `GET` | `/v1/groups/{id}/vips` | list group VIPs |
| `POST` | `/v1/vips` | add a VIP |
| `POST` | `/v1/vips/{id}/health` | set VIP health |
| `GET` | `/v1/groups/{id}/select` | select the best healthy VIP |
| `GET` | `/v1/groups/{id}/settlement` | split receipts by provider |
| `POST` | `/v1/dns/reconcile` | project leases into DNS |

Errors are explicit: `404` not found, `409` conflict or quote not open, `410`
quote expired, `400` invalid input.

## Tests

```sh
make test
```

The suite covers:

- first-free-port allocation; explicit conflict; range overlap;
- release and expiry reuse;
- dedicated IPs not conflicting across addresses;
- renew and quota exhaustion;
- quote expiry, commit idempotency, commit conflict rollback;
- multi-leg commit, rollback, and per-lease quote attribution;
- directional meters, quota exhaustion, receipt totals;
- Cashu settlement, token hashing, duplicate-settlement refusal, retry;
- DNS create/update/delete, ownership, grace and PTR;
- Cloudflare and deSEC request/response mapping and ownership marking;
- endpoint selection, health marking, probing and the HTTP probe URL;
- provider group/VIP selection and per-provider settlement split;
- the CLI flows;
- the HTTP API flow and explicit error codes.

## What is next

- A real Cashu mint adapter and L402 packages/top-ups.
- MCP server over the same actions.
- A DuckDNS adapter if that provider is needed.
- A synthetic external ingress probe and the ingress agent.
- Abuse/AUP controls and rate limits.
- The FIPS and WireGuard data-plane adapters that render a lease into a forward.
