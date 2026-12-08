from __future__ import annotations

import json

from tollgate_ingress.cli import main


def run(args: list[str], capsys) -> dict:
    assert main(args) == 0
    return json.loads(capsys.readouterr().out)


def test_cli_flow(tmp_path, capsys) -> None:
    db = str(tmp_path / "ingress.db")
    dns_file = str(tmp_path / "dns.json")

    run(["--db", db, "init"], capsys)
    run(["--db", db, "provider-add", "--id", "p1", "--name", "Test"], capsys)
    run(
        [
            "--db",
            db,
            "service-add",
            "--id",
            "s1",
            "--provider",
            "p1",
            "--type",
            "ingress",
            "--protocol",
            "tcp",
            "--public-ip",
            "203.0.113.10",
            "--port-start",
            "10000",
            "--port-end",
            "10000",
            "--target",
            "fd00::1:8080",
        ],
        capsys,
    )
    allocated = run(
        [
            "--db",
            db,
            "lease-allocate",
            "--service",
            "s1",
            "--payer",
            "npub1test",
            "--dns-name",
            "home.ingress.example",
        ],
        capsys,
    )
    assert allocated["lease"]["port_start"] == 10000

    listed = run(["--db", db, "lease-list"], capsys)
    assert len(listed["leases"]) == 1

    reconciled = run(
        [
            "--db",
            db,
            "dns-reconcile",
            "--zone",
            "ingress.example",
            "--dns-file",
            dns_file,
        ],
        capsys,
    )
    assert reconciled["reconcile"]["created"] == 2

    lease_id = listed["leases"][0]["id"]
    released = run(["--db", db, "lease-release", "--id", lease_id], capsys)
    assert released["lease"]["state"] == "revoked"
