"""Apply a rendered WireGuard peer with `wg set`.

This is the driver half of the WireGuard profile. It is dry-run by default; the
CLI requires `--apply` to run the command.
"""

from __future__ import annotations

import ipaddress
import subprocess
from dataclasses import asdict, dataclass

from .apply import DataPlaneError
from .profiles import WireGuardPeer, validate_wireguard_key


@dataclass
class WireGuardApplyResult:
    command: list[str]
    applied: bool
    stdout: str = ""
    stderr: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


class WireGuardApplier:
    def __init__(self, runner=None):
        self.runner = runner or subprocess.run

    @staticmethod
    def _interface(interface: str) -> str:
        if not interface or " " in interface:
            raise ValueError("interface must be a non-empty wireguard interface name")
        return interface

    def build_peer(self, peer: WireGuardPeer, interface: str) -> list[str]:
        peer.validate()
        interface = self._interface(interface)
        address = ipaddress.ip_address(peer.target_ip)
        prefix = "/32" if address.version == 4 else "/128"
        command = [
            "wg",
            "set",
            interface,
            "peer",
            peer.public_key,
            "allowed-ips",
            f"{peer.target_ip}{prefix}",
        ]
        if peer.endpoint:
            command.extend(["endpoint", peer.endpoint])
        if peer.persistent_keepalive:
            command.extend(
                ["persistent-keepalive", str(peer.persistent_keepalive)]
            )
        return command

    def build_remove(self, public_key: str, interface: str) -> list[str]:
        validate_wireguard_key(public_key)
        interface = self._interface(interface)
        return ["wg", "set", interface, "peer", public_key, "remove"]

    def _run(self, command: list[str], dry_run: bool) -> WireGuardApplyResult:
        if dry_run:
            return WireGuardApplyResult(command=command, applied=False)
        result = self.runner(
            command,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise DataPlaneError(
                f"{' '.join(command)} failed: {result.stderr.strip()}"
            )
        return WireGuardApplyResult(
            command=command,
            applied=True,
            stdout=result.stdout or "",
            stderr=result.stderr or "",
        )

    def apply(
        self,
        peer: WireGuardPeer,
        interface: str = "wg0",
        *,
        dry_run: bool = True,
    ) -> WireGuardApplyResult:
        return self._run(self.build_peer(peer, interface), dry_run)

    def remove(
        self,
        public_key: str,
        interface: str = "wg0",
        *,
        dry_run: bool = True,
    ) -> WireGuardApplyResult:
        return self._run(
            self.build_remove(public_key, interface),
            dry_run,
        )
