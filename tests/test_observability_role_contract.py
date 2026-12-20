"""Contract tests for the generic observability role and dashboard."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/observability"
DASHBOARD = ROOT / "dashboards/mt6000-bond.json"
ROLE_DASHBOARD = (
    ROLE / "files/grafana/provisioning/dashboards/json/mt6000-bond.json"
)


def test_dashboard_is_valid_and_provisionable():
    data = json.loads(DASHBOARD.read_text())
    assert data["uid"] == "mt6000-bond"
    assert data["title"] == "MT6000 Multi-WAN Bond"
    assert len(data["panels"]) == 32
    titles = {panel["title"] for panel in data["panels"]}
    for needle in (
        "Links down",
        "Active WANs (of 3)",
        "Total RX (Mbit/s)",
        "Total TX (Mbit/s)",
        "Transferred (range)",
        "Client headroom",
        "MPTCP endpoints",
        "Scrape health",
        "Link status, share and health",
        "Total aggregate throughput (Mbit/s)",
        "Per-link share (RX %)",
        "Per-link RX (Mbit/s)",
        "Per-link TX (Mbit/s)",
        "Per-leg latency (ms)",
        "Per-leg loss (%)",
        "Link rate (Mbit/s)",
        "Client AP PHY (Mbit/s)",
        "MT6000 CPU",
        "VPS CPU",
        "Scrape / mesh health",
        "Telemetry age",
    ):
        assert needle in titles, needle
    for panel in data["panels"]:
        if panel["type"] in {"row", "canvas"}:
            continue
        assert panel["datasource"]["uid"] == "victoriametrics"
        assert panel["targets"], panel["title"]
    text = json.dumps(data)
    assert "[fd36:" not in text
    exprs = [
        target["expr"]
        for panel in data["panels"]
        for target in panel.get("targets", [])
        if "expr" in target
    ]
    assert all('instance="127.0.0.1:19101"' not in expr for expr in exprs)
    assert any('job="mt6000"' in expr for expr in exprs)


def test_topology_canvas_is_live_and_binds_every_element():
    data = json.loads(DASHBOARD.read_text())
    canvas = [p for p in data["panels"] if p["id"] == 76]
    assert canvas, "Network topology canvas panel missing"
    panel = canvas[0]
    assert panel["type"] == "canvas"
    assert "Network topology" in panel["title"]
    elements = panel["options"]["root"]["elements"]
    names = {e["name"] for e in elements}
    for needed in (
        "mt6000", "enterssid", "stargate", "nr7101", "bond-server",
        "hermes-lan", "tollgate-9bd4", "tollgate-we84", "x280-lan98",
        "x280-lan63",
    ):
        assert needed in names, needed
    # Every element's background colour comes from a live field; every
    # connection's colour too. Inactive (0) -> dark-gray, active (1) -> green.
    for e in elements:
        assert e["background"]["color"].get("field"), e["name"]
    fields = {e["background"]["color"]["field"] for e in elements}
    for e in elements:
        for c in e.get("connections", []):
            assert c["color"].get("field"), (e["name"], c.get("targetName"))
            fields.add(c["color"]["field"])
    expr = panel["targets"][0]["expr"]
    assert "hermes_topology_node_up" in expr
    assert "hermes_topology_edge_up" in expr
    steps = panel["fieldConfig"]["defaults"]["thresholds"]["steps"]
    assert steps[1]["value"] == 1 and steps[1]["color"] == "green"
    assert steps[0]["color"] == "dark-gray"
    # transforms turn the instant vector into one column per element
    tids = [t["id"] for t in panel["transformations"]]
    assert "labelsToFields" in tids and "merge" in tids and "groupingToMatrix" in tids
    assert tids.index("labelsToFields") < tids.index("merge") < tids.index("groupingToMatrix")
    # The canvas sits at the top (a topology row precedes it)
    assert any(r["type"] == "row" and r["title"] == "Network topology" for r in data["panels"])


def test_role_dashboard_matches_the_canonical_copy():
    assert ROLE_DASHBOARD.is_file()
    assert ROLE_DASHBOARD.read_text() == DASHBOARD.read_text()


def test_compose_is_loopback_bound_and_anonymous_capable():
    compose = (ROLE / "files/docker-compose.yml").read_text()
    assert "network_mode: host" in compose
    assert "-httpListenAddr=127.0.0.1:8428" in compose
    assert "-enableTCP6" in compose
    assert 'GF_AUTH_ANONYMOUS_ENABLED: "${OBS_ANONYMOUS_VIEWER:-true}"' in compose
    assert 'GF_SERVER_ROOT_URL: "${OBS_GRAFANA_ROOT_URL:-http://127.0.0.1:3000}"' in compose
    assert "OBS_BIND_ADDRESS:?loopback bind is mandatory" in compose
    assert "0.0.0.0:8428" not in compose
    assert "0.0.0.0:3000" not in compose


def test_tasks_are_site_driven():
    tasks = (ROLE / "tasks/main.yml").read_text()
    assert "scrape.yml.j2" in tasks
    assert "50-grafana-fips.nft.j2" in tasks
    assert "loop: \"{{ obs_allowed_sources }}\"" in tasks
    assert "grafana/provisioning/dashboards/json/" in tasks
    assert "mt6000-exporter-tunnel.service.j2" in tasks
    assert "Retire the legacy MT6000 exporter tunnel" in tasks
    assert "docker_compose_v2" in tasks
    # No site-specific address may be baked into the generic role.
    for needle in ("fd36:", "fdb8:", "192.168.50.", "23.182.128.219"):
        assert needle not in tasks, needle


def test_templates_are_parameterised():
    scrape = (ROLE / "templates/scrape.yml.j2").read_text()
    assert "obs_scrape_config" in scrape
    tunnel = (ROLE / "templates/mt6000-exporter-tunnel.service.j2").read_text()
    assert "obs_mt6000_tunnel_local_port" in tunnel
    assert "obs_mt6000_tunnel_remote_host" in tunnel
    assert "obs_mt6000_tunnel_key" in tunnel
    fips = (ROLE / "templates/50-grafana-fips.nft.j2").read_text()
    assert "obs_allowed_sources" in fips
    env = (ROLE / "templates/env.j2").read_text()
    assert "OBS_ANONYMOUS_VIEWER" in env
    assert "OBS_GRAFANA_ROOT_URL" in env


def test_defaults_have_no_site_addresses():
    defaults = (ROLE / "defaults/main.yml").read_text()
    for needle in ("fd36:", "fdb8:", "192.168.50.", "23.182.128.219"):
        assert needle not in defaults, needle
    assert "obs_allowed_sources: []" in defaults


def test_playbook_and_docs_exist():
    assert (ROOT / "ansible/playbooks/observability.yml").is_file()
    playbook = (ROOT / "ansible/playbooks/observability.yml").read_text()
    assert "hosts: observability" in playbook
    assert "role: observability" in playbook or "- observability" in playbook
    assert (ROOT / "sites/hermes/site.yaml").is_file()
    assert (ROOT / "sites/example/site.yaml").is_file()


DASHBOARD2 = ROOT / "dashboards/fleet-canaries.json"
ROLE_DASHBOARD2 = (
    ROLE / "files/grafana/provisioning/dashboards/json/fleet-canaries.json"
)


def test_fleet_canaries_dashboard_is_valid_and_provisionable():
    data = json.loads(DASHBOARD2.read_text())
    assert data["uid"] == "fleet-canaries"
    assert data["title"] == "Fleet canaries"
    titles = {panel["title"] for panel in data["panels"]}
    for needle in (
        "Egress DNS canary",
        "OMR auth canary",
        "Canary collector",
        "Unreachable canary nodes",
        "Per-node DNS canary",
        "Per-node OMR canary",
        "Canary history",
    ):
        assert needle in titles, needle
    for panel in data["panels"]:
        if panel["type"] == "row":
            continue
        assert panel["datasource"]["uid"] == "victoriametrics"
        assert panel["targets"], panel["title"]
    assert ROLE_DASHBOARD2.is_file()
    assert ROLE_DASHBOARD2.read_text() == DASHBOARD2.read_text()


def test_canary_collector_and_textfile_are_wired():
    compose = (ROLE / "files/docker-compose.yml").read_text()
    assert "--collector.textfile.directory=/textfile" in compose
    assert "textfile:/textfile:ro" in compose
    tasks = (ROLE / "tasks/main.yml").read_text()
    assert "fleet_canary_metrics.py" in tasks
    assert "hermes-fleet-canary-metrics.timer" in tasks
    assert "obs_canary_textfile_dir" in tasks
    assert "grafana/provisioning/alerting/" in tasks
    defaults = (ROLE / "defaults/main.yml").read_text()
    assert "obs_canary_nodes: []" in defaults
    assert "obs_canary_interval_s: 120" in defaults


def test_fleet_canary_alert_rules_are_provisioned():
    alert = (
        ROLE / "files/grafana/provisioning/alerting/fleet-canaries.yml"
    ).read_text()
    for needle in (
        "hermes-egress-dns-canary",
        "hermes-omr-auth-canary",
        "hermes-fleet-canary-collector",
        "victoriametrics",
        "noDataState: Alerting",
    ):
        assert needle in alert, needle


def test_site_renders_canary_nodes():
    site = (ROOT / "sites/hermes/site.yaml").read_text()
    assert "canary_nodes:" in site
    assert "canary_interval_s:" in site
    schema = (ROOT / "schema/site.schema.json").read_text()
    assert '"canary_nodes"' in schema
    assert '"canary_interval_s"' in schema
    src = (ROOT / "src/tollgate_ingress/site.py").read_text()
    assert "obs_canary_nodes" in src
    assert "obs_canary_interval_s" in src


def test_grafana_alert_relay_is_wired():
    tasks = (ROLE / "tasks/main.yml").read_text()
    assert "grafana_alert_relay.py" in tasks
    assert "contact-points.yml.j2" in tasks
    assert "notification-policies.yml" in tasks
    assert "grafana-alert-relay.service" in tasks
    defaults = (ROLE / "defaults/main.yml").read_text()
    assert "obs_alert_relay_enabled: true" in defaults
    assert "obs_alert_manager_host:" in defaults
    relay = (ROLE / "files/grafana_alert_relay.py").read_text()
    assert "operator_alert.py" in relay
    assert "format_alert" in relay


def test_site_renders_alert_manager():
    site = (ROOT / "sites/hermes/site.yaml").read_text()
    assert "alert_manager: cobrador" in site
    assert "alert_user: c03rad0r" in site
    schema = (ROOT / "schema/site.schema.json").read_text()
    assert '"alert_manager"' in schema
    assert '"alert_topic"' in schema
    src = (ROOT / "src/tollgate_ingress/site.py").read_text()
    assert "obs_alert_manager_host" in src
    assert "obs_alert_topic" in src


def test_contact_and_notification_policy_are_provisioned():
    contact = (ROLE / "templates/contact-points.yml.j2").read_text()
    assert "operator-nostr" in contact
    assert "127.0.0.1:{{ obs_alert_relay_port }}/grafana" in contact
    policy = (
        ROLE / "files/grafana/provisioning/alerting/notification-policies.yml"
    ).read_text()
    assert "operator-nostr" in policy
    assert "severity = warning" in policy
