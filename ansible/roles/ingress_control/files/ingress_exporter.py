#!/usr/bin/env python3
"""Prometheus exporter for the tollgate-ingress SQLite control plane.

Loopback-only. Each table becomes one gauge so the dashboard can show what the
ingress control plane is actually tracking (leases, quotes, meters, receipts,
Cashu payments) without exposing the API or the database.
"""

from __future__ import annotations

import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = os.environ.get("TOLLGATE_INGRESS_DB", "/opt/tollgate-ingress/ingress.db")
BIND = os.environ.get("INGRESS_EXPORTER_BIND", "127.0.0.1")
PORT = int(os.environ.get("INGRESS_EXPORTER_PORT", "9102"))

TABLES = (
    "providers",
    "provider_groups",
    "vips",
    "services",
    "endpoints",
    "tunnels",
    "leases",
    "quotes",
    "commits",
    "meters",
    "receipts",
    "cashu_payments",
    "dns_records",
)


def counts() -> dict[str, int]:
    try:
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return {}
    out: dict[str, int] = {}
    try:
        for table in TABLES:
            try:
                out[table] = con.execute(
                    f"SELECT COUNT(*) FROM {table}"
                ).fetchone()[0]
            except sqlite3.Error:
                out[table] = 0
    finally:
        con.close()
    return out


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - http.server API
        if self.path != "/metrics":
            self.send_response(404)
            self.end_headers()
            return
        lines = [
            "# HELP tollgate_ingress_exporter_up 1 when the control-plane DB is readable",
            "# TYPE tollgate_ingress_exporter_up gauge",
            "tollgate_ingress_exporter_up 1",
        ]
        for table, value in sorted(counts().items()):
            lines.append(f"# TYPE tollgate_ingress_{table}_total gauge")
            lines.append(f"tollgate_ingress_{table}_total {value}")
        body = ("\n".join(lines) + "\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        return


if __name__ == "__main__":
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
