"""Contract tests for the generic ingress control-plane role."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

ROLE = Path(__file__).resolve().parents[1] / "ansible/roles/ingress_control"


def test_role_files_exist():
    for rel in (
        "defaults/main.yml",
        "tasks/main.yml",
        "files/ingress_exporter.py",
        "templates/tollgate-ingress-api.service.j2",
        "templates/tollgate-ingress-exporter.service.j2",
    ):
        assert (ROLE / rel).is_file(), rel
    assert (
        Path(__file__).resolve().parents[1] / "ansible/playbooks/ingress.yml"
    ).is_file()


def test_service_is_loopback_bound_and_uses_the_control_plane_package():
    unit = (ROLE / "templates/tollgate-ingress-api.service.j2").read_text()
    assert "tollgate_ingress.api:app_factory" in unit
    assert "--host {{ ingress_api_host }}" in unit
    assert "TOLLGATE_INGRESS_DB={{ ingress_db }}" in unit
    assert "127.0.0.1" not in unit  # no hardcoded address in the template


def test_tasks_clone_and_initialise_the_database():
    tasks = (ROLE / "tasks/main.yml").read_text()
    assert "ansible.builtin.git" in tasks
    assert "tollgate-ingress --db {{ ingress_db }} init" in tasks
    assert "uvicorn" not in tasks  # the unit runs uvicorn, not an ad-hoc task
    assert "ingress_api_port" in tasks
    assert "ingress_exporter.py" in tasks
    assert "ingress_exporter_port" in tasks


def test_site_renders_the_ingress_control_vars():
    from tollgate_ingress.site import load_site, render_site

    root = Path(__file__).resolve().parents[1]
    site = load_site(root / "sites/hermes/site.yaml")
    out = root / "build" / "test-ingress-role"
    files = render_site(site, out)
    group_vars = yaml.safe_load(files["group_vars"].read_text())
    assert group_vars["ingress_api_host"] == "127.0.0.1"
    assert group_vars["ingress_api_port"] == 8100
    assert group_vars["ingress_version"] == "main"
    assert group_vars["ingress_exporter_port"] == 9102
    inventory = files["inventory"].read_text()
    assert "[ingress_control]" in inventory
