"""Contract tests for the site schema and renderer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tollgate_ingress.cli import main
from tollgate_ingress.site import SiteError, load_site, render_site, validate_site

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "sites/example/site.yaml"
HERMES = ROOT / "sites/hermes/site.yaml"


def _base():
    return {
        "apiVersion": "tollgate/v1",
        "kind": "Site",
        "metadata": {"name": "test"},
        "spec": {
            "nodes": [
                {
                    "name": "router",
                    "roles": ["bond-client", "dhcp-server"],
                    "addresses": {"lan": "192.0.2.1", "fips": "fd00::1"},
                    "dhcp": {"range": "100-110"},
                },
                {
                    "name": "obs",
                    "roles": ["observability"],
                    "addresses": {"fips": "fd00::2", "public": "203.0.113.2"},
                },
            ]
        },
    }


def test_example_and_hermes_sites_validate():
    example = load_site(EXAMPLE)
    hermes = load_site(HERMES)
    assert example["metadata"]["name"] == "example"
    assert hermes["metadata"]["name"] == "hermes"
    assert len(hermes["spec"]["wan_legs"]) == 3
    assert {leg["id"] for leg in hermes["spec"]["wan_legs"]} == {
        "wan3",
        "wan4",
        "wwan5",
    }
    dhcp_nodes = [
        node["name"]
        for node in hermes["spec"]["nodes"]
        if "dhcp-server" in node["roles"]
    ]
    assert dhcp_nodes == ["mt6000", "nr7101"]


def test_render_hermes_writes_the_expected_files(tmp_path):
    files = render_site(load_site(HERMES), tmp_path)
    for key in (
        "inventory",
        "group_vars",
        "scrape",
        "caddy",
        "dashboard_vars",
        "nft_grafana",
        "nft_exporter",
        "exporter",
        "ingress_services",
    ):
        assert key in files, key
        assert files[key].is_file(), key

    inventory = files["inventory"].read_text()
    assert "[bond_clients]" in inventory
    assert "mt6000 ansible_host=192.168.50.1" in inventory
    assert "mptcp-hel1 ansible_host=167.235.218.44" in inventory
    assert "ansible_port=65222" in inventory

    scrape = yaml.safe_load(files["scrape"].read_text())
    jobs = {job["job_name"]: job for job in scrape["scrape_configs"]}
    assert set(jobs) == {"mt6000", "vps", "node", "ingress", "labgrid", "hermes-fleet", "hermes-topology", "hermes-solix"}
    target = jobs["mt6000"]["static_configs"][0]["targets"][0]
    assert target == "[fd97:77d4:cd27:a6ae:1b29:e92e:fd96:dee8]:9101"
    assert jobs["mt6000"]["static_configs"][0]["labels"]["node"] == "cobrador"
    assert jobs["vps"]["static_configs"][0]["targets"] == ["127.0.0.1:19100"]
    assert jobs["node"]["static_configs"][0]["targets"] == ["127.0.0.1:9190"]
    assert jobs["ingress"]["static_configs"][0]["targets"] == ["127.0.0.1:9102"]
    assert jobs["labgrid"]["static_configs"][0]["targets"] == ["127.0.0.1:19102"]
    assert jobs["labgrid"]["scrape_timeout"] == "20s"
    assert jobs["hermes-fleet"]["static_configs"][0]["targets"] == ["127.0.0.1:9104"]
    assert jobs["hermes-fleet"]["static_configs"][0]["labels"]["role"] == "fleet-health"
    assert jobs["hermes-fleet"]["static_configs"][0]["labels"]["node"] == "hermes-nvme"
    assert jobs["hermes-fleet"]["honor_labels"] is True
    assert jobs["hermes-topology"]["static_configs"][0]["targets"] == [
        "[fd97:77d4:cd27:a6ae:1b29:e92e:fd96:dee8]:9105"
    ]
    assert jobs["hermes-topology"]["static_configs"][0]["labels"]["role"] == "network-topology"
    assert jobs["hermes-solix"]["static_configs"][0]["targets"] == [
        "[fd36:3c0f:d6f:8029:ea50:958b:672e:bb0]:9106"
    ]
    assert jobs["hermes-solix"]["static_configs"][0]["labels"]["role"] == "solix-c1000"

    caddy = files["caddy"].read_text()
    assert "http://bond.orangesync.tech {" in caddy
    assert "bond.orangesync.tech {" in caddy
    assert "handle_path /solix/*" in caddy
    assert "root * /opt/observability/solix-ui" in caddy
    assert "Strict-Transport-Security" in caddy
    assert "reverse_proxy 127.0.0.1:3000" in caddy
    assert "/login" in caddy
    assert "respond 404" in caddy

    nft = files["nft_exporter"].read_text()
    assert "tcp dport 9101" in nft
    assert "fdb8:d8ff:833c:6814:5865:55ac:3c98:afd9" in nft

    grafana_nft = files["nft_grafana"].read_text()
    assert "tcp dport 3000" in grafana_nft
    assert "fd79:f451:67b1:8084:2b2a:5b1e:9110:26d0" in grafana_nft

    exporter = json.loads(files["exporter"].read_text())
    assert exporter["devices"] == ["lan3", "lan5", "phy1-sta0"]
    by_id = {leg["id"]: leg for leg in exporter["legs"]}
    assert by_id["wan3"]["mptcp"]["backup"] is True
    assert by_id["wan4"]["mptcp"]["backup"] is False
    assert by_id["wan3"]["cost"]["model"] == "metered"

    group_vars = yaml.safe_load(files["group_vars"].read_text())
    assert group_vars["obs_vps_host"] == "167.235.218.44"
    assert group_vars["obs_vps_ssh_port"] == 65222
    assert group_vars["obs_vps_user"] == "hermes-deploy"
    assert group_vars["obs_grafana_root_url"] == "https://bond.orangesync.tech"
    assert group_vars["obs_anonymous_viewer"] is True
    assert group_vars["obs_mt6000_tunnel_enabled"] is False
    assert group_vars["obs_mt6000_tunnel_port"] == 2222
    assert group_vars["obs_mt6000_tunnel_local_port"] == 19101
    assert group_vars["obs_allowed_sources"] == [
        "fd79:f451:67b1:8084:2b2a:5b1e:9110:26d0"
    ]
    assert group_vars["obs_scrape_config"]["scrape_configs"][0]["job_name"] == "mt6000"


def test_render_is_deterministic(tmp_path):
    site = load_site(HERMES)
    a = tmp_path / "a"
    b = tmp_path / "b"
    render_site(site, a)
    render_site(site, b)
    for rel in ("inventory.ini", "group_vars/all.yml", "observability/scrape.yml"):
        assert (a / rel).read_text() == (b / rel).read_text(), rel


def test_unknown_key_is_rejected():
    data = _base()
    data["spec"]["mystery"] = True
    with pytest.raises(SiteError, match="unknown key"):
        validate_site(data)


def test_wan_leg_must_reference_a_node():
    data = _base()
    data["spec"]["wan_legs"] = [
        {
            "id": "wan1",
            "node": "missing",
            "device": "eth0",
            "kind": "wired",
            "upstream": "isp",
        }
    ]
    with pytest.raises(SiteError, match="unknown node"):
        validate_site(data)


def test_duplicate_leg_id_is_rejected():
    data = _base()
    leg = {
        "id": "wan1",
        "node": "router",
        "device": "eth0",
        "kind": "wired",
        "upstream": "isp",
    }
    data["spec"]["wan_legs"] = [leg, dict(leg)]
    with pytest.raises(SiteError, match="duplicate wan leg"):
        validate_site(data)


def test_literal_secret_is_rejected():
    data = _base()
    data["spec"]["nodes"][0]["ssh"] = {"user": "root", "password": "hunter2"}
    with pytest.raises(SiteError, match="secrets must be references"):
        validate_site(data)


def test_secret_reference_is_allowed():
    data = _base()
    data["spec"]["nodes"][0]["ssh"] = {
        "user": "root",
        "password": "secret_ref:openbao:secret/fleet/router#password",
    }
    validate_site(data)


def test_public_access_requires_a_dns_name():
    data = _base()
    data["spec"]["observability"] = {
        "host": "obs",
        "access": "public-http",
        "public_hostname": "not a dns name",
    }
    with pytest.raises(SiteError, match="public_hostname"):
        validate_site(data)


def test_cli_validate_and_render(tmp_path, capsys):
    assert main(["site-validate", "--site", str(HERMES)]) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["valid"] is True

    target = tmp_path / "render"
    assert (
        main(["site-render", "--site", str(HERMES), "--out", str(target)]) == 0
    )
    out = capsys.readouterr().out
    assert "inventory" in json.loads(out)["files"]
    assert (target / "observability/scrape.yml").is_file()


def test_cli_reports_a_bad_site(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("apiVersion: tollgate/v1\nkind: Site\n")
    assert main(["site-validate", "--site", str(bad)]) == 2
    assert "site error" in capsys.readouterr().err


def test_site_dns_dry_run_does_not_need_a_token(monkeypatch, capsys):
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    assert main(["site-dns", "--site", str(HERMES), "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hostname"] == "bond.orangesync.tech"
    assert out["value"] == "23.182.128.219"
    assert out["proxied"] is True
    assert out["dry_run"] is True


def test_site_dns_fails_closed_without_a_token(monkeypatch, capsys):
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    assert main(["site-dns", "--site", str(HERMES)]) == 2
    err = capsys.readouterr().err
    assert "CLOUDFLARE_API_TOKEN" in err
    assert "not set" in err


def test_hermes_canary_nodes_cover_all_fleet_nodes():
    site = load_site(HERMES)
    canary = set(site["spec"]["observability"].get("canary_nodes") or [])
    names = {n["name"] for n in site["spec"]["nodes"]}
    assert "dq05" in canary
    assert canary >= {"x280", "x240", "cobrador", "t440", "testserver2", "hermes-nvme", "dq05"}


def test_site_dns_proxied_must_be_bool():
    site = load_site(HERMES)
    site["spec"]["observability"]["dns_proxied"] = "yes"
    with pytest.raises(SiteError, match="dns_proxied"):
        validate_site(site)


def test_site_dns_apply_passes_proxied_to_provider(monkeypatch, capsys, tmp_path):
    candidate = load_site(HERMES)
    candidate["spec"]["observability"]["dns_proxied"] = True
    calls = {}

    class FakeCF:
        def __init__(self, token, zone, zone_id=None):
            calls["zone"] = zone

        def ensure_record(self, record, *, proxied=False):
            calls["record"] = record
            calls["proxied"] = proxied

    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setattr("tollgate_ingress.cli.CloudflareDns", FakeCF)
    p = tmp_path / "site.yaml"
    p.write_text(yaml.safe_dump(candidate))
    rc = main(["site-dns", "--site", str(p)])
    assert rc == 0, capsys.readouterr().err
    assert calls["proxied"] is True
    out = json.loads(capsys.readouterr().out)
    assert out["proxied"] is True
    assert out["applied"] is True
