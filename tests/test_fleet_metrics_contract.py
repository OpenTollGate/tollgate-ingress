"""Contract tests for fleet + router scrape coverage and dashboards."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from tollgate_ingress.site import load_site, render_site

ROOT = Path(__file__).resolve().parents[1]
HERMES = ROOT / "sites/hermes/site.yaml"
DASH = ROOT / "dashboards"


def _rendered(tmp_path):
    files = render_site(load_site(HERMES), tmp_path)
    scrape = yaml.safe_load(files["scrape"].read_text())
    return files, {j["job_name"]: j for j in scrape["scrape_configs"]}, tmp_path


def test_fleet_job_covers_every_node_exporter_node(tmp_path):
    _files, jobs, out = _rendered(tmp_path)
    assert "fleet" in jobs, "fleet scrape job missing"
    targets = {
        t
        for static in jobs["fleet"]["static_configs"]
        for t in static["targets"]
    }
    # every node that carries the node-exporter role is scraped on :9190 over FIPS
    site = load_site(HERMES)
    expected = {
        f"[{n['addresses']['fips']}]:9190"
        for n in site["spec"]["nodes"]
        if "node-exporter" in n["roles"]
    }
    assert expected, "no node-exporter nodes in the site document"
    assert targets == expected
    labels = [static["labels"] for static in jobs["fleet"]["static_configs"]]
    assert all(lb["role"] == "fleet-node" for lb in labels)
    assert {lb["node"] for lb in labels} >= {"x280", "dq05", "cobrador"}


def test_fleet_job_has_no_public_or_loopback_duplicates(tmp_path):
    _f, jobs, _o = _rendered(tmp_path)
    for static in jobs["fleet"]["static_configs"]:
        for t in static["targets"]:
            assert t.startswith("["), f"target must be a bracketed IPv6 FIPS address, got {t}"
            assert "127.0.0.1" not in t


def test_router_job_and_router_inventory_are_rendered(tmp_path):
    files, jobs, _out = _rendered(tmp_path)
    assert "routers" in jobs, "router scrape job missing"
    target = jobs["routers"]["static_configs"][0]["targets"][0]
    assert jobs["routers"]["static_configs"][0]["labels"]["role"] == "router-lab"
    assert target.endswith(":9103")

    inv = yaml.safe_load(files["router_inventory"].read_text())
    names = {r["name"] for r in inv["routers"]}
    # the labgrid-managed routers plus the two production routers
    assert {"mt6000", "nr7101", "gl-mt3000", "comfast", "archy-vm",
            "tollgate-af92", "tollgate-d8ba"} <= names
    by_name = {r["name"]: r for r in inv["routers"]}
    assert by_name["mt6000"]["address"] == "192.168.50.1"
    assert by_name["gl-mt3000"]["labgrid"] is True
    assert by_name["nr7101"]["labgrid"] is False


def test_dashboards_are_valid_and_provisioned(tmp_path):
    fleet = json.loads((DASH / "fleet-inventory.json").read_text())
    routers = json.loads((DASH / "routers.json").read_text())
    for dash in (fleet, routers):
        assert dash["uid"] and dash["title"] and dash["panels"]
        assert dash["schemaVersion"] >= 39
    assert fleet["uid"] != routers["uid"]
    # every panel must carry at least one query expression
    for dash in (fleet, routers):
        for panel in dash["panels"]:
            if panel["type"] == "row":
                continue
            # text/row panels carry no query; anything that plots must.
            if panel["type"] in {"row", "text"}:
                continue
            assert panel.get("targets"), panel["title"]
            assert panel["targets"][0]["expr"]

    fleet_exprs = " ".join(
        t["expr"] for p in fleet["panels"] for t in p.get("targets", [])
    )
    # Until the fleet job is scraped the dashboards read the host exporters by
    # their existing job names; either form must still be host-metric queries.
    assert "node_cpu_seconds_total" in fleet_exprs
    assert "node_memory" in fleet_exprs
    router_exprs = " ".join(
        t["expr"] for p in routers["panels"] for t in p.get("targets", [])
    )
    assert "mt6000" in router_exprs or "labgrid" in router_exprs

    # the role must ship exactly the dashboards the repo declares
    shipped = ROOT / "ansible/roles/observability/files/grafana/provisioning/dashboards/json"
    assert {p.name for p in shipped.glob("*.json")} == {
        p.name for p in DASH.glob("*.json")
    }


def test_node_exporter_role_exists_and_pins_a_checksum():
    role = ROOT / "ansible/roles/node-exporter"
    tasks = (role / "tasks/main.yml").read_text()
    defaults = (role / "defaults/main.yml").read_text()
    assert "sha256:" in tasks, "node_exporter download must be checksum-verified"
    assert "9190" in defaults
    assert "0.0.0.0:{{ node_exporter_port }}" in tasks or "web.listen-address" in tasks
    # firewalled to the scrape source only
    assert "scrape_source" in tasks


def test_dashboards_link_to_each_other(tmp_path):
    """An anonymous Viewer cannot browse the provisioned folder, so navigation
    must live inside the dashboards. Every dashboard links to every other one."""
    uids = {"hermes-fleet-hosts", "hermes-routers", "mt6000-bond"}
    for name in ("fleet-inventory.json", "routers.json", "mt6000-bond.json"):
        dash = json.loads((DASH / name).read_text())
        linked = {l["url"].rstrip("/").split("/")[-1] for l in dash.get("links", [])}
        assert linked == uids - {dash["uid"]}, (name, linked)
        assert all(l["title"] and l["url"].startswith("/d/") for l in dash["links"])


def test_home_dashboard_is_pinned_to_the_fleet_overview():
    """The root URL must land on a real dashboard, not Grafana's welcome page."""
    compose = (ROOT / "ansible/roles/observability/files/docker-compose.yml").read_text()
    assert "GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH" in compose
    assert "fleet-inventory.json" in compose
    defaults = (ROOT / "ansible/roles/observability/defaults/main.yml").read_text()
    assert "obs_home_dashboard" in defaults
