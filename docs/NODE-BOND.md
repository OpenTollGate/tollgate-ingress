# node_bond

Cross-platform multi-WAN MPTCP client for Debian/Ubuntu and OpenWrt.

## Modes

| Mode | Proxy | Use |
|---|---|---|
| `socks` (default) | `ss-local` on `127.0.0.1:1080` | applications opt in to the SOCKS proxy |
| `tproxy` | `ss-redir` on `127.0.0.1:1081` | TCP output is redirected automatically; forwarded TCP is TPROXY'd |

Both modes use `--mptcp` and the same MPTCP endpoint/policy-route supervisor.

## tproxy requirements

- `node_bond_server_ips` must list the bonding server's IPv4 address(es). The
  proxy's own connection is excluded so it does not loop.
- The local subnets in `node_bond_tproxy_exclude` are excluded. Add any
  management or private networks you do not want redirected.
- TCP only. UDP/QUIC and UDP DNS are not redirected.
- nftables and `ss-redir` are required. The role installs them and validates the
  rendered rules with `nft -c`.

```yaml
node_bond_mode: tproxy
node_bond_server_host: mptcp.example.net
node_bond_server_ips: ["203.0.113.5"]
node_bond_tproxy_port: 1081
node_bond_tproxy_mark: "0x2333"
node_bond_tproxy_table: 100
```

```sh
cd ansible
ansible-playbook playbooks/node-bond.yml --limit laptop \
  -e node_bond_mode=tproxy \
  -e node_bond_server_host=mptcp.example.net \
  -e '{"node_bond_server_ips":["203.0.113.5"]}' \
  -e @secrets.yml
```

## Safety

- Enabling tproxy changes local TCP routing. Keep a serial/console path when
  applying it remotely; the server IP and local subnets are excluded, but a
  misconfigured subnet can still cut SSH.
- `state=absent` tears down the nft table, the `fwmark` rule, the local route
  table, the MPTCP endpoints and the service.
- The supervisor applies tproxy rules before the service starts and re-applies
  them on every tick.

## Verify

```sh
/usr/sbin/node-bond-supervisor.sh status
nft list table inet node_bond
ip rule show | grep 0x2333
ss -Mti dst <server-ip>
```

`ss -Mti` should show `tcp-ulp-mptcp` on the proxy connection. `node_bond` does
not influence routing beyond the per-source and tproxy tables it owns.
