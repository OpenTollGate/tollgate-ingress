# Ingress profile renderers

These render the data-plane pieces for a lease:

- a WireGuard `[Peer]` stanza with a host route to the target;
- an nftables DNAT rule to a FIPS IPv6 target.

They are renderers, not drivers. They do not create a WireGuard server, a FIPS
route, or change the FIPS core.

## WireGuard peer

```sh
tollgate-ingress --db ingress.db wireguard-peer-render \
  --lease lease-abc --target 10.0.0.2 \
  --public-key 'A...=' --endpoint vpn.example:51820 --keepalive 25
```

```ini
# lease lease-abc public 203.0.113.10 tcp/10000-10000
[Peer]
PublicKey = A...=
AllowedIPs = 10.0.0.2/32
Endpoint = vpn.example:51820
PersistentKeepalive = 25
```

- The allowed IP is a **host route** (`/32` or `/128`), never `0.0.0.0/0`.
- `PublicKey` must be a base64 WireGuard key.
- `Endpoint` is optional; `PersistentKeepalive` is optional.
- Append the stanza to the ingress WireGuard interface.

### Apply the peer

```sh
# dry run: print the wg command
tollgate-ingress --db ingress.db wireguard-peer-apply \
  --lease lease-abc --target 10.0.0.2 --public-key 'A...=' \
  --interface wg0

# apply
... --apply

# remove
... --remove --apply
```

`WireGuardApplier` builds `wg set <iface> peer <key> allowed-ips <target>/32`
with optional endpoint/keepalive. The default is a dry run.

## FIPS target

```sh
tollgate-ingress --db ingress.db fips-forward-render \
  --lease lease-abc --target fd00::1 --target-port 8080
```

```nft
ip6 daddr 2001:db8::10 tcp dport 10000 counter dnat to [fd00::1]:8080 comment "lease lease-abc"
```

- The FIPS target must be in `fd00::/8`.
- The public and target addresses must be the same family. An IPv6 FIPS target
  therefore needs an IPv6 public ingress address; an IPv4 public address plus a
  FIPS target needs a proxy, not plain DNAT.

### Apply the FIPS route

```sh
# dry run: print the route command
tollgate-ingress --db ingress.db fips-route-apply \
  --target fd00::1 --interface fips0

# apply / remove
... --apply
... --remove --apply
```

`FipsRouteApplier` runs `ip -6 route replace fd00::1/128 dev fips0` (or `del`).
It does not create the FIPS identity or interface; the FIPS daemon owns those.

## Scope

- No WireGuard key generation, peer creation, or interface management.
- No FIPS route creation or FIPS core change.
- No automatic rule application; review and run `nft -c -f` then `nft -f`.
