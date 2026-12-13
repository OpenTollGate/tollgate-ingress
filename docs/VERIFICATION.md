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

### Real `node_bond` measurement against the OMR server

Client: `cobrador`, dual-homed:

- `wlp58s0` `192.168.2.121` (direct path, public egress `80.187.86.21`)
- `enp0s31f6` `192.168.50.200` (house path; egress is NATed through the OMR
  tunnel)

Server: OMR VPS `167.235.218.44:65101`, `ss-server --mptcp` (Shadowsocks
libev), ACL whitelist includes `80.187.86.21`.

Client setup:

```text
ip mptcp limits set subflow 2 add_addr_accepted 2
ip mptcp endpoint add 192.168.2.121 dev wlp58s0 subflow
ss-local -c /tmp/omr-ss-local.json --mptcp   # local SOCKS on 127.0.0.1:1080
```

MPTCP monitor during a 20 MB transfer:

```text
[ CREATED]      token=ba3a51e9 remid=0 locid=0
                saddr4=192.168.2.121 daddr4=167.235.218.44 sport=34732 dport=65101
[ ESTABLISHED]  token=ba3a51e9
[ ANNOUNCED]    token=ba3a51e9 remid=2 daddr6=2a01:4f8:c01e:f62::1 dport=65101
[ SF_ESTABLISHED] token=ba3a51e9 remid=0 locid=27
                saddr4=192.168.50.200 daddr4=167.235.218.44 sport=36859 dport=65101
                backup=0 ifindex=2
[ CLOSED]       token=ba3a51e9
```

`ss -Mti` showed the MPTCP socket carrying `tcp-ulp-mptcp` and
`token:.../ba3a51e9`.

Throughput (same Cloudflare 20 MB URL):

```text
proxied via OMR: 8,756,820 bytes/s  HTTP 200
direct via wlp58s0: 6,522,419 bytes/s  HTTP 200
```

Egress through the proxy was `2a01:4f8:c01e:f62::1` (the OMR VPS).

Cleanup: `ss-local` stopped, client config and logs removed, the temporary
`wlp58s0` endpoints (ids 28/29) deleted, and `ip mptcp limits` restored to
`subflows 8 add_addr_accepted 0`. The original `enp0s31f6` endpoint (id 27) was
kept.

**Limit:** the two paths share the house upstream (the `enp0s31f6` path is
NATed through OMR), so this is a real two-subflow measurement, not a proof of
2x aggregation. The E2-R two-independent-uplink bench is still pending.

### Limit

This is an isolated container netns, not the fleet ingress host. It proves the
rendered rules and `wg set` commands are valid against a real Linux kernel; the
fleet host apply remains a separate step.

### E2-R two-independent-uplink bench (2026-12-13)

Client: x280, with genuinely independent uplinks:

- Wi-Fi `192.168.2.12`, public egress `80.187.120.102` (OOB router, direct);
- USB LTE `192.168.1.250`, public egress `9.246.43.229` (cellular);
- server OMR `167.235.218.44:65101`, `ss-server --mptcp`.

```text
ip mptcp monitor:
  CREATED         saddr4=192.168.2.12  daddr4=167.235.218.44
  SF_ESTABLISHED  locid=3 saddr4=192.168.1.250 daddr4=167.235.218.44 ifindex=882
ss -Mti: tcp-ulp-mptcp on both sockets
OMR server ss -tn: peers 80.187.120.102 and 9.246.43.229
50 MB download: HTTP 200, 8.25 MB/s
```

The OMR ACL was temporarily extended with both bench IPs and restored
afterwards. Cleanup: `ss-local` stopped, both MPTCP endpoints removed, limits
restored to 8/8, the LTE source route/rule removed, and the ACL restored to
the original three entries.

This closes E2-R. The provider role remains disabled by default but its
billing-ready default is now `tollgate_provider_advisory: false`
(`tg-mptcp-server` `d115dce`). It still needs `tollgate_provider_enabled: true`
and a live control-plane URL before it posts meters.

The control plane now requires `TOLLGATE_INGRESS_TOKEN` (#54), and the ConWrt
paid-ingress agent sends `Authorization: Bearer` (`conwrt` #1207). The
2026-12-13 token-enforcing hardware re-test installed and removed the redirect;
the 2026-12-09 run recorded the external HTTP 200.
