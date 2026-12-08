from __future__ import annotations

import pytest

from tollgate_ingress import (
    DataPlaneError,
    WireGuardApplier,
    WireGuardPeer,
)

KEY = "A" * 43 + "="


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
    stderr = "wg failed"

    def __call__(self, command, **kwargs):
        return self


def test_build_peer_command() -> None:
    applier = WireGuardApplier()
    command = applier.build_peer(
        WireGuardPeer(
            public_key=KEY,
            target_ip="10.0.0.2",
            endpoint="vpn.example:51820",
            persistent_keepalive=25,
        ),
        "wg0",
    )
    assert command == [
        "wg",
        "set",
        "wg0",
        "peer",
        KEY,
        "allowed-ips",
        "10.0.0.2/32",
        "endpoint",
        "vpn.example:51820",
        "persistent-keepalive",
        "25",
    ]


def test_ipv6_and_dry_run() -> None:
    runner = Runner()
    applier = WireGuardApplier(runner)
    result = applier.apply(
        WireGuardPeer(public_key=KEY, target_ip="fd00::2"),
        "wg0",
    )
    assert result.command[-2:] == ["allowed-ips", "fd00::2/128"]
    assert result.applied is False
    assert runner.commands == []


def test_apply_and_remove() -> None:
    runner = Runner()
    applier = WireGuardApplier(runner)
    peer = WireGuardPeer(public_key=KEY, target_ip="10.0.0.2")

    applied = applier.apply(peer, "wg0", dry_run=False)
    assert applied.applied is True
    assert runner.commands == [applier.build_peer(peer, "wg0")]

    removed = applier.remove(KEY, "wg0", dry_run=False)
    assert removed.applied is True
    assert runner.commands[-1] == ["wg", "set", "wg0", "peer", KEY, "remove"]


def test_failure_raises() -> None:
    with pytest.raises(DataPlaneError):
        WireGuardApplier(FailRunner()).apply(
            WireGuardPeer(public_key=KEY, target_ip="10.0.0.2"),
            "wg0",
            dry_run=False,
        )


def test_validation() -> None:
    applier = WireGuardApplier()
    with pytest.raises(ValueError):
        applier.build_peer(
            WireGuardPeer(public_key="bad", target_ip="10.0.0.2"), "wg0"
        )
    with pytest.raises(ValueError):
        applier.build_peer(
            WireGuardPeer(public_key=KEY, target_ip="10.0.0.2"), "bad iface"
        )
