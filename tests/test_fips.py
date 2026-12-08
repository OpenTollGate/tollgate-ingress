from __future__ import annotations

import pytest

from tollgate_ingress import DataPlaneError, FipsRouteApplier


class Result:
    returncode = 0
    stdout = ""
    stderr = ""


class Runner:
    def __init__(self):
        self.commands = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        return Result()


class FailRunner:
    returncode = 1
    stdout = ""
    stderr = "route failed"

    def __call__(self, command, **kwargs):
        return self


def test_build_route_and_remove() -> None:
    applier = FipsRouteApplier()
    assert applier.build_route("fd00::1") == [
        "ip",
        "-6",
        "route",
        "replace",
        "fd00::1/128",
        "dev",
        "fips0",
    ]
    assert applier.build_route("fd00::1", "fips1", metric=50) == [
        "ip",
        "-6",
        "route",
        "replace",
        "fd00::1/128",
        "dev",
        "fips1",
        "metric",
        "50",
    ]
    assert applier.build_remove("fd00::1") == [
        "ip",
        "-6",
        "route",
        "del",
        "fd00::1/128",
        "dev",
        "fips0",
    ]


def test_dry_run_and_apply() -> None:
    runner = Runner()
    applier = FipsRouteApplier(runner)
    dry = applier.apply("fd00::1")
    assert dry.applied is False
    assert runner.commands == []

    applied = applier.apply("fd00::1", dry_run=False)
    assert applied.applied is True
    assert runner.commands == [applier.build_route("fd00::1")]

    removed = applier.remove("fd00::1", dry_run=False)
    assert removed.applied is True
    assert runner.commands[-1] == applier.build_remove("fd00::1")


def test_failure_raises() -> None:
    with pytest.raises(DataPlaneError):
        FipsRouteApplier(FailRunner()).apply("fd00::1", dry_run=False)


def test_validation() -> None:
    applier = FipsRouteApplier()
    with pytest.raises(ValueError):
        applier.build_route("2001:db8::1")
    with pytest.raises(ValueError):
        applier.build_route("10.0.0.2")
    with pytest.raises(ValueError):
        applier.build_route("fd00::1", "bad iface")
    with pytest.raises(ValueError):
        applier.build_route("fd00::1", metric=-1)
