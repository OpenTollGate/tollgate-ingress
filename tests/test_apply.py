from __future__ import annotations

import pytest

from tollgate_ingress import (
    DataPlaneError,
    Lease,
    LeaseState,
    NftablesApplier,
    Protocol,
    make_forward_plan,
    render_table,
)


def make_plan(lease_id="lease-abc", public_ip="203.0.113.10"):
    lease = Lease(
        id=lease_id,
        service_id="s1",
        payer_id="payer",
        public_ip=public_ip,
        protocol=Protocol.TCP,
        port_start=10000,
        port_end=10000,
        target="10.0.0.2:8080",
        state=LeaseState.ACTIVE,
        expires_at=None,
    )
    return make_forward_plan(lease, "10.0.0.2", target_port=8080)


class Result:
    returncode = 0
    stderr = ""


class Runner:
    def __init__(self):
        self.commands = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        return Result()


class FailRunner:
    returncode = 1
    stderr = "syntax error"

    def __call__(self, command, **kwargs):
        return self


def test_render_table_combines_plans() -> None:
    one = make_plan("lease-one", "203.0.113.10")
    two = make_plan("lease-two", "203.0.113.11")
    script = render_table([one, two])
    assert script.count("table inet tollgate_ingress {") == 1
    assert "lease-one" in script and "lease-two" in script
    assert script.count("dnat to 10.0.0.2:8080") == 2
    with pytest.raises(ValueError):
        render_table([])
    one.mark = 7
    two.mark = 7
    with pytest.raises(ValueError):
        render_table([one, two])


def test_prepare_apply_and_remove(tmp_path) -> None:
    runner = Runner()
    path = tmp_path / "rules.nft"
    applier = NftablesApplier(path=path, runner=runner)

    prepared = applier.prepare([make_plan()])
    assert prepared.validated is True
    assert prepared.applied is False
    assert path.exists()
    assert runner.commands == [["nft", "-c", "-f", str(path)]]

    applied = applier.apply([make_plan()])
    assert applied.applied is True
    assert applied.commands[-2] == [
        "nft",
        "delete",
        "table",
        "inet",
        "tollgate_ingress",
    ]
    assert applied.commands[-1] == ["nft", "-f", str(path)]

    removed = applier.remove()
    assert not path.exists()
    assert removed.commands == [
        ["nft", "delete", "table", "inet", "tollgate_ingress"]
    ]


def test_prepare_failure_raises(tmp_path) -> None:
    applier = NftablesApplier(path=tmp_path / "rules.nft", runner=FailRunner())
    with pytest.raises(DataPlaneError):
        applier.prepare([make_plan()])
