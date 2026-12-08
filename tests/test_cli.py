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


def test_cli_commerce_flow(tmp_path, capsys) -> None:
    db = str(tmp_path / "commerce.db")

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
    quote = run(
        [
            "--db",
            db,
            "quote-create",
            "--service",
            "s1",
            "--price-msat",
            "1000",
            "--rate-msat-per-byte",
            "2",
            "--ttl",
            "300",
        ],
        capsys,
    )
    quote_id = quote["quote"]["id"]
    commit = run(
        [
            "--db",
            db,
            "commit-create",
            "--quote",
            quote_id,
            "--payer",
            "npub1test",
            "--idempotency-key",
            "idem-cli",
        ],
        capsys,
    )
    lease_id = commit["leases"][0]["id"]
    commit_id = commit["commit"]["id"]

    run(
        [
            "--db",
            db,
            "meter-record",
            "--lease",
            lease_id,
            "--direction",
            "egress",
            "--bytes",
            "100",
        ],
        capsys,
    )
    receipt = run(
        [
            "--db",
            db,
            "receipt-create",
            "--commit",
            commit_id,
            "--lease",
            lease_id,
        ],
        capsys,
    )
    assert receipt["receipt"]["bytes_out"] == 100
    assert receipt["receipt"]["msat"] == 1200
