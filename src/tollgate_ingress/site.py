"""Site schema: load, validate, and render a deployment description.

The generic tooling lives in this repository.  Everything that is specific to a
particular deployment (addresses, which physical port is which WAN, which node
runs DHCP, the public dashboard hostname) is injected through a site document:

    apiVersion: tollgate/v1
    kind: Site
    metadata: {name: hermes}
    spec:
      nodes: [...]
      wan_legs: [...]
      bonds: [...]
      observability: {...}
      ingress: {...}

`load_site()` validates; `render_site()` turns the document into inventory,
group/host vars, the VictoriaMetrics scrape list, Caddy, nftables and exporter
config.  No site-specific value is hardcoded in this module.
"""

from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path
from typing import Any

try:  # PyYAML is declared in the project dependencies.
    import yaml
except ImportError:  # pragma: no cover - exercised only without PyYAML
    yaml = None


API_VERSION_PREFIX = "tollgate/"
KNOWN_KINDS = {"Site"}
ACCESS_MODES = {"public-http", "public-tls", "fips", "ssh-tunnel", "wireguard"}
COST_MODELS = {"free", "flat", "metered"}
WAN_KINDS = {"wired", "wifi", "cellular", "other"}
WAN_PROTOS = {"dhcp", "static", "pppoe"}
SERVICE_TYPES = {"ingress", "bonding", "egress"}

SECRET_KEY_RE = re.compile(
    r"(password|secret|token|nsec|private[_-]?key|api[_-]?key)$", re.IGNORECASE
)
SECRET_REF_PREFIXES = ("secret_ref:", "openbao:", "vault:", "env:")

DNS_NAME_RE = re.compile(
    r"^(?=.{1,253}$)([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+"
    r"[a-zA-Z]{2,63}$"
)

# Friendly Ansible group names for the roles the renderer understands.  Unknown
# roles still get a group, derived from the role name.
ROLE_GROUPS = {
    "bond-client": "bond_clients",
    "bond-server": "bond_servers",
    "bond-exporter": "bond_exporters",
    "observability": "observability",
    "ingress-control": "ingress_control",
    "ingress-agent": "ingress_agents",
    "edge-proxy": "edge_proxies",
    "dhcp-server": "dhcp_servers",
    "router": "routers",
    "wan-gateway": "wan_gateways",
}


class SiteError(ValueError):
    """A site document is structurally or semantically invalid."""


# ---------------------------------------------------------------------------
# loading + validation
# ---------------------------------------------------------------------------


def load_site(path: str | Path) -> dict[str, Any]:
    """Load a YAML or JSON site document and validate it."""

    p = Path(path)
    text = p.read_text(encoding="utf-8")
    try:
        if p.suffix.lower() in {".yaml", ".yml"}:
            if yaml is None:
                raise SiteError("PyYAML is required to read YAML site files")
            data = yaml.safe_load(text)
        elif p.suffix.lower() == ".json":
            data = json.loads(text)
        else:
            raise SiteError(f"unsupported site file extension: {p.suffix}")
    except SiteError:
        raise
    except Exception as exc:  # noqa: BLE001 - surface a single typed error
        raise SiteError(f"cannot parse {p}: {exc}") from exc

    if not isinstance(data, dict):
        raise SiteError("site document must be a mapping")
    validate_site(data)
    return data


