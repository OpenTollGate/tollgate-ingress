# Verification record

## 2026-12-08 — isolated nftables and WireGuard container

Environment:

- Debian bookworm-slim container, `cap_add: NET_ADMIN`, `NET_RAW`, `/dev/net/tun`
- `nftables v1.0.6`
- `wireguard-tools v1.0.20210914`
- two containers on `203.0.113.0/24`: ingress `203.0.113.10`, client

### nftables apply and counters

Rendered a lease with the data-plane renderer:

```nft
table inet tollgate_ingress {
	chain prerouting {
		type nat hook prerouting priority dstnat; policy accept;
		ip daddr 203.0.113.10 tcp dport 10000 counter ct mark set 0xccd9aaa5 dnat to 10.0.0.2:8080 comment "lease lease-selftest"
	}
	chain postrouting {
		type filter hook postrouting priority srcnat; policy accept;
		ct direction reply ct mark 0xccd9aaa5 counter comment "lease lease-selftest egress"
	}
}
```

`nft -c -f` and `nft -f` both succeeded. A client connection from the second
container produced:

```text
prerouting   counter packets 1 bytes 60
postrouting  counter packets 1 bytes 40
```

`parse_nft_json` on the real `nft -j` dump returned:

```text
[LeaseCounter(lease_id='lease-selftest', bytes=40, packets=1, direction='egress'),
 LeaseCounter(lease_id='lease-selftest', bytes=60, packets=1, direction='ingress')]
```

This also exposed and fixed a parser bug: `nft -j` puts `comment` on the rule,
not inside `expr`.

### WireGuard peer

Generated a real key in the container, then used
`WireGuardApplier.build_peer` to produce:

```text
wg set wg0 peer mWNOf6wZkiRR/vF3F4Aie5S77zYrWwcpKVL1IpXYp3w= \
  allowed-ips 10.0.0.2/32 endpoint 198.51.100.1:51820 persistent-keepalive 25
```

`wg show wg0` listed the peer with the expected allowed IP, endpoint and
keepalive. The `build_remove` command removed it; `wg show` then listed no peers.

### Public ingress dogfood on hermes-nvme

Temporary rule on the fleet VPS `hermes-nvme` (`23.182.128.219`):

```nft
table inet tollgate_dogfood {
	chain prerouting {
		type nat hook prerouting priority dstnat; policy accept;
		ip daddr 23.182.128.219 tcp dport 18090 counter ct mark set 0xa3c6d6de dnat to 172.31.250.10:8000 comment "lease lease-dogfood"
	}
	chain postrouting {
		type filter hook postrouting priority srcnat; policy accept;
		ct direction reply ct mark 0xa3c6d6de counter comment "lease lease-dogfood egress"
	}
}
```

A local dummy interface `dogfood0` at `172.31.250.10/32` served a test page on
`:8000`. UFW temporarily allowed `18090/tcp` and `8000/tcp`.

External test from the workstation:

```text
HTTP/1.0 200 OK
Server: SimpleHTTP/0.6 Python/3.13.5
body: tollgate ingress dogfood OK
```

Counters after the request:

```text
ingress: 728 bytes / 12 packets
egress:  1381 bytes / 14 packets
```

Cleanup: nft table deleted, UFW rules removed, dummy interface removed, web
server stopped, Docker test container/network removed. External access then
timed out (000), and no `tollgate_dogfood` table or dogfood ports remained.

### FIPS route

Created a dummy `fips0` in the container and used the applier command:

```text
ip -6 route replace fd00::1/128 dev fips0
ip -6 route show fd00::1
# fd00::1 dev fips0 metric 1024 pref medium
ip -6 route del fd00::1/128 dev fips0
```

The route disappeared after the remove command.

### Limit

This is an isolated container netns, not the fleet ingress host. It proves the
rendered rules and `wg set` commands are valid against a real Linux kernel; the
fleet host apply remains a separate step.
