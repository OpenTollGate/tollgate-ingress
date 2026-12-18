"""Tests for the fleet canary metrics collector."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "fcm", ROOT / "ansible/roles/observability/files/fleet_canary_metrics.py"
)
fcm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fcm)


def test_parse_pair():
    dns, omr = fcm.parse_pair(
        '{"ok": true}\n__SEP__\n{"ok": false, "reasons": ["socks_auth_failed"]}\n'
    )
    assert dns == {"ok": True}
    assert omr == {"ok": False, "reasons": ["socks_auth_failed"]}


def test_parse_pair_tolerates_garbage():
    assert fcm.parse_pair("") == (None, None)
    assert fcm.parse_pair("not json\n__SEP__\n{}") == (None, {})


def test_render_metrics():
    states = [
        {"node": "x280", "reachable": True, "dns": {"ok": True}, "omr": {"ok": True}},
        {"node": "x240", "reachable": True, "dns": {"ok": False}, "omr": None},
        {"node": "t440", "reachable": False, "dns": None, "omr": None},
    ]
    text = fcm.render_metrics(states, now=1234)
    assert 'hermes_egress_dns_canary_ok{canary_node="x280"} 1' in text
    assert 'hermes_egress_dns_canary_ok{canary_node="x240"} 0' in text
    assert 'hermes_omr_auth_canary_ok{canary_node="x280"} 1' in text
    assert 'hermes_fleet_canary_reachable{canary_node="t440"} 0' in text
    assert "hermes_fleet_canary_collector_up 1" in text
    assert "hermes_fleet_canary_last_run_timestamp_seconds 1234" in text


def test_missing_canaries_omit_metric_lines():
    text = fcm.render_metrics(
        [{"node": "x240", "reachable": True, "dns": None, "omr": None}], now=1
    )
    assert 'hermes_egress_dns_canary_ok{' not in text
    assert 'hermes_omr_auth_canary_ok{' not in text
    assert 'hermes_fleet_canary_reachable{canary_node="x240"} 1' in text


def test_ssh_argv_is_noninteractive():
    argv = fcm.ssh_argv("x280")
    assert "BatchMode=yes" in argv
    assert "ConnectTimeout=8" in argv
    assert argv[-2] == "x280"


def test_collect_treats_stdout_as_reachable(monkeypatch):
    class R:
        returncode = 1
        stdout = '{"ok": true}\n__SEP__\n'
        stderr = "bash: warning: setlocale: LC_ALL"

    monkeypatch.setattr(fcm, "_run", lambda *a, **k: R())
    states = fcm.collect(["x240"])
    assert states[0]["reachable"] is True
    assert states[0]["dns"] == {"ok": True}
    assert states[0]["error"] == ""


def test_collect_treats_empty_output_as_unreachable(monkeypatch):
    class R:
        returncode = 255
        stdout = ""
        stderr = "ssh: connect to host x240 port 22: Connection timed out"

    monkeypatch.setattr(fcm, "_run", lambda *a, **k: R())
    states = fcm.collect(["x240"])
    assert states[0]["reachable"] is False
    assert "Connection timed out" in states[0]["error"]


def test_parse_parts_three_documents():
    dns, omr, edge = fcm.parse_parts(
        '{"ok": true}\n__SEP__\n{"ok": false}\n__SEP__\n{"ok": true, "preferred_target": "fallback"}\n'
    )
    assert dns == {"ok": True}
    assert omr == {"ok": False}
    assert edge == {"ok": True, "preferred_target": "fallback"}


def test_render_public_edge_metrics():
    states = [{
        "node": "x280", "reachable": True, "dns": None, "omr": None,
        "public_edge": {
            "ok": True, "preferred_target": "fallback",
            "targets": {
                "direct": {"ok": False, "dns_ok": True, "tcp_ok": True, "tls_ok": False, "http_ok": False},
                "fallback": {"ok": True, "dns_ok": True, "tcp_ok": True, "tls_ok": True, "http_ok": True},
            },
        },
    }]
    text = fcm.render_metrics(states, now=1)
    assert 'hermes_public_edge_canary_ok{canary_node="x280",target="direct"} 0' in text
    assert 'hermes_public_edge_canary_ok{canary_node="x280",target="fallback"} 1' in text
    assert 'hermes_public_edge_canary_preferred_ok{canary_node="x280"} 1' in text
    assert 'hermes_public_edge_canary_hop_ok{canary_node="x280",target="direct",hop="tls"} 0' in text


def test_missing_public_edge_omits_metrics():
    text = fcm.render_metrics(
        [{"node": "x240", "reachable": True, "dns": None, "omr": None, "public_edge": None}], now=1
    )
    assert 'hermes_public_edge_canary_ok{' not in text
    assert 'hermes_public_edge_canary_preferred_ok{' not in text


def test_collect_local_reads_local_files(monkeypatch):
    monkeypatch.setattr(fcm, "_local_outputs", lambda: '{"ok":true}\n__SEP__\n\n__SEP__\n{"ok":false,"targets":{}}')
    states = fcm.collect(["hermes-nvme"])
    assert states[0]["reachable"] is True
    assert states[0]["dns"] == {"ok": True}
    assert states[0]["public_edge"] == {"ok": False, "targets": {}}
