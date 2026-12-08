"""Apply a host route to a FIPS target.

The FIPS daemon owns the mesh and its interface. This driver only adds/removes
the host route that sends a lease target into that interface. It does not change
the FIPS core or create a FIPS identity.
"""

from __future__ import annotations

import subprocess
from dataclasses import asdict, dataclass

from .apply import DataPlaneError
from .profiles import validate_fips_target


@dataclass
class FipsRouteApplyResult:
    command: list[str]
    applied: bool
    stdout: str = ""
    stderr: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


class FipsRouteApplier:
    def __init__(self, runner=None):
        self.runner = runner or subprocess.run

    @staticmethod
    def _interface(interface: str) -> str:
        if not interface or " " in interface:
            raise ValueError("interface must be a non-empty FIPS interface name")
        return interface

    def build_route(
        self,
        target_ip: str,
        interface: str = "fips0",
        *,
        metric: int | None = None,
    ) -> list[str]:
        validate_fips_target(target_ip)
        interface = self._interface(interface)
        command = [
            "ip",
            "-6",
            "route",
            "replace",
            f"{target_ip}/128",
            "dev",
            interface,
        ]
        if metric is not None:
            if not 0 <= int(metric) <= 2_147_483_647:
                raise ValueError("metric must be a valid route metric")
            command.extend(["metric", str(metric)])
        return command

    def build_remove(self, target_ip: str, interface: str = "fips0") -> list[str]:
        validate_fips_target(target_ip)
        interface = self._interface(interface)
        return [
            "ip",
            "-6",
            "route",
            "del",
            f"{target_ip}/128",
            "dev",
            interface,
        ]

    def _run(self, command: list[str], dry_run: bool) -> FipsRouteApplyResult:
        if dry_run:
            return FipsRouteApplyResult(command=command, applied=False)
        result = self.runner(
            command,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise DataPlaneError(
                f"{' '.join(command)} failed: {result.stderr.strip()}"
            )
        return FipsRouteApplyResult(
            command=command,
            applied=True,
            stdout=result.stdout or "",
            stderr=result.stderr or "",
        )

    def apply(
        self,
        target_ip: str,
        interface: str = "fips0",
        *,
        metric: int | None = None,
        dry_run: bool = True,
    ) -> FipsRouteApplyResult:
        return self._run(
            self.build_route(target_ip, interface, metric=metric),
            dry_run,
        )

    def remove(
        self,
        target_ip: str,
        interface: str = "fips0",
        *,
        dry_run: bool = True,
    ) -> FipsRouteApplyResult:
        return self._run(self.build_remove(target_ip, interface), dry_run)
