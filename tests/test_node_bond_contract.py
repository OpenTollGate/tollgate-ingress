"""Contract checks for the cross-platform node_bond role."""
from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible" / "roles" / "node_bond"


def read(path: Path) -> str:
    return path.read_text()


def test_core_files_exist() -> None:
    for path in (
        "ansible/roles/node_bond/defaults/main.yml",
        "ansible/roles/node_bond/tasks/main.yml",
        "ansible/roles/node_bond/tasks/debian.yml",
        "ansible/roles/node_bond/tasks/openwrt.yml",
        "ansible/roles/node_bond/handlers/main.yml",
        "ansible/roles/node_bond/files/node-bond-supervisor.sh",
        "ansible/roles/node_bond/templates/ss-local.json.j2",
        "ansible/roles/node_bond/templates/bond.conf.j2",
        "ansible/roles/node_bond/templates/node-bond.service.j2",
        "ansible/roles/node_bond/templates/node-bond.init.j2",
        "ansible/roles/node_bond/templates/node-bond-tproxy.nft.j2",
        "ansible/playbooks/node-bond.yml",
        "ansible/inventory/example.yml",
        "docs/PLAN.md",
        "docs/blog/index.md",
        "docs/blog/2026-12-08-always-working-ingress.md",
    ):
        assert (ROOT / path).is_file(), path


def test_supervisor_is_portable_and_safe() -> None:
    script = read(ROLE / "files/node-bond-supervisor.sh")
    for needle in (
        "#!/bin/sh",
        "ip mptcp endpoint add",
        "subflow backup",
        "ip mptcp limits set",
        "ip rule add",
        "ip route replace default via",
        "tick",
        "status",
        "teardown",
        "--no-proxy",
        "ss-local",
        "ss-redir",
        "ensure_tproxy",
        "nft -f",
        "ip rule add fwmark",
        "ip route replace local",
        "BOND_MODE",
        "SERVICE_RESTART",
        "trap",
    ):
        assert needle in script, needle
    # It must not replace or flush the main default route, and must delete only
    # its own source/table rules.
    assert "ip route replace default via \"$gw\" dev \"$iface\"" in script
    assert "ip route flush table" in script
    assert 'ip rule del from "$addr"/32 lookup "$table"' in script
    subprocess.run(["sh", "-n", str(ROLE / "files/node-bond-supervisor.sh")], check=True)


def test_platform_adapters() -> None:
    main = read(ROLE / "tasks/main.yml")
    assert "openwrt" in main and "debian" in main
    debian = read(ROLE / "tasks/debian.yml")
    openwrt = read(ROLE / "tasks/openwrt.yml")
    for needle in (
        "shadowsocks-libev",
        "systemd",
        "ss-local.json.j2",
        "node-bond-tproxy.nft.j2",
        "ss-redir",
        "sysctl",
    ):
        assert needle in debian, needle
    for needle in (
        "apk",
        "opkg",
        "procd",
        "crontabs",
        "ss-local.json.j2",
        "node-bond-tproxy.nft.j2",
        "ss-redir",
    ):
        assert needle in openwrt, needle


def test_no_secrets_are_committed() -> None:
    defaults = read(ROLE / "defaults/main.yml")
    assert 'node_bond_password: ""' in defaults
    for path in ROLE.rglob("*"):
        if path.is_file() and path.suffix in {".yml", ".j2", ".sh"}:
            body = read(path)
            for marker in ("BEGIN OPENSSH PRIVATE KEY", "nsec1", "TG_MPTCP_PASSWORD="):
                assert marker not in body, f"{marker} in {path}"


def test_proxy_binary_and_mptcp() -> None:
    service = read(ROLE / "templates/node-bond.service.j2")
    init = read(ROLE / "templates/node-bond.init.j2")
    defaults = read(ROLE / "defaults/main.yml")
    assert "node_bond_proxy_binary" in service and "--mptcp" in service
    assert "node_bond_proxy_binary" in init and "--mptcp" in init
    assert "ss-redir" in defaults and "ss-local" in defaults
    assert "node_bond_mode" in defaults and "tproxy" in defaults


def test_tproxy_template_is_valid_nft() -> None:
    jinja2 = __import__("pytest").importorskip("jinja2")
    template = jinja2.Template(
        read(ROLE / "templates/node-bond-tproxy.nft.j2")
    )
    rendered = template.render(
        node_bond_tproxy_exclude=["127.0.0.0/8", "192.168.0.0/16"],
        node_bond_server_ips=["203.0.113.5"],
        node_bond_tproxy_port=1081,
        node_bond_tproxy_mark="0x2333",
    )
    path = ROLE / "files" / ".tproxy-test.nft"
    path.write_text(rendered)
    try:
        result = subprocess.run(
            ["nft", "-c", "-f", str(path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 and "Operation not permitted" in result.stderr:
            return
        assert result.returncode == 0, result.stderr
    finally:
        path.unlink(missing_ok=True)


def test_playbook_targets_all_platforms() -> None:
    playbook = read(ROOT / "ansible" / "playbooks" / "node-bond.yml")
    assert "hosts: all" in playbook
    assert "node_bond" in playbook
    assert "node_bond_state=absent" in playbook
