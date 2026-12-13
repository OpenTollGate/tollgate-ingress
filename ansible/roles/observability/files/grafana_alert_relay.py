#!/usr/bin/env python3
"""Receive Grafana webhook alerts and post a short summary to the operator channel.

Grafana's webhook contact point POSTs its alert payload here. The relay formats
a compact message and runs the manager's `operator_alert.py` over SSH, which
publishes to the existing `operator-alerts` Nostr/Buzz channel.

It runs on the observability host as the fleet SSH user. No credential is read
or stored here: the manager owns the alert channel key.
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_PORT = 9103
DEFAULT_TOPIC = "grafana-fleet-canary"


def format_alert(payload: dict) -> str:
    """Turn a Grafana webhook payload into a short, human-readable message."""
    status = str(payload.get("status") or "unknown")
    title = (
        payload.get("title")
        or (payload.get("commonLabels") or {}).get("alertname")
        or "Grafana alert"
    )
    lines = [f"Grafana: {title} [{status}]"]
    alerts = payload.get("alerts") or []
    for alert in alerts[:8]:
        labels = alert.get("labels") or {}
        annotations = alert.get("annotations") or {}
        name = labels.get("alertname") or title
        summary = (
            annotations.get("summary")
            or annotations.get("description")
            or ""
        )
        state = alert.get("status") or status
        line = f"- {name} [{state}]"
        if summary:
            line += f": {summary}"
        lines.append(line)
    if len(alerts) > 8:
        lines.append(f"- ... and {len(alerts) - 8} more")
    return "\n".join(lines)


def operator_alert_argv(
    *, manager: str, topic: str, text: str
) -> list[str]:
    remote = (
        f"~/.hermes/scripts/operator_alert.py "
        f"--topic {shlex.quote(topic)} "
        f"--text {shlex.quote(text)} "
        f"--cooldown 1800"
    )
    return [
        "ssh",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=8",
        "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=2",
        manager,
        remote,
    ]


def post_to_operator(*, manager: str, topic: str, text: str) -> bool:
    last_error = ""
    for attempt in range(3):
        try:
            r = subprocess.run(
                operator_alert_argv(manager=manager, topic=topic, text=text),
                capture_output=True,
                text=True,
                timeout=30,
            )
            if r.returncode == 0:
                return True
            last_error = (r.stderr or "").strip()[:300]
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"
        if attempt < 2:
            time.sleep(2)
    print(f"[grafana-alert-relay] operator_alert failed after retries: {last_error}",
          file=sys.stderr)
    return False


class Handler(BaseHTTPRequestHandler):
    manager = ""
    topic = DEFAULT_TOPIC

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] not in {"/grafana", "/"}:
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception as exc:  # noqa: BLE001
            self.send_error(400, f"invalid JSON: {exc}")
            return
        text = format_alert(payload if isinstance(payload, dict) else {})
        ok = post_to_operator(
            manager=self.manager, topic=self.topic, text=text
        )
        self.send_response(200 if ok else 502)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true}' if ok else b'{"ok": false}')

    def log_message(self, fmt: str, *args) -> None:
        print(f"[grafana-alert-relay] {fmt % args}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--manager", default="", help="SSH target that runs operator_alert.py")
    ap.add_argument("--topic", default=DEFAULT_TOPIC)
    args = ap.parse_args(argv)
    if not args.manager:
        print("[grafana-alert-relay] --manager is required", file=sys.stderr)
        return 2
    Handler.manager = args.manager
    Handler.topic = args.topic
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    print(f"[grafana-alert-relay] listening on {args.bind}:{args.port} "
          f"manager={args.manager} topic={args.topic}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
