"""Contracts for the Hermes fleet-health dashboard, scrape job and alerts."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tollgate_ingress.site import SiteError, load_site, render_site, validate_site

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "dashboards/hermes-fleet-health.json"
ROLE = ROOT / "ansible/roles/observability"
ROLE_DASHBOARD = (
    ROLE / "files/grafana/provisioning/dashboards/json/hermes-fleet-health.json"
)
ALERTS = ROLE / "files/grafana/provisioning/alerting/fleet-canaries.yml"
SITE = ROOT / "sites/hermes/site.yaml"


def _dash() -> dict:
    return json.loads(DASHBOARD.read_text())


def test_dashboard_is_provisionable_and_has_required_panels():
    data = _dash()
    assert data["uid"] == "hermes-fleet-health"
    assert data["title"] == "Hermes Fleet Health"
    assert data["editable"] is False
    titles = {p.get("title", "") for p in data["panels"]}
    for needle in (
        "Fleet snapshot",
        "Nodes fresh",
        "Workers running",
        "Coordinator leases",
        "Leased tasks",
        "Fleet spend 1h",
        "Max waste ratio",
        "Frozen nodes",
        "Quarantined nodes",
        "Exporter up",
        "Fleet node table",
        "Waste ratio by node",
        "Swap used (MB)",
        "Swap thrash (1 = thrashing)",
        "Load per CPU",
        "Memory available (MB)",
        "Disk free (GB)",
        "Storm cycles",
        "Reaper interventions (1h)",
        "Resync interventions (1h)",
        "Deadman interventions (1h)",
        "Telemetry age",
        "Queue state stale",
        "Per-node freshness",
        "Singleton placement",
        "Power placement",
    ):
        assert needle in titles, needle


def test_dashboard_queries_cover_the_fleet_health_metrics():
    data = _dash()
    exprs = []
    for panel in data["panels"]:
        if panel.get("type") in {"row", "text"}:
            continue
        assert panel.get("datasource", {}).get("uid") == "victoriametrics", panel.get("title")
        assert panel.get("targets"), panel.get("title")
        for target in panel["targets"]:
            assert target.get("datasource", {}).get("uid") == "victoriametrics"
            expr = target.get("expr", "")
            assert expr, panel.get("title")
            assert not expr.lstrip().lower().startswith("select "), panel.get("title")
            assert expr.count("(") == expr.count(")"), (panel.get("title"), expr)
            assert expr.count("{") == expr.count("}"), (panel.get("title"), expr)
            exprs.append(expr)
    joined = "\n".join(exprs)
    for metric in (
        "hermes_workers",
        "hermes_fleet_cap",
        "hermes_worker_utilization",
        "hermes_leases_active",
        "hermes_leases_by_node",
        "hermes_running_tasks",
        "hermes_spend_1h",
        "hermes_units_1h",
        "hermes_waste_ratio",
        "hermes_swap_used_mb",
        "hermes_swap_thrash",
        "hermes_load1_per_cpu",
        "hermes_mem_available_mb",
        "hermes_disk_free_gb",
        "hermes_frozen",
        "hermes_quarantined",
        "hermes_storm_cycles",
        "hermes_reaper_interventions_1h",
        "hermes_resync_interventions_1h",
        "hermes_deadman_interventions_1h",
        "hermes_metrics_fresh",
        "hermes_singleton_active",
        "hermes_power_class_info",
    ):
        assert metric in joined, metric
    assert 'job="hermes-fleet"' in joined


def test_role_dashboard_matches_canonical_copy():
    assert ROLE_DASHBOARD.is_file()
    assert ROLE_DASHBOARD.read_text() == DASHBOARD.read_text()


def test_hermes_site_declares_and_renders_fleet_exporter_scrape(tmp_path):
    site = yaml.safe_load(SITE.read_text())
    assert site["spec"]["observability"]["fleet_exporter_port"] == 9104
    files = render_site(load_site(SITE), tmp_path)
    scrape = yaml.safe_load(files["scrape"].read_text())
    jobs = {job["job_name"]: job for job in scrape["scrape_configs"]}
    assert "hermes-fleet" in jobs
    job = jobs["hermes-fleet"]
    assert job["static_configs"][0]["targets"] == ["127.0.0.1:9104"]
    labels = job["static_configs"][0]["labels"]
    assert labels["node"] == "hermes-nvme"
    assert labels["role"] == "fleet-health"
    assert labels["stack"] == "observability"
    assert job.get("honor_labels") is True


def test_scrape_job_is_opt_in_and_validated():
    base = {
        "apiVersion": "tollgate/v1",
        "kind": "Site",
        "metadata": {"name": "test"},
        "spec": {
            "nodes": [
                {"name": "obs", "roles": ["observability"], "addresses": {"fips": "fd00::2"}}
            ],
            "observability": {"host": "obs"},
        },
    }
    # Absent fleet_exporter_port => no hermes-fleet job rendered.
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        files = render_site(base, Path(d))
        scrape = yaml.safe_load(files["scrape"].read_text())
        assert "hermes-fleet" not in {j["job_name"] for j in scrape["scrape_configs"]}

    bad = json.loads(json.dumps(base))
    bad["spec"]["observability"] = {"host": "obs", "fleet_exporter_port": 0}
    with pytest.raises(SiteError, match="fleet_exporter_port"):
        validate_site(bad)

    schema = json.loads((ROOT / "schema/site.schema.json").read_text())
    assert "fleet_exporter_port" in schema["$defs"]["observability"]["properties"]


def test_fleet_health_alert_rules_are_provisioned():
    data = yaml.safe_load(ALERTS.read_text())
    rules = {r["uid"]: r for g in data["groups"] for r in g["rules"]}
    for uid in (
        "hermes-fleet-exporter-down",
        "hermes-fleet-telemetry-stale",
        "hermes-fleet-waste-high",
        "hermes-fleet-swap-thrash",
        "hermes-fleet-frozen-or-quarantined",
        "hermes-fleet-anchor-missing",
    ):
        assert uid in rules, uid
        rule = rules[uid]
        if uid in {
            "hermes-fleet-exporter-down",
            "hermes-fleet-telemetry-stale",
            "hermes-fleet-frozen-or-quarantined",
            "hermes-fleet-anchor-missing",
        }:
            assert rule["noDataState"] == "Alerting", uid
        expr = rule["data"][0]["model"]["expr"]
        assert "hermes_" in expr
        assert 'job="hermes-fleet"' in expr


def test_public_edge_canary_alert_and_dashboard_wired():
    data = yaml.safe_load(ALERTS.read_text())
    rules = {r["uid"]: r for g in data["groups"] for r in g["rules"]}
    assert "hermes-public-edge-direct-failing" in rules
    assert "hermes-public-edge-no-path" in rules
    assert 'target="direct"' in rules["hermes-public-edge-direct-failing"]["data"][0]["model"]["expr"]
    assert "hermes_public_edge_canary_preferred_ok" in rules["hermes-public-edge-no-path"]["data"][0]["model"]["expr"]
    dash = json.loads((ROOT / "dashboards/fleet-canaries.json").read_text())
    titles = {p.get("title") for p in dash["panels"]}
    for needle in ("Public edge direct", "Public edge working path", "Per-node public edge canary", "Public edge history"):
        assert needle in titles, needle
    role_copy = ROLE / "files/grafana/provisioning/dashboards/json/fleet-canaries.json"
    assert role_copy.read_text() == (ROOT / "dashboards/fleet-canaries.json").read_text()
