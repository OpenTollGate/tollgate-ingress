"""Contracts for MT6000 dashboard truth and alert rules.

The dashboard must show a numeric zero when no link is down, must not be green
when the exporter cannot collect, and must not depend on the old hardcoded
127.0.0.1:19101 instance (the exporter host can move).
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "dashboards/mt6000-bond.json"
ROLE_DASHBOARD = (
    ROOT
    / "ansible/roles/observability/files/grafana/provisioning/dashboards/json/mt6000-bond.json"
)
ALERTS = (
    ROOT
    / "ansible/roles/observability/files/grafana/provisioning/alerting/fleet-canaries.yml"
)


def _panel(title: str) -> dict:
    data = json.loads(DASHBOARD.read_text())
    for panel in data["panels"]:
        if panel.get("title") == title:
            return panel
    raise AssertionError(f"panel not found: {title}")


def test_links_down_is_numeric_even_when_no_series():
    expr = _panel("Links down")["targets"][0]["expr"]
    assert "== bool 0" in expr
    assert "or vector(0)" in expr
    assert "count(" not in expr


def test_scrape_health_includes_the_collector():
    expr = _panel("Scrape health")["targets"][0]["expr"]
    assert "mt6000_exporter_up" in expr
    assert 'job="mt6000"' in expr


def test_queries_do_not_depend_on_the_old_instance():
    data = json.loads(DASHBOARD.read_text())
    exprs = [
        target["expr"]
        for panel in data["panels"]
        for target in panel.get("targets", [])
        if "expr" in target
    ]
    assert all('instance="127.0.0.1:19101"' not in expr for expr in exprs)
    assert any('job="mt6000"' in expr for expr in exprs)
    assert any("phy0-sta0" in expr and "phy1-sta0" in expr for expr in exprs)


def test_telemetry_age_panel_exists():
    panel = _panel("Telemetry age")
    assert "timestamp(mt6000_exporter_up" in panel["targets"][0]["expr"]
    assert panel["fieldConfig"]["defaults"]["unit"] == "s"


def test_role_dashboard_matches_canonical():
    assert ROLE_DASHBOARD.is_file()
    assert ROLE_DASHBOARD.read_text() == DASHBOARD.read_text()


def test_mt6000_alerts_are_provisioned():
    data = yaml.safe_load(ALERTS.read_text())
    rules = {
        rule["uid"]: rule
        for group in data["groups"]
        for rule in group["rules"]
    }
    down = rules["mt6000-exporter-down"]
    stale = rules["mt6000-telemetry-stale"]
    assert 'mt6000_exporter_up{job="mt6000"}' in down["data"][0]["model"]["expr"]
    assert "timestamp(mt6000_exporter_up" in stale["data"][0]["model"]["expr"]
    assert down["noDataState"] == "Alerting"
    assert stale["noDataState"] == "Alerting"