def validate_site(data: dict[str, Any]) -> None:
    """Validate a site document.  Raises SiteError on the first problem."""

    _mapping(data, "site")
    _require(data, "apiVersion", "kind", "metadata", "spec")

    api = data["apiVersion"]
    if not isinstance(api, str) or not api.startswith(API_VERSION_PREFIX):
        raise SiteError(f"apiVersion must start with {API_VERSION_PREFIX!r}")
    if data["kind"] not in KNOWN_KINDS:
        raise SiteError(f"kind must be one of {sorted(KNOWN_KINDS)}")

    metadata = _mapping(data["metadata"], "metadata")
    _require(metadata, "name")
    if not _name(metadata["name"]):
        raise SiteError("metadata.name must be a lowercase slug")

    spec = _mapping(data["spec"], "spec")
    _reject_unknown(
        spec,
        {
            "nodes",
            "wan_legs",
            "bonds",
            "observability",
            "ingress",
            "extensions",
            "domain",
        },
        "spec",
    )

    nodes = _list(spec, "nodes")
    if not nodes:
        raise SiteError("spec.nodes must not be empty")
    node_names: set[str] = set()
    node_by_name: dict[str, dict[str, Any]] = {}
    for index, node in enumerate(nodes):
        where = f"spec.nodes[{index}]"
        node = _mapping(node, where)
        _reject_unknown(
            node,
            {"name", "roles", "addresses", "dhcp", "ssh", "labels", "extensions"},
            where,
        )
        _require(node, "name", "roles")
        name = node["name"]
        if not _name(name):
            raise SiteError(f"{where}.name must be a lowercase slug")
        if name in node_names:
            raise SiteError(f"duplicate node name: {name}")
        node_names.add(name)
        node_by_name[name] = node
        roles = _list(node, "roles", where)
        if not roles or not all(isinstance(r, str) and r for r in roles):
            raise SiteError(f"{where}.roles must be a non-empty list of strings")
        addresses = _mapping(node.get("addresses", {}), f"{where}.addresses")
        _reject_unknown(
            addresses,
            {"lan", "fips", "public", "ssh_port"},
            f"{where}.addresses",
        )
        if not addresses:
            raise SiteError(f"{where}.addresses must not be empty")
        _addresses(addresses, where)
        if "dhcp" in node:
            _dhcp(node["dhcp"], f"{where}.dhcp")
        if "ssh" in node:
            ssh = _mapping(node["ssh"], f"{where}.ssh")
            _reject_unknown(
                ssh,
                {"user", "port", "key", "password", "private_key", "secret_ref"},
                f"{where}.ssh",
            )

    wan_legs = _list(spec, "wan_legs", required=False)
    leg_ids: set[str] = set()
    for index, leg in enumerate(wan_legs):
        where = f"spec.wan_legs[{index}]"
        leg = _mapping(leg, where)
        _reject_unknown(
            leg,
            {
                "id",
                "node",
                "device",
                "kind",
                "upstream",
                "proto",
                "routing",
                "mptcp",
                "cost",
                "extensions",
            },
            where,
        )
        _require(leg, "id", "node", "device", "kind", "upstream")
        lid = leg["id"]
        if not _name(lid):
            raise SiteError(f"{where}.id must be a lowercase slug")
        if lid in leg_ids:
            raise SiteError(f"duplicate wan leg id: {lid}")
        leg_ids.add(lid)
        if leg["node"] not in node_by_name:
            raise SiteError(f"{where}.node references unknown node {leg['node']!r}")
        if leg["kind"] not in WAN_KINDS:
            raise SiteError(f"{where}.kind must be one of {sorted(WAN_KINDS)}")
        if leg.get("proto", "dhcp") not in WAN_PROTOS:
            raise SiteError(f"{where}.proto must be one of {sorted(WAN_PROTOS)}")
        if "routing" in leg:
            routing = _mapping(leg["routing"], f"{where}.routing")
            _reject_unknown(routing, {"table", "metric"}, f"{where}.routing")
        mptcp = _mapping(leg.get("mptcp", {}), f"{where}.mptcp")
        _reject_unknown(mptcp, {"multipath", "backup"}, f"{where}.mptcp")
        for key in ("multipath", "backup"):
            if key in mptcp and not isinstance(mptcp[key], bool):
                raise SiteError(f"{where}.mptcp.{key} must be a boolean")
        cost = _mapping(leg.get("cost", {}), f"{where}.cost")
        _reject_unknown(
            cost,
            {"model", "price_msat_per_byte", "paid", "currency", "budget_msat"},
            f"{where}.cost",
        )
        model = cost.get("model", "free")
        if model not in COST_MODELS:
            raise SiteError(f"{where}.cost.model must be one of {sorted(COST_MODELS)}")
        price = cost.get("price_msat_per_byte", 0)
        if not isinstance(price, (int, float)) or price < 0:
            raise SiteError(f"{where}.cost.price_msat_per_byte must be >= 0")
        if "paid" in cost and not isinstance(cost["paid"], bool):
            raise SiteError(f"{where}.cost.paid must be a boolean")
        if mptcp.get("backup") and model == "free" and cost.get("paid"):
            raise SiteError(
                f"{where}: a free leg cannot be marked paid; set cost.paid=false"
            )

    for index, bond in enumerate(_list(spec, "bonds", required=False)):
        where = f"spec.bonds[{index}]"
        bond = _mapping(bond, where)
        _reject_unknown(bond, {"client", "server", "tunnel", "extensions"}, where)
        _require(bond, "client", "server")
        for key in ("client", "server"):
            if bond[key] not in node_by_name:
                raise SiteError(f"{where}.{key} references unknown node {bond[key]!r}")

    if "observability" in spec:
        obs = _mapping(spec["observability"], "spec.observability")
        _reject_unknown(
            obs,
            {
                "host",
                "access",
                "public_hostname",
                "dns_target",
                "dns_ttl",
                "dns_proxied",
                "edge_host",
                "edge_upstream",
                "anonymous_viewer",
                "public_admin",
                "retention",
                "scrape_source",
                "allowed_sources",
                "mt6000_exporter_port",
                "mt6000_exporter_target",
                "mt6000_exporter_node",
                "vps_exporter_tunnel_port",
                "node_exporter_port",
                "fleet_exporter_port",
                "labgrid_exporter_tunnel_port",
                "labgrid_node",
                "topology_exporter_target",
                "topology_node",
                "solix_exporter_target",
                "solix_node",
                "solix_ui_root",
                "canary_nodes",
                "canary_interval_s",
                "alert_manager",
                "alert_user",
                "alert_topic",
                "mt6000_tunnel",
                "tls_pending_until",
            },
            "spec.observability",
        )
        if "host" in obs and obs["host"] not in node_by_name:
            raise SiteError(f"spec.observability.host references unknown node {obs['host']!r}")
        if "edge_host" in obs and obs["edge_host"] not in node_by_name:
            raise SiteError(
                f"spec.observability.edge_host references unknown node {obs['edge_host']!r}"
            )
        access = obs.get("access", "fips")
        if access not in ACCESS_MODES:
            raise SiteError(
                f"spec.observability.access must be one of {sorted(ACCESS_MODES)}"
            )
        if access in {"public-http", "public-tls"}:
            hostname = obs.get("public_hostname", "")
            if not DNS_NAME_RE.match(hostname):
                raise SiteError(
                    "spec.observability.public_hostname must be a DNS name for public access"
                )
        for key in ("anonymous_viewer", "public_admin", "dns_proxied"):
            if key in obs and not isinstance(obs[key], bool):
                raise SiteError(f"spec.observability.{key} must be a boolean")
        if "dns_target" in obs:
            _ip(obs["dns_target"], "spec.observability.dns_target")
        if "dns_ttl" in obs:
            ttl = obs["dns_ttl"]
            if not isinstance(ttl, int) or ttl < 1:
                raise SiteError("spec.observability.dns_ttl must be >= 1")
        if "allowed_sources" in obs:
            if not isinstance(obs["allowed_sources"], list):
                raise SiteError("spec.observability.allowed_sources must be a list")
            for source in obs["allowed_sources"]:
                _ip(source, "spec.observability.allowed_sources")
        if "scrape_source" in obs:
            _ip(obs["scrape_source"], "spec.observability.scrape_source")
        if "topology_exporter_target" in obs:
            target = obs["topology_exporter_target"]
            if not isinstance(target, str) or not target.strip():
                raise SiteError("spec.observability.topology_exporter_target must be a host:port string")
        for key in ("solix_exporter_target", "solix_node", "solix_ui_root"):
            if key in obs and (not isinstance(obs[key], str) or not obs[key].strip()):
                raise SiteError(f"spec.observability.{key} must be a non-empty string")
        if "solix_ui_root" in obs and not str(obs["solix_ui_root"]).startswith("/"):
            raise SiteError("spec.observability.solix_ui_root must be an absolute path")
        for key in ("mt6000_exporter_target", "mt6000_exporter_node"):
            if key in obs and (not isinstance(obs[key], str) or not obs[key].strip()):
                raise SiteError(f"spec.observability.{key} must be a non-empty string")
        if "fleet_exporter_port" in obs:
            port = obs["fleet_exporter_port"]
            if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
                raise SiteError("spec.observability.fleet_exporter_port must be 1..65535")
        if "canary_nodes" in obs:
            nodes = obs["canary_nodes"]
            if not isinstance(nodes, list) or not all(
                isinstance(n, str) and n.strip() for n in nodes
            ):
                raise SiteError(
                    "spec.observability.canary_nodes must be a list of strings"
                )
        if "canary_interval_s" in obs:
            interval = obs["canary_interval_s"]
            if not isinstance(interval, int) or interval < 30:
                raise SiteError(
                    "spec.observability.canary_interval_s must be an integer >= 30"
                )
        if "mt6000_tunnel" in obs:
            tunnel = _mapping(
                obs["mt6000_tunnel"], "spec.observability.mt6000_tunnel"
            )
            _reject_unknown(
                tunnel,
                {
                    "enabled",
                    "host",
                    "port",
                    "user",
                    "key",
                    "remote_host",
                    "local_port",
                    "remote_port",
                },
                "spec.observability.mt6000_tunnel",
            )
            if "enabled" in tunnel and not isinstance(tunnel["enabled"], bool):
                raise SiteError(
                    "spec.observability.mt6000_tunnel.enabled must be a boolean"
                )
            for key in ("port", "local_port", "remote_port"):
                if key in tunnel:
                    value = tunnel[key]
                    if not isinstance(value, int) or not 1 <= value <= 65535:
                        raise SiteError(
                            f"spec.observability.mt6000_tunnel.{key} "
                            "must be 1..65535"
                        )
            for key in ("host", "user", "key", "remote_host"):
                if key in tunnel and not isinstance(tunnel[key], str):
                    raise SiteError(
                        f"spec.observability.mt6000_tunnel.{key} must be a string"
                    )

    if "ingress" in spec:
        ingress = _mapping(spec["ingress"], "spec.ingress")
        _reject_unknown(
            ingress,
            {
                "control_plane",
                "agent",
                "api_host",
                "api_port",
                "exporter_bind",
                "exporter_port",
                "version",
                "services",
                "extensions",
            },
            "spec.ingress",
        )
        for key in ("control_plane", "agent"):
            if key in ingress and ingress[key] not in node_by_name:
                raise SiteError(f"spec.ingress.{key} references unknown node {ingress[key]!r}")
        if "api_port" in ingress:
            port = ingress["api_port"]
            if not isinstance(port, int) or not 1 <= port <= 65535:
                raise SiteError("spec.ingress.api_port must be 1..65535")
        if "exporter_port" in ingress:
            port = ingress["exporter_port"]
            if not isinstance(port, int) or not 1 <= port <= 65535:
                raise SiteError("spec.ingress.exporter_port must be 1..65535")
        for key in ("api_host", "exporter_bind", "version"):
            if key in ingress and not isinstance(ingress[key], str):
                raise SiteError(f"spec.ingress.{key} must be a string")
        service_ids: set[str] = set()
        for index, service in enumerate(_list(ingress, "services", required=False)):
            where = f"spec.ingress.services[{index}]"
            service = _mapping(service, where)
            _reject_unknown(
                service,
                {"id", "type", "priced", "quote", "extensions"},
                where,
            )
            _require(service, "id", "type")
            sid = service["id"]
            if not _name(sid):
                raise SiteError(f"{where}.id must be a lowercase slug")
            if sid in service_ids:
                raise SiteError(f"duplicate ingress service id: {sid}")
            service_ids.add(sid)
            if service["type"] not in SERVICE_TYPES:
                raise SiteError(f"{where}.type must be one of {sorted(SERVICE_TYPES)}")
            if "priced" in service and not isinstance(service["priced"], bool):
                raise SiteError(f"{where}.priced must be a boolean")
            if "quote" in service:
                quote = _mapping(service["quote"], f"{where}.quote")
                _reject_unknown(
                    quote,
                    {"currency", "price_msat_per_byte", "price_msat"},
                    f"{where}.quote",
                )
                if "price_msat_per_byte" in quote and (
                    not isinstance(quote["price_msat_per_byte"], (int, float))
                    or quote["price_msat_per_byte"] < 0
                ):
                    raise SiteError(
                        f"{where}.quote.price_msat_per_byte must be >= 0"
                    )

    _reject_literal_secrets(data)


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------


