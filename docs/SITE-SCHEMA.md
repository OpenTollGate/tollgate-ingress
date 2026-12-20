# Site schema

The generic tooling in this repository never knows a site's addresses, which
physical port is which WAN, which node runs DHCP, or the public dashboard
hostname. Those are **inputs**: a small YAML document validated against
[`schema/site.schema.json`](../schema/site.schema.json) and rendered into
Ansible inventory, scrape config, Caddy, nftables and exporter config.

A site repository (for example `c03rad0r/hermes-orchestration`) carries only the
site file and a thin wrapper; this repository carries the schema, renderer,
roles, exporter and dashboard.

## Commands

```bash
# Validate a site document
tollgate-ingress site validate --site sites/hermes/site.yaml

# Render it into deployable files
tollgate-ingress site render --site sites/hermes/site.yaml --out build/site/hermes
```

Both commands are pure file operations; they do not create a SQLite database.

## Shape

```yaml
apiVersion: tollgate/v1
kind: Site
metadata:
  name: hermes
spec:
  domain: orangesync.tech

  nodes:
    - name: mt6000
      roles: [bond-client, router, dhcp-server]
      addresses: {lan: 192.168.50.1, fips: "fd0c:..."}
      dhcp:
        interface: br-lan
        range: 100-249
        reservations:
          - {name: t14, mac: "...", ip: 192.168.50.160}

    - name: nr7101
      roles: [wan-gateway, dhcp-server]
      addresses: {lan: 192.168.1.1}
      dhcp:
        range: 251-251
        reservations:
          - {name: mt6000-lan3, mac: "...", ip: 192.168.1.251}

  wan_legs:
    - id: wan3
      node: mt6000
      device: lan3
      kind: cellular
      upstream: nr7101
      proto: dhcp
      routing: {table: 11, metric: 11}
      mptcp: {multipath: true, backup: true}
      cost: {model: metered, price_msat_per_byte: 0, paid: false}

  bonds:
    - {client: mt6000, server: mptcp-hel1, tunnel: tun0}

  observability:
    host: hermes-nvme
    access: public-http        # public-http | public-tls | fips | ssh-tunnel | wireguard
    public_hostname: bond.orangesync.tech
    edge_host: testserver2
    edge_upstream: 127.0.0.1:13000
    anonymous_viewer: true
    public_admin: false
    scrape_source: "fdb8:..."
    allowed_sources: ["fd79:..."]

  ingress:
    control_plane: hermes-nvme
    agent: hermes-nvme
    services:
      - id: mt6000-bond
        type: bonding
        priced: true
        quote: {currency: msat, price_msat_per_byte: 0}
```

`dhcp.range` is the last-octet range (`100-249`), not a full IP range: the
interface address supplies the subnet.

## Validation rules

- Unknown keys are rejected at every level (`additionalProperties: false`).
- Node names and WAN leg ids are unique; every leg, bond and ingress service
  references an existing node.
- `mptcp.backup` requires an explicit cost model and a `cost.paid` value; a free
  leg cannot be marked paid.
- A `dhcp-server` role requires a `dhcp` block; reservations fit the range.
- Secret-like keys (`password`, `token`, `nsec`, `private_key`, ...) must be
  references (`secret_ref:`, `openbao:`, `vault:`, `env:`), never literals.
- Public access requires a valid DNS name.

## Render outputs

`site render` writes:

```text
inventory.ini
group_vars/all.yml            # site, nodes, legs, bonds, obs_* variables
host_vars/<node>.yml
observability/scrape.yml      # VictoriaMetrics jobs: mt6000, vps, node
observability/Caddyfile.d/site.caddy
observability/dashboard-vars.json
nft/50-observability-grafana.nft
nft/50-mt6000-exporter.nft
exporter/mt6000.json
ingress/services.json
```

The observability role consumes `obs_scrape_config`, `obs_allowed_sources`,
`obs_grafana_root_url`, `obs_anonymous_viewer` and the `obs_vps_*` tunnel
variables from `group_vars/all.yml`. It installs
[`dashboards/mt6000-bond.json`](../dashboards/mt6000-bond.json) through Grafana
provisioning.

## Tests

```bash
make site     # validate + render the dogfood site
make test     # includes the schema, renderer and role contract suites
```

The cross-repository contract lives in
`physical-router-test-automation/tests/unit/test_tollgate_ingress_site_contract.py`
and runs in CI with this repository checked out as a sibling.


## Observability DNS proxy

`spec.observability.dns_proxied` (boolean, default `false`) controls the
Cloudflare record created by `site-dns` / `make dns-apply` (and sysupdates by
`CloudflareDns.ensure_record(..., proxied=...)`). Set it to `true` when the
origin cannot be reached directly from some client networks and the site
should use the Cloudflare orange-cloud proxy; the origin Caddy still serves its
own TLS certificate to Cloudflare.
