# Data-plane renderer

The control plane owns the lease. This renderer turns a lease into the
nftables DNAT rule that an ingress host applies. It does not apply the rule:
that is an explicit operator action after review.

## Rule shape

```nft
table inet tollgate_ingress {
	chain prerouting {
		type nat hook prerouting priority dstnat; policy accept;
		ip daddr 203.0.113.10 tcp dport 10000 counter ct mark set 0xccd9aaa5 dnat to 10.0.0.2:8080 comment "lease lease-abc"
	}
	chain postrouting {
		type filter hook postrouting priority srcnat; policy accept;
		ct direction reply ct mark 0xccd9aaa5 counter comment "lease lease-abc egress"
	}
}
```

- `ip daddr` is the public ingress address.
- `tcp`/`udp` comes from the lease protocol; `any` emits both.
- A port range maps to the same-length target range.
- `counter` gives the data plane a per-rule byte/packet counter.
- `comment` carries the lease id for reconciliation.

## CLI

```sh
tollgate-ingress --db ingress.db forward-render \
  --lease lease-abc --target 10.0.0.2 --target-port 8080
```

Pipe it to `nft` only after review:

```sh
tollgate-ingress --db ingress.db forward-render \
  --lease lease-abc --target 10.0.0.2 --target-port 8080 \
  > /etc/nftables.d/tollgate-lease-abc.nft
nft -c -f /etc/nftables.d/tollgate-lease-abc.nft
nft -f /etc/nftables.d/tollgate-lease-abc.nft
```

## Applier

`NftablesApplier` writes one ruleset file and validates it:

```sh
# write + nft -c, do not apply
tollgate-ingress --db ingress.db forward-apply \
  --lease lease-abc --target 10.0.0.2 --target-port 8080 \
  --path /etc/nftables.d/tollgate-ingress.nft

# write + validate + replace the table
tollgate-ingress --db ingress.db forward-apply \
  --lease lease-abc --target 10.0.0.2 --target-port 8080 \
  --path /etc/nftables.d/tollgate-ingress.nft --apply
```

`--apply` deletes `table inet tollgate_ingress` (missing is fine), then loads the
file. That is a short gap; schedule it in a maintenance window for busy hosts.
`remove()` deletes the table and the file.

## Counters

Rendered rules carry `counter` and `comment "lease <id>"`. Read them with:

```sh
nft -j list table inet tollgate_ingress
```

`CounterReader` sums bytes/packets per lease and records them as ingress meter
usage:

```sh
# dry run: print the counters
tollgate-ingress --db ingress.db counter-sync --table tollgate_ingress

# record into the meter
tollgate-ingress --db ingress.db counter-sync --table tollgate_ingress --record

# offline import from a saved nft JSON file
tollgate-ingress --db ingress.db counter-sync --file nft.json --record
```

A counter whose lease no longer exists is reported in `errors` and skipped.

The prerouting counter measures the public→target direction (ingress). The
prerouting rule sets a conntrack mark derived from the lease id; the
postrouting `ct direction reply` rule matches that mark and counts only return
packets (egress). `counter-sync` records both directions in the meter. A mark
collision between two leases is rejected when a combined ruleset is rendered.

## API

`GET /v1/leases/{id}/forward?target=10.0.0.2&target_port=8080` returns the same
text. The API never applies rules.

## Scope

- IPv4 and IPv6 are supported. Public and target addresses must be the same
  family; a FIPS target is IPv6 (`fd00::/8`).
- The target can be a WireGuard peer address or a FIPS mesh address; the
  renderer does not create the WireGuard peer or the FIPS route, it only
  forwards the public port to that target.
- Per-lease counter export and automatic rule application are next.
- The lease holder must still be authorized by the data plane (WireGuard key,
  FIPS npub, or the reverse-proxy config).
