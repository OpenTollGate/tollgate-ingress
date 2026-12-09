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
    assert len(data["panels"]) == 29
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
    ):
        assert needle in titles, needle
    for panel in data["panels"]:
        if panel["type"] in {"row", "canvas"}:
            continue
        assert panel["datasource"]["uid"] == "victoriametrics"
        assert panel["targets"], panel["title"]
    text = json.dumps(data)
    assert "[fd36:" not in text
    assert "127.0.0.1:19101" in text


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