def render_site(site: dict[str, Any], out_dir: str | Path) -> dict[str, Path]:
    """Render a validated site into deployable files.  Returns the file map."""

    validate_site(site)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    spec = site["spec"]
    nodes = spec["nodes"]
    by_name = {node["name"]: node for node in nodes}
    obs = spec.get("observability", {})
    ingress = spec.get("ingress", {})

    files: dict[str, Path] = {}

    scrape: dict[str, Any] | None = None
    observability_vars: dict[str, Any] = {}
    if obs:
        scrape = _render_scrape(
            nodes, obs, site["metadata"]["name"], ingress
        )
        observability_vars = _render_observability_vars(nodes, obs)

    group_vars = {
        "site": {
            "name": site["metadata"]["name"],
            "apiVersion": site["apiVersion"],
            "domain": spec.get("domain", ""),
        },
        "nodes": nodes,
        "wan_legs": spec.get("wan_legs", []),
        "bonds": spec.get("bonds", []),
        "observability": obs,
        "ingress": ingress,
        **observability_vars,
        **_render_ingress_vars(ingress),
    }
    if scrape is not None:
        group_vars["obs_scrape_config"] = scrape

    files["inventory"] = _write(out / "inventory.ini", _render_inventory(nodes))
    files["group_vars"] = _write(
        out / "group_vars" / "all.yml", _dump(group_vars)
    )
    host_var_dir = out / "host_vars"
    for node in nodes:
        # `name` and `roles` are inventory facts, not Ansible variables; keeping
        # them out of host_vars avoids reserved-name warnings.
        host_vars = {
            key: value
            for key, value in node.items()
            if key not in {"name", "roles"}
        }
        host_vars["site_node_name"] = node["name"]
        host_vars["site_node_roles"] = node.get("roles", [])
        files[f"host_vars/{node['name']}"] = _write(
            host_var_dir / f"{node['name']}.yml", _dump(host_vars)
        )

    if obs and scrape is not None:
        files["scrape"] = _write(out / "observability" / "scrape.yml", _dump(scrape))
        files["caddy"] = _write(
            out / "observability" / "Caddyfile.d" / "site.caddy",
            _render_caddy(byname=by_name, obs=obs),
        )
        files["dashboard_vars"] = _write(
            out / "observability" / "dashboard-vars.json",
            json.dumps(
                {
                    "site": site["metadata"]["name"],
                    "dashboard_uid": "mt6000-bond",
                    "public_url": obs.get("public_hostname", ""),
                    "access": obs.get("access", "fips"),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )
        nft_dir = out / "nft"
        if obs.get("allowed_sources"):
            files["nft_grafana"] = _write(
                nft_dir / "50-observability-grafana.nft", _render_grafana_nft(obs)
            )
        if obs.get("scrape_source"):
            files["nft_exporter"] = _write(
                nft_dir / "50-mt6000-exporter.nft",
                _render_exporter_nft(obs),
            )

    if spec.get("wan_legs"):
        files["exporter"] = _write(
            out / "exporter" / "mt6000.json",
            json.dumps(
                {
                    "legs": spec["wan_legs"],
                    "devices": sorted({leg["device"] for leg in spec["wan_legs"]}),
                    "nodes": sorted(
                        {leg["node"] for leg in spec["wan_legs"]}
                    ),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )

    if ingress.get("services"):
        files["ingress_services"] = _write(
            out / "ingress" / "services.json",
            json.dumps(ingress["services"], indent=2, sort_keys=True) + "\n",
        )

    return files


def _render_inventory(nodes: list[dict[str, Any]]) -> str:
    lines = ["# Rendered by tollgate-ingress site render. Do not edit by hand.", ""]
    lines.append("[all]")
    for node in sorted(nodes, key=lambda n: n["name"]):
        lines.append(_inventory_line(node))
    lines.append("")
    lines.append("[all:vars]")
    lines.append("ansible_python_interpreter=/usr/bin/python3")
    lines.append("")

    groups: dict[str, list[str]] = {}
    for node in nodes:
        for role in node.get("roles", []):
            groups.setdefault(
                ROLE_GROUPS.get(role, role.replace("-", "_")), []
            ).append(node["name"])
    for group in sorted(groups):
        lines.append(f"[{group}]")
        for name in sorted(groups[group]):
            lines.append(name)
        lines.append("")
    return "\n".join(lines)


def _inventory_line(node: dict[str, Any]) -> str:
    addresses = node.get("addresses", {})
    host = addresses.get("public") or addresses.get("lan") or addresses.get("fips")
    user = node.get("ssh", {}).get("user", "debian")
    port = node.get("ssh", {}).get("port") or addresses.get("ssh_port")
    parts = [node["name"], f"ansible_host={host}", f"ansible_user={user}"]
    if port:
        parts.append(f"ansible_port={port}")
    if addresses.get("public"):
        # The controller's ~/.ssh/config may map the node name to a FIPS
        # address or a jump host; a public-address host must use the address in
        # ansible_host directly.
        parts.append('ansible_ssh_common_args="-F /dev/null"')
    return " ".join(parts)


def _render_scrape(
    nodes: list[dict[str, Any]],
    obs: dict[str, Any],
    site_name: str,
    ingress: dict[str, Any] | None = None,
) -> dict[str, Any]:
    by_name = {node["name"]: node for node in nodes}
    exporter_nodes = [
        node
        for node in nodes
        if "bond-exporter" in node.get("roles", [])
    ]
    exporter_target = ""
    exporter_node = ""
    if exporter_nodes:
        exporter_node = exporter_nodes[0]["name"]
        addr = exporter_nodes[0]["addresses"].get("fips") or exporter_nodes[0][
            "addresses"
        ].get("lan")
        port = obs.get("mt6000_exporter_port", 9101)
        tunnel = obs.get("mt6000_tunnel", {})
        if obs.get("mt6000_exporter_target"):
            exporter_target = obs["mt6000_exporter_target"]
            exporter_node = obs.get("mt6000_exporter_node", exporter_node)
        elif tunnel.get("enabled"):
            # The exporter node is behind NAT; reach it over the reverse tunnel
            # rather than depending on an ad-hoc FIPS peer path.
            exporter_target = (
                f"127.0.0.1:{tunnel.get('local_port', 19101)}"
            )
        else:
            exporter_target = _bracket_target(addr, port)

    obs_node = by_name.get(obs.get("host", ""), {})
    labels = {
        "stack": "observability",
        "site": site_name,
    }
    scrape_configs: list[dict[str, Any]] = []
    if exporter_target:
        scrape_configs.append(
            {
                "job_name": "mt6000",
                "metrics_path": "/metrics",
                "scrape_timeout": "20s",
                "static_configs": [
                    {
                        "targets": [exporter_target],
                        "labels": {
                            **labels,
                            "node": exporter_node,
                            "role": "mt6000-bond",
                        },
                    }
                ],
            }
        )
    scrape_configs.append(
        {
            "job_name": "vps",
            "static_configs": [
                {
                    "targets": [f"127.0.0.1:{obs.get('vps_exporter_tunnel_port', 19100)}"],
                    "labels": {
                        **labels,
                        "node": "bond-server",
                        "role": "bonding-server",
                    },
                }
            ],
        }
    )
    scrape_configs.append(
        {
            "job_name": "node",
            "static_configs": [
                {
                    "targets": [f"127.0.0.1:{obs.get('node_exporter_port', 9190)}"],
                    "labels": {
                        **labels,
                        "node": obs_node.get("name", "observability"),
                        "role": "observability",
                    },
                }
            ],
        }
    )
    if ingress:
        scrape_configs.append(
            {
                "job_name": "ingress",
                "static_configs": [
                    {
                        "targets": [
                            f"127.0.0.1:{ingress.get('exporter_port', 9102)}"
                        ],
                        "labels": {
                            **labels,
                            "node": ingress.get("control_plane", "ingress"),
                            "role": "ingress-control",
                        },
                    }
                ],
            }
        )
    # Labgrid bench (x280 serial fleet): the metrics exporter on x280 is
    # reached through a loopback tunnel on the observability host. The job is
    # rendered here, not hand-added to scrape.yml, so a converge keeps it and
    # its reachability probe (which can take a PROBE_TIMEOUT per dead place).
    scrape_configs.append(
        {
            "job_name": "labgrid",
            "metrics_path": "/metrics",
            "scrape_timeout": "20s",
            "static_configs": [
                {
                    "targets": [
                        "127.0.0.1:"
                        f"{obs.get('labgrid_exporter_tunnel_port', 19102)}"
                    ],
                    "labels": {
                        **labels,
                        "node": obs.get("labgrid_node", "x280"),
                        "role": "labgrid-bench",
                    },
                }
            ],
        }
    )
    if obs.get("topology_exporter_target"):
        scrape_configs.append(
            {
                "job_name": "hermes-topology",
                "metrics_path": "/metrics",
                "scrape_timeout": "20s",
                "static_configs": [
                    {
                        "targets": [obs["topology_exporter_target"]],
                        "labels": {
                            **labels,
                            "node": obs.get("topology_node", "cobrador"),
                            "role": "network-topology",
                        },
                    }
                ],
            }
        )
    if obs.get("solix_exporter_target"):
        scrape_configs.append(
            {
                "job_name": "hermes-solix",
                "metrics_path": "/metrics",
                "scrape_timeout": "20s",
                "static_configs": [
                    {
                        "targets": [obs["solix_exporter_target"]],
                        "labels": {
                            **labels,
                            "node": obs.get("solix_node", "x280"),
                            "role": "solix-c1000",
                        },
                    }
                ],
            }
        )
    if "fleet_exporter_port" in obs:
        scrape_configs.append(
            {
                "job_name": "hermes-fleet",
                "metrics_path": "/metrics",
                "scrape_timeout": "20s",
                # The exporter carries its own per-node `node` label; keep it
                # instead of letting the target label collapse every series
                # onto the observability host.
                "honor_labels": True,
                "static_configs": [
                    {
                        "targets": [
                            f"127.0.0.1:{obs['fleet_exporter_port']}"
                        ],
                        "labels": {
                            **labels,
                            "node": obs_node.get("name", "observability"),
                            "role": "fleet-health",
                        },
                    }
                ],
            }
        )
    return {"scrape_configs": scrape_configs}


def _render_ingress_vars(ingress: dict[str, Any]) -> dict[str, Any]:
    if not ingress:
        return {}
    return {
        "ingress_api_host": ingress.get("api_host", "127.0.0.1"),
        "ingress_api_port": ingress.get("api_port", 8100),
        "ingress_exporter_bind": ingress.get("exporter_bind", "127.0.0.1"),
        "ingress_exporter_port": ingress.get("exporter_port", 9102),
        "ingress_version": ingress.get("version", "main"),
    }


def _render_observability_vars(
    nodes: list[dict[str, Any]], obs: dict[str, Any]
) -> dict[str, Any]:
    by_role: dict[str, dict[str, Any]] = {}
    for node in nodes:
        for role in node.get("roles", []):
            by_role.setdefault(role, node)

    server = by_role.get("bond-server", {})
    server_addr = server.get("addresses", {})
    server_ssh = server.get("ssh", {})
    access = obs.get("access", "fips")
    hostname = obs.get("public_hostname", "")

    if access == "public-tls":
        root_url = f"https://{hostname}"
    elif access == "public-http":
        root_url = f"http://{hostname}"
    elif access == "fips":
        obs_node = by_role.get("observability", {})
        fips = obs_node.get("addresses", {}).get("fips", "127.0.0.1")
        root_url = f"http://[{fips}]:3000" if ":" in fips else f"http://{fips}:3000"
    else:
        root_url = "http://127.0.0.1:3000"

    tunnel = obs.get("mt6000_tunnel", {})
    return {
        "obs_access": access,
        "obs_public_hostname": hostname,
        "obs_anonymous_viewer": obs.get("anonymous_viewer", True),
        "obs_grafana_root_url": root_url,
        "obs_allowed_sources": obs.get("allowed_sources", []),
        "obs_mt6000_tunnel_enabled": bool(tunnel.get("enabled")),
        "obs_mt6000_tunnel_host": tunnel.get("host", "127.0.0.1"),
        "obs_mt6000_tunnel_port": tunnel.get("port", 2222),
        "obs_mt6000_tunnel_user": tunnel.get("user", ""),
        "obs_mt6000_tunnel_key": tunnel.get("key", "/home/debian/.ssh/id_fleet"),
        "obs_mt6000_tunnel_remote_host": _bracket_host(
            tunnel.get("remote_host", "127.0.0.1")
        ),
        "obs_mt6000_tunnel_local_port": tunnel.get("local_port", 19101),
        "obs_mt6000_tunnel_remote_port": tunnel.get("remote_port", 9101),
        "obs_vps_host": (
            server_addr.get("public") or server_addr.get("fips") or ""
        ),
        "obs_vps_ssh_port": (
            server_ssh.get("port")
            or server_addr.get("ssh_port")
            or 22
        ),
        "obs_vps_user": server_ssh.get("user", "debian"),
        "obs_vps_ssh_key": server_ssh.get("key", "/home/debian/.ssh/id_fleet"),
        "obs_canary_nodes": obs.get("canary_nodes", []),
        "obs_canary_interval_s": obs.get("canary_interval_s", 120),
        "obs_alert_manager_host": obs.get("alert_manager", ""),
        "obs_alert_manager_user": obs.get("alert_user", ""),
        "obs_alert_topic": obs.get("alert_topic", "grafana-fleet-canary"),
    }


def _render_caddy(*, byname: dict[str, dict[str, Any]], obs: dict[str, Any]) -> str:
    access = obs.get("access", "fips")
    hostname = obs.get("public_hostname", "")
    upstream = obs.get("edge_upstream", "127.0.0.1:3000")
    if access not in {"public-http", "public-tls"}:
        return (
            "# No public Caddy site: spec.observability.access is "
            f"{access!r}.\n"
        )

    blocked = (
        "/login /login/* /logout /logout/* /admin /admin/* "
        "/api/login /api/admin /api/admin/* /api/signup "
        "/api/user/password /api/user/using/*"
    )
    solix_ui_root = obs.get("solix_ui_root", "")

    def _site(address: str, hsts: bool) -> list[str]:
        header = [
            '\t\tX-Content-Type-Options "nosniff"',
            '\t\tReferrer-Policy "strict-origin-when-cross-origin"',
            "\t\t-Server",
        ]
        if hsts:
            header.insert(
                0,
                '\t\tStrict-Transport-Security '
                '"max-age=31536000; includeSubDomains"',
            )
        solix_route = []
        if solix_ui_root:
            solix_route = [
                "\t# Anker SOLIX C1000 ContextVM control UI (static; no secrets).",
                "\thandle_path /solix/* {",
                f"\t\troot * {solix_ui_root}",
                "\t\tfile_server",
                "\t}",
            ]
        return [
            f"{address} {{",
            "\tencode gzip",
            *solix_route,
            f"\t@blocked path {blocked}",
            "\thandle @blocked {",
            "\t\trespond 404",
            "\t}",
            "\thandle {",
            f"\t\treverse_proxy {upstream}",
            "\t}",
            "\theader {",
            *header,
            "\t}",
            "}",
            "",
        ]

    lines = ["# Rendered by tollgate-ingress site render. Do not edit by hand."]
    if access == "public-tls":
        # Keep an explicit HTTP companion: the endpoint is non-sensitive and
        # the contract expects both schemes to answer. The HTTPS block carries
        # HSTS and is the canonical URL.
        lines.extend(_site(f"http://{hostname}", hsts=False))
        lines.extend(_site(hostname, hsts=True))
    else:
        lines.extend(_site(f"http://{hostname}", hsts=False))
    return "\n".join(lines)


def _render_grafana_nft(obs: dict[str, Any]) -> str:
    lines = [
        "# Rendered by tollgate-ingress site render.",
        "# FIPS ingress allowlist for Grafana.",
    ]
    for source in obs.get("allowed_sources", []):
        lines.append(
            f"ip6 saddr {source}/128 tcp dport 3000 ct state new accept"
        )
    return "\n".join(lines) + "\n"


def _render_exporter_nft(obs: dict[str, Any]) -> str:
    return (
        "# Rendered by tollgate-ingress site render.\n"
        "# FIPS ingress allowlist for the MT6000 exporter.\n"
        f"ip6 saddr {obs['scrape_source']}/128 tcp dport "
        f"{obs.get('mt6000_exporter_port', 9101)} ct state new accept\n"
    )


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _dump(value: Any) -> str:
    if yaml is None:  # pragma: no cover
        return json.dumps(value, indent=2, sort_keys=True) + "\n"
    return yaml.safe_dump(value, sort_keys=True)


def _bracket_host(host: str) -> str:
    return f"[{host}]" if ":" in str(host) else str(host)


def _bracket_target(host: str, port: int | str) -> str:
    if ":" in str(host):
        return f"[{host}]:{port}"
    return f"{host}:{port}"


def _mapping(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SiteError(f"{where} must be a mapping")
    return value


def _list(
    obj: dict[str, Any], key: str, where: str | None = None, required: bool = True
) -> list[Any]:
    where = where or key
    if key not in obj:
        if required:
            raise SiteError(f"{where} is required")
        return []
    value = obj[key]
    if not isinstance(value, list):
        raise SiteError(f"{where} must be a list")
    return value


def _require(obj: dict[str, Any], *keys: str) -> None:
    for key in keys:
        if key not in obj:
            raise SiteError(f"missing required key: {key}")


def _reject_unknown(obj: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(obj) - allowed)
    if unknown:
        raise SiteError(f"{where}: unknown key(s): {', '.join(unknown)}")


def _name(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[a-z0-9][a-z0-9-]*", value))


def _ip(value: Any, where: str) -> None:
    if not isinstance(value, str):
        raise SiteError(f"{where} must be an IP address string")
    try:
        ipaddress.ip_address(value)
    except ValueError as exc:
        raise SiteError(f"{where} is not an IP address: {value}") from exc


def _addresses(addresses: dict[str, Any], where: str) -> None:
    for key in ("lan", "fips", "public"):
        if key in addresses:
            _ip(addresses[key], f"{where}.addresses.{key}")
    if "ssh_port" in addresses:
        port = addresses["ssh_port"]
        if not isinstance(port, int) or not (1 <= port <= 65535):
            raise SiteError(f"{where}.addresses.ssh_port must be 1..65535")


def _dhcp(dhcp: Any, where: str) -> None:
    dhcp = _mapping(dhcp, where)
    _reject_unknown(dhcp, {"interface", "range", "reservations"}, where)
    if "range" not in dhcp:
        raise SiteError(f"{where}.range is required")
    match = re.fullmatch(r"(?P<start>\d+)-(?P<end>\d+)", str(dhcp["range"]))
    if not match:
        raise SiteError(f"{where}.range must look like 100-249")
    if int(match.group("start")) > int(match.group("end")):
        raise SiteError(f"{where}.range start must be <= end")
    for index, reservation in enumerate(dhcp.get("reservations", []) or []):
        rwhere = f"{where}.reservations[{index}]"
        reservation = _mapping(reservation, rwhere)
        _reject_unknown(reservation, {"name", "mac", "ip"}, rwhere)
        _require(reservation, "name", "ip")
        if not re.fullmatch(r"[0-9a-fA-F:]{17}", str(reservation.get("mac", ""))):
            raise SiteError(f"{rwhere}.mac must be a MAC address")


def _reject_literal_secrets(value: Any, path: str = "") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else key
            if SECRET_KEY_RE.search(str(key)) and isinstance(child, str):
                if child and not child.startswith(SECRET_REF_PREFIXES):
                    raise SiteError(
                        f"{child_path}: secrets must be references "
                        f"({', '.join(SECRET_REF_PREFIXES)}), not literals"
                    )
            _reject_literal_secrets(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_literal_secrets(child, f"{path}[{index}]")
