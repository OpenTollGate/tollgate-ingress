"""Contract tests for the Anker SOLIX C1000 dashboard and scrape job."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "dashboards/solix-c1000.json"
ROLE_DASHBOARD = (
    ROOT
    / "ansible/roles/observability/files/grafana/provisioning/dashboards/json/solix-c1000.json"
)


def test_solix_dashboard_is_valid_and_provisionable():
    data = json.loads(DASHBOARD.read_text())
    assert data["uid"] == "solix-c1000"
    assert data["title"] == "Anker SOLIX C1000"
    assert ROLE_DASHBOARD.read_text() == DASHBOARD.read_text()
    panels = data["panels"]
    assert len(panels) >= 24
    titles = {p["title"] for p in panels}
    for wanted in (
        "Battery",
        "Battery health",
        "Temperature",
        "AC output",
        "DC output",
        "Light",
        "Display",
        "Telemetry age",
        "Power in / out",
        "USB & DC rails",
        "AC / DC output state",
        "Raw TLV parameters",
    ):
        assert wanted in titles, wanted
    exprs = " ".join(
        t.get("expr", "")
        for p in panels
        for t in p.get("targets", [])
    )
    for metric in (
        "solix_battery_percent",
        "solix_battery_health_percent",
        "solix_temperature_celsius",
        "solix_output_state",
        "solix_light_level",
        "solix_display_on",
        "solix_last_seen_age_seconds",
        "solix_total_in_watts",
        "solix_total_out_watts",
        "solix_solar_watts",
        "solix_usbc1_watts",
        "solix_param_value",
        "up{job=\"hermes-solix\"}",
    ):
        assert metric in exprs, metric
    # Read-only dashboard: no write targets / no relay-control endpoint.
    for p in panels:
        for t in p.get("targets", []):
            expr = t.get("expr", "")
            assert "/control" not in expr and "solix_command" not in expr
