#!/usr/bin/env python3
"""Add the live Network topology Canvas panel to the MT6000 bond dashboard.

The Canvas binds every node/edge box to its own status field (1=active green,
0=inactive grey) returned by one PromQL query over the `hermes_topology_*`
metrics emitted by hermes-orchestration's topology_exporter.py.

Usage:  python3 scripts/build_topology_panel.py [dashboards/mt6000-bond.json]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DASHBOARD = ROOT / "dashboards/mt6000-bond.json"
ROLE_DASHBOARD = (
    ROOT
    / "ansible/roles/observability/files/grafana/provisioning/dashboards/json/mt6000-bond.json"
)

DATASOURCE = {"type": "prometheus", "uid": "victoriametrics"}
ROW_ID = 75
PANEL_ID = 76

# Unified query: one series per element with label `el` = element id.
# nodes: id -> el; edges: from__to -> el
TOPOLOGY_EXPR = (
    'label_replace(hermes_topology_node_up, "el", "$1", "id", "(.*)") or '
    'label_join(hermes_topology_edge_up, "el", "__", "from", "to")'
)

GREEN = "green"
GREY = "dark-gray"

# name: (field id, label text, left, top, width, height, kind)
# kind: "node" uses hermes_topology_node_up; "edge" uses hermes_topology_edge_up
ELEMENTS: list[dict] = [
    # --- upstreams (top row) -------------------------------------------
    {"name": "internet", "field": "internet", "text": "Internet / upstreams", "left": 640, "top": 8, "w": 200, "h": 40, "kind": "node"},
    {"name": "enterssid", "field": "enterssid", "text": "EnterSSID 192.168.2.1\nlan5/wan4 · active", "left": 60, "top": 70, "w": 250, "h": 64, "kind": "node"},
    {"name": "stargate", "field": "stargate", "text": "StarGate (Wi-Fi STA)\nphy1-sta0/wwan5 · inactive", "left": 390, "top": 70, "w": 250, "h": 64, "kind": "node"},
    {"name": "nr7101", "field": "nr7101", "text": "NR7101 cellular\nlan3/wan3 · inactive", "left": 720, "top": 70, "w": 250, "h": 64, "kind": "node"},
    {"name": "sta24", "field": "sta24", "text": "sta24 alt\nphy0-sta0/wwan24 · inactive", "left": 1050, "top": 70, "w": 230, "h": 64, "kind": "node"},
    # --- core -----------------------------------------------------------
    {"name": "mt6000", "field": "mt6000", "text": "GL-MT6000 OpenMPTCProuter\nlan5/wan4 · phy1-sta0/wwan5 · lan3/wan3\ntun0 10.255.220.11 ↔ mqvpn0 10.255.220.1\nbr-private 192.168.50.1 = hermes-lan", "left": 300, "top": 210, "w": 560, "h": 110, "kind": "node"},
    {"name": "bond-server", "field": "bond-server", "text": "mptcp-hel1 bond-server\n167.235.218.44\nmqvpn0 10.255.220.1 · MPTCP endpoint\nomr-bonding 10.255.248.1", "left": 990, "top": 210, "w": 290, "h": 110, "kind": "node"},
    # --- hermes-lan -------------------------------------------------------
    {"name": "hermes-lan", "field": "hermes-lan", "text": "hermes-lan switch / AP\nbr-private 192.168.50.0/24", "left": 430, "top": 380, "w": 300, "h": 60, "kind": "node"},
    # --- lab routers ------------------------------------------------------
    {"name": "tollgate-9bd4", "field": "tollgate-9bd4", "text": "tollgate-9BD4 GL-MT3000\neth0 WAN 192.168.50.205\neth1 LAN 192.168.98.1", "left": 90, "top": 500, "w": 290, "h": 86, "kind": "node"},
    {"name": "tollgate-we84", "field": "tollgate-we84", "text": "tollgate-WE84 CF-WR632AX\nwan: no IP/default · br-lan 192.168.63.1\nbr-private 192.168.64.1", "left": 760, "top": 500, "w": 300, "h": 86, "kind": "node"},
    {"name": "tollgate-we84-wan", "field": "tollgate-we84-wan", "text": "WE84 WAN (inactive)", "left": 1110, "top": 500, "w": 170, "h": 50, "kind": "node"},
    {"name": "tollgate-9bd4-sta", "field": "tollgate-9bd4-sta", "text": "9BD4 STA → TollGate-MT6000", "left": 90, "top": 620, "w": 230, "h": 46, "kind": "node"},
    # --- x280 nics --------------------------------------------------------
    {"name": "x280", "field": "x280", "text": "x280\nfips0 · wlp59s0 192.168.2.12", "left": 430, "top": 620, "w": 300, "h": 60, "kind": "node"},
    {"name": "x280-lan98", "field": "x280-lan98", "text": "x280 enx6c6e0750c33b\n192.168.98.201", "left": 90, "top": 720, "w": 230, "h": 60, "kind": "node"},
    {"name": "x280-lan63", "field": "x280-lan63", "text": "x280 enx9c69d3ca3cfe\n192.168.63.244", "left": 760, "top": 720, "w": 230, "h": 60, "kind": "node"},
]

# edges: (source name, target name, field el = from__to as emitted)
EDGES: list[tuple[str, str, str]] = [
    ("mt6000", "enterssid", "mt6000__enterssid"),
    ("mt6000", "stargate", "mt6000__stargate"),
    ("mt6000", "nr7101", "mt6000__nr7101"),
    ("mt6000", "sta24", "mt6000__sta24"),
    ("mt6000", "bond-server", "mt6000__bond-server"),
    ("bond-server", "internet", "bond-server__internet"),
    ("mt6000", "hermes-lan", "mt6000__hermes-lan"),
    ("hermes-lan", "tollgate-9bd4", "hermes-lan__tollgate-9bd4"),
    ("hermes-lan", "tollgate-we84", "hermes-lan__tollgate-we84"),
    ("tollgate-9bd4", "x280-lan98", "tollgate-9bd4__x280-lan98"),
    ("tollgate-9bd4", "tollgate-9bd4-sta", "tollgate-9bd4__tollgate-9bd4-sta"),
    ("tollgate-we84", "x280-lan63", "tollgate-we84__x280-lan63"),
    ("x280", "x280-lan98", "x280__x280-lan98"),
    ("x280", "x280-lan63", "x280__x280-lan63"),
    ("x280", "enterssid", "x280__enterssid"),
    ("hermes-lan", "tollgate-we84-wan", "hermes-lan__tollgate-we84-wan"),
]


def _anchor(src: dict, dst: dict) -> tuple[dict, dict]:
    """Return normalized edge-attachment coords (-1..1) clipped to the box border."""
    sx = src["left"] + src["w"] / 2
    sy = src["top"] + src["h"] / 2
    dx = dst["left"] + dst["w"] / 2
    dy = dst["top"] + dst["h"] / 2

    def edge(cx, cy, w, h, tx, ty):
        vx, vy = tx - cx, ty - cy
        if vx == 0 and vy == 0:
            return {"x": 0, "y": 0}
        tx_ = (w / 2) / abs(vx) if vx else float("inf")
        ty_ = (h / 2) / abs(vy) if vy else float("inf")
        t = min(tx_, ty_)
        return {"x": round(vx * t / (w / 2), 3), "y": round(vy * t / (h / 2), 3)}

    return (
        edge(sx, sy, src["w"], src["h"], dx, dy),
        edge(dx, dy, dst["w"], dst["h"], sx, sy),
    )


def build_canvas_panel(y: int) -> dict:
    by_name = {e["name"]: e for e in ELEMENTS}
    elements = []
    for e in ELEMENTS:
        color_field = e["field"]
        elements.append(
            {
                "type": "rectangle",
                "name": e["name"],
                "config": {
                    "align": "center",
                    "valign": "middle",
                    "text": {"mode": "fixed", "fixed": e["text"]},
                    "size": 13,
                    "color": {"fixed": "text"},
                },
                "background": {
                    "color": {"field": color_field, "fixed": GREY},
                },
                "border": {
                    "width": 1,
                    "color": {"fixed": "dark-gray"},
                    "radius": 4,
                },
                "placement": {
                    "left": e["left"],
                    "top": e["top"],
                    "width": e["w"],
                    "height": e["h"],
                    "rotation": 0,
                },
                "constraint": {"horizontal": "left", "vertical": "top"},
                "connections": [],
            }
        )
    by_elem = {e["name"]: e for e in elements}
    for src_name, dst_name, field in EDGES:
        src, dst = by_element_pair(by_name, src_name, dst_name)
        s_coord, t_coord = _anchor(src, dst)
        by_elem[src_name]["connections"].append(
            {
                "source": s_coord,
                "target": t_coord,
                "targetName": dst_name,
                "path": "straight",
                "color": {"field": field, "fixed": GREY},
                "size": {"fixed": 3, "min": 1, "max": 10},
            }
        )

    panel = {
        "id": PANEL_ID,
        "type": "canvas",
        "title": "Network topology — active paths (green) vs inactive (grey)",
        "description": (
            "Live Hermes network topology. Elements and links are coloured from "
            "hermes_topology_node_up / hermes_topology_edge_up (1=active green, "
            "0=inactive grey). Shows the MT6000 OpenMPTCProuter, each upstream "
            "WAN leg, the mptcp-hel1 bond-server reached through the WANs, "
            "hermes-lan, the label/grid routers (9BD4 GL-MT3000, WE84 CF-WR632AX) "
            "and x280's wired NICs."
        ),
        "datasource": DATASOURCE,
        "gridPos": {"x": 0, "y": y, "w": 24, "h": 26},
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "mappings": [],
                "thresholds": {
                    "mode": "absolute",
                    "steps": [
                        {"color": GREY, "value": None},
                        {"color": GREEN, "value": 1},
                    ],
                },
            },
            "overrides": [],
        },
        "options": {
            "inlineEditing": False,
            "showAdvancedTypes": False,
            "panZoom": False,
            "zoomToContent": True,
            "tooltip": {"mode": "single"},
            "root": {
                "type": "frame",
                "name": "root",
                "background": {"color": {"fixed": "transparent"}},
                "border": {"color": {"fixed": "transparent"}},
                "constraint": {"horizontal": "left", "vertical": "top"},
                "placement": {"left": 0, "top": 0, "width": 1360, "height": 800},
                "elements": elements,
            },
        },
        "targets": [
            {
                "refId": "A",
                "datasource": DATASOURCE,
                "expr": TOPOLOGY_EXPR,
                "instant": True,
                "range": False,
                "format": "table",
            }
        ],
        "transformations": [
            {"id": "labelsToFields", "options": {"mode": "columns", "keepLabels": ["el"]}},
            # labelsToFields keeps one frame per Prometheus series; merge them
            # into a single frame so groupingToMatrix can pivot.
            {"id": "merge", "options": {}},
            {
                "id": "groupingToMatrix",
                "options": {
                    "columnField": "el",
                    "rowField": "Time",
                    "valueField": "Value",
                    "emptyValue": "null",
                },
            },
        ],
    }
    return panel


def by_element_pair(by_name: dict, src_name: str, dst_name: str) -> tuple[dict, dict]:
    return by_name[src_name], by_name[dst_name]


def apply(path: Path) -> None:
    data = json.loads(path.read_text())
    panels = data["panels"]
    had_topology = any(p.get("id") in (ROW_ID, PANEL_ID) for p in panels)
    panels = [p for p in panels if p.get("id") not in (ROW_ID, PANEL_ID)]
    if not had_topology:
        for p in panels:
            p["gridPos"]["y"] += 27
    row = {
        "id": ROW_ID,
        "type": "row",
        "title": "Network topology",
        "collapsed": False,
        "gridPos": {"x": 0, "y": 0, "w": 24, "h": 1},
        "panels": [],
    }
    canvas = build_canvas_panel(1)
    data["panels"] = [row, canvas] + panels
    path.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DASHBOARD
    apply(target)
    if len(sys.argv) <= 1 and ROLE_DASHBOARD.is_file():
        ROLE_DASHBOARD.write_text(target.read_text())
    print(f"added topology canvas to {target}")
