# Ingress agent

The agent keeps a set of ingress tunnels converged. It is the piece that makes
"always-working ingress" operational: start the new path before stopping the
old one, and carry the tunnels over whatever egress currently works.

## Tunnel model

An `ingress_tunnel` row carries:

| Field | Meaning |
|---|---|
| `service_id` | the service being published |
| `ingress_id` | the ingress point (provider/region) |
| `kind` | `fips`, `wireguard`, `ssh`, `frp`, `bond`, or `command` |
| `endpoint` | the public endpoint or identity |
| `health` | `up`, `down`, `unknown` |
| `priority` | higher wins |
| `desired` | whether the agent should keep it up |
| `start_command` / `stop_command` | used by the command driver |

A tunnel is desired when `desired` is true and `health` is not `down`.

## Reconcile

`IngressAgent.reconcile`:

1. selects desired tunnels, highest priority first;
2. starts every desired tunnel that is not already running;
3. then stops tunnels that are no longer desired or are `down`.

Starting before stopping is the make-before-break rule. The agent does not
change addresses, the main default route, or the MPTCP endpoints; those belong
to `node_bond` and the egress policy.

Drivers:

- `MemoryTunnelDriver` — tests and dry runs.
- `CommandTunnelDriver` — runs the tunnel's `start_command`/`stop_command`.
  It is only reachable through the explicit `tunnel-reconcile --apply` CLI; the
  API stores tunnel metadata but never executes commands.

## Synthetic probe

`SyntheticProbe` probes a public URL through each endpoint's address and marks
the endpoint `up` or `down`. `probe_service` returns whether at least one
endpoint is healthy. The CLI exits non-zero when none are healthy, so a timer or
monitor can alert on it.

```sh
# dry-run: print the plan, run nothing
tollgate-ingress --db ingress.db tunnel-reconcile --service web

# apply: run the start/stop commands
tollgate-ingress --db ingress.db tunnel-reconcile --service web --apply

# probe the public path; exit 1 if no endpoint is healthy
tollgate-ingress --db ingress.db synthetic-probe \
  --service web --url-template 'https://{host}/health'
```

## Example

```sh
tollgate-ingress --db ingress.db tunnel-add \
  --id tunnel-a --service web --ingress ingress-a \
  --kind fips --endpoint fd00::a --priority 100 --health up \
  --start-command 'systemctl start ingress-a' \
  --stop-command 'systemctl stop ingress-a'

tollgate-ingress --db ingress.db tunnel-add \
  --id tunnel-b --service web --ingress ingress-b \
  --kind wireguard --endpoint 203.0.113.11 --priority 50 --health up \
  --start-command 'systemctl start ingress-b' \
  --stop-command 'systemctl stop ingress-b'
```

## Safety

- `--apply` runs commands as root. Keep a serial/console path; a bad start
  command is a self-inflicted outage.
- The default is a dry run.
- Tunnels should carry their traffic over the current egress. Do not pin a
  tunnel inside the bond; otherwise a bond failure also kills the ingress.
- The failure-domain rule still applies: ingress A and B must not share the
  same provider, region, or upstream.
