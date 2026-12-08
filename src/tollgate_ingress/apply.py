"""Apply rendered forwarding rules with nftables.

This is an explicit operator action, not part of the HTTP or MCP surface. The
applier writes a single ruleset file, validates it with `nft -c`, and (only in
`apply`) replaces the table with `nft -f`.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .dataplane import ForwardPlan, render_table


class DataPlaneError(Exception):
    """The renderer or nftables command failed."""


@dataclass
class ApplyResult:
    path: Path
    validated: bool
    applied: bool
    commands: list[list[str]] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "path": str(self.path),
            "validated": self.validated,
            "applied": self.applied,
            "commands": self.commands,
        }


class NftablesApplier:
    def __init__(
        self,
        *,
        path: str | Path | None = None,
        config_dir: str | Path = "/etc/nftables.d",
        table: str = "tollgate_ingress",
        runner=None,
    ):
        self.table = table
        self.path = (
            Path(path)
            if path is not None
            else Path(config_dir) / f"{table}.nft"
        )
        self.runner = runner or subprocess.run

    def _run(self, command: list[str], *, check: bool = True):
        result = self.runner(
            command,
            capture_output=True,
            text=True,
        )
        if check and result.returncode != 0:
            raise DataPlaneError(
                f"{' '.join(command)} failed: {result.stderr.strip()}"
            )
        return result

    def prepare(self, plans: list[ForwardPlan]) -> ApplyResult:
        script = render_table(plans, table=self.table)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(script)
        check_command = ["nft", "-c", "-f", str(self.path)]
        self._run(check_command)
        return ApplyResult(
            path=self.path,
            validated=True,
            applied=False,
            commands=[check_command],
        )

    def apply(self, plans: list[ForwardPlan]) -> ApplyResult:
        result = self.prepare(plans)
        delete_command = ["nft", "delete", "table", "inet", self.table]
        # A missing table is fine; the next load creates it.
        self._run(delete_command, check=False)
        load_command = ["nft", "-f", str(self.path)]
        self._run(load_command)
        result.commands.extend([delete_command, load_command])
        result.applied = True
        return result

    def remove(self) -> ApplyResult:
        delete_command = ["nft", "delete", "table", "inet", self.table]
        self._run(delete_command, check=False)
        if self.path.exists():
            self.path.unlink()
        return ApplyResult(
            path=self.path,
            validated=False,
            applied=False,
            commands=[delete_command],
        )
