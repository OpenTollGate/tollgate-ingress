#!/usr/bin/env python3
"""Collect the fleet egress-DNS and OMR-auth canary states into a textfile.

Runs on the observability host (hermes-nvme) as the fleet SSH user. For each
configured node it reads:

- `/run/hermes-egress-dns-canary.json` (role 86-egress-dns-pin);
- `~/.hermes/bot/mt6000_omr_auth_canary.json` (role 86-mt6000-omr-canary,
  x280 only).

The output is a Prometheus textfile for node_exporter's textfile collector, so
VictoriaMetrics/Grafana can alert on a canary failure instead of waiting for a
user to notice. A node that cannot be reached is reported as
`hermes_fleet_canary_reachable 0`; missing canaries simply omit their metrics.

No secrets are read or written: the canary JSONs contain status, reasons, and
non-secret observations only.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_TIMEOUT = 20

REMOTE_SCRIPT = (
    'cat /run/hermes-egress-dns-canary.json 2>/dev/null; '
    'printf "\\n__SEP__\\n"; '
    'cat ~/.hermes/bot/mt6000_omr_auth_canary.json 2>/dev/null; '
    'exit 0'
)

SEP = "__SEP__"


def _run(cmd: list[str], timeout: int = DEFAULT_TIMEOUT) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return subprocess.CompletedProcess(cmd, 1, "", f"{type(exc).__name__}: {exc}")


def ssh_argv(node: str) -> list[str]:
    return [
        "ssh",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=8",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=2",
        node,
        REMOTE_SCRIPT,
    ]


def parse_pair(text: str) -> tuple[dict | None, dict | None]:
    """Split the two JSON documents on the sentinel and parse each."""
    left, _, right = (text or "").partition(SEP)
    return _json_or_none(left), _json_or_none(right)


def _json_or_none(text: str) -> dict | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


def collect(nodes: list[str], timeout: int = DEFAULT_TIMEOUT) -> list[dict]:
    states = []
    for node in nodes:
        node = node.strip()
        if not node:
            continue
        r = _run(ssh_argv(node), timeout=timeout)
        out = r.stdout or ""
        dns, omr = parse_pair(out)
        # A missing OMR JSON makes the last remote `cat` non-zero; the explicit
        # `exit 0` plus "stdout means reachable" keeps a reachable DNS-only node
        # from being reported as unreachable.
        reachable = bool(out.strip())
        states.append({
            "node": node,
            "reachable": reachable,
            "dns": dns,
            "omr": omr,
            "error": "" if reachable else (r.stderr or r.stdout or "").strip()[:300],
        })
    return states


def _ok(value: dict | None) -> int:
    if not isinstance(value, dict):
        return 0
    return 1 if value.get("ok") is True else 0


def render_metrics(states: list[dict], now: float | None = None) -> str:
    now = time.time() if now is None else now
    lines = [
        "# HELP hermes_fleet_canary_collector_up 1 when the collector completed a pass",
        "# TYPE hermes_fleet_canary_collector_up gauge",
        "hermes_fleet_canary_collector_up 1",
        "# HELP hermes_fleet_canary_last_run_timestamp_seconds Collector pass time",
        "# TYPE hermes_fleet_canary_last_run_timestamp_seconds gauge",
        f"hermes_fleet_canary_last_run_timestamp_seconds {now:.0f}",
        "# HELP hermes_fleet_canary_reachable 1 when the canary node answered SSH",
        "# TYPE hermes_fleet_canary_reachable gauge",
    ]
    for state in states:
        node = _label(state["node"])
        lines.append(f'hermes_fleet_canary_reachable{{canary_node="{node}"}} {1 if state["reachable"] else 0}')

    lines += [
        "# HELP hermes_egress_dns_canary_ok 1 when the egress DNS pin canary passes",
        "# TYPE hermes_egress_dns_canary_ok gauge",
    ]
    for state in states:
        if state.get("dns") is not None:
            node = _label(state["node"])
            lines.append(f'hermes_egress_dns_canary_ok{{canary_node="{node}"}} {_ok(state["dns"])}')

    lines += [
        "# HELP hermes_omr_auth_canary_ok 1 when the MT6000 SS2022 auth canary passes",
        "# TYPE hermes_omr_auth_canary_ok gauge",
    ]
    for state in states:
        if state.get("omr") is not None:
            node = _label(state["node"])
            lines.append(f'hermes_omr_auth_canary_ok{{canary_node="{node}"}} {_ok(state["omr"])}')

    return "\n".join(lines) + "\n"


def _label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def write_atomic(path: str | Path, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, target)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--nodes", default="", help="comma-separated SSH targets")
    ap.add_argument("--textfile", required=True, help="Prometheus textfile path")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    nodes = [n.strip() for n in (args.nodes or "").split(",") if n.strip()]
    states = collect(nodes, timeout=args.timeout)
    text = render_metrics(states)
    try:
        write_atomic(args.textfile, text)
    except OSError as exc:
        print(f"[fleet-canary-metrics] write failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps({"nodes": states, "metrics": text}, indent=1))
    else:
        ok = [s["node"] for s in states if s["reachable"] and s.get("dns") is not None
              and _ok(s["dns"])]
        print(f"[fleet-canary-metrics] nodes={len(states)} ok={len(ok)} "
              f"unreachable={sum(1 for s in states if not s['reachable'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
