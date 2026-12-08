from __future__ import annotations

import json

from tollgate_ingress import (
    CounterReader,
    LeaseAllocator,
    LeaseCounter,
    Protocol,
    Provider,
    Service,
    ServiceType,
    Store,
    parse_nft_json,
)
from tollgate_ingress.cli import main


def fixture(lease_id: str) -> dict:
    return {
        "nftables": [
            {
                "rule": {
                    "expr": [
                        {"counter": {"packets": 10, "bytes": 1000}},
                        {"comment": f"lease {lease_id}"},
                    ]
                }
            },
            {
                "rule": {
                    "expr": [
                        {"counter": {"packets": 5, "bytes": 500}},
                        {"comment": f"lease {lease_id}"},
                    ]
                }
            },
            {
                "rule": {
                    "expr": [
                        {"counter": {"packets": 2, "bytes": 200}},
                        {"comment": f"lease {lease_id} egress"},
                    ]
                }
            },
            {
                "rule": {
                    "expr": [
                        {"counter": {"packets": 3, "bytes": 300}},
                        {"comment": "lease other-lease"},
                    ]
                }
            },
        ]
    }


class Result:
    returncode = 0
    stderr = ""

    def __init__(self, stdout: str):
        self.stdout = stdout


class Runner:
    def __init__(self, stdout: str):
        self.stdout = stdout
        self.commands = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        return Result(self.stdout)


def make_store(tmp_path):
    db = Store(tmp_path / "counters.db")
    db.initialize()
    db.add_provider(Provider(id="p1", name="Test"))
    db.add_service(
        Service(
            id="s1",
            provider_id="p1",
            type=ServiceType.INGRESS,
            protocol=Protocol.TCP,
            public_ip="203.0.113.10",
            port_start=10000,
            port_end=10000,
            target="10.0.0.2:8080",
        )
    )
    lease = LeaseAllocator(db).allocate("s1", "payer")
    return db, lease


def test_parse_and_sum() -> None:
    counters = parse_nft_json(fixture("lease-a"))
    assert counters == [
        LeaseCounter(
            lease_id="lease-a", bytes=200, packets=2, direction="egress"
        ),
        LeaseCounter(
            lease_id="lease-a", bytes=1500, packets=15, direction="ingress"
        ),
        LeaseCounter(
            lease_id="other-lease", bytes=300, packets=3, direction="ingress"
        ),
    ]


def test_rule_level_comment_shape() -> None:
    payload = {
        "nftables": [
            {
                "rule": {
                    "comment": "lease lease-real",
                    "expr": [{"counter": {"packets": 2, "bytes": 120}}],
                }
            },
            {
                "rule": {
                    "comment": "lease lease-real egress",
                    "expr": [{"counter": {"packets": 3, "bytes": 180}}],
                }
            },
        ]
    }
    assert parse_nft_json(payload) == [
        LeaseCounter(
            lease_id="lease-real", bytes=180, packets=3, direction="egress"
        ),
        LeaseCounter(
            lease_id="lease-real", bytes=120, packets=2, direction="ingress"
        ),
    ]


def test_read_file_and_record(tmp_path) -> None:
    db, lease = make_store(tmp_path)
    path = tmp_path / "nft.json"
    path.write_text(json.dumps(fixture(lease.id)))
    reader = CounterReader()
    counters = reader.read_file(path)
    assert counters[0].lease_id == lease.id

    result = reader.record(db, counters)
    assert result["recorded"] == 2
    assert result["errors"]
    meters = {
        (meter.lease_id, meter.direction.value): meter
        for meter in db.list_meters()
    }
    assert meters[(lease.id, "ingress")].bytes == 1500
    assert meters[(lease.id, "ingress")].packets == 15
    assert meters[(lease.id, "egress")].bytes == 200
    assert meters[(lease.id, "egress")].packets == 2
    db.close()


def test_record_stale_lease_is_an_error(tmp_path) -> None:
    db, _ = make_store(tmp_path)
    result = CounterReader().record(
        db, [LeaseCounter(lease_id="missing", bytes=1, packets=1)]
    )
    assert result["recorded"] == 0
    assert result["errors"]
    db.close()


def test_command_reader_and_sync(tmp_path) -> None:
    db, lease = make_store(tmp_path)
    runner = Runner(json.dumps(fixture(lease.id)))
    reader = CounterReader(runner)
    counters = reader.read_command()
    assert counters[0].lease_id == lease.id
    assert runner.commands == [
        ["nft", "-j", "list", "table", "inet", "tollgate_ingress"]
    ]
    result = reader.sync(db)
    assert result["recorded"] == 2
    assert result["errors"]
    db.close()


def test_cli_counter_sync(tmp_path, capsys) -> None:
    db, lease = make_store(tmp_path)
    db.close()
    path = tmp_path / "nft.json"
    path.write_text(json.dumps(fixture(lease.id)))
    assert (
        main(
            [
                "--db",
                str(tmp_path / "counters.db"),
                "counter-sync",
                "--file",
                str(path),
                "--record",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["recorded"] == 2
    assert out["errors"]
