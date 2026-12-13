"""Tests for the Grafana -> operator alert relay."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "gar", ROOT / "ansible/roles/observability/files/grafana_alert_relay.py"
)
gar = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gar)


def test_format_alert_firing():
    text = gar.format_alert({
        "status": "firing",
        "title": "Fleet canaries",
        "alerts": [{
            "status": "firing",
            "labels": {"alertname": "Egress DNS canary failing"},
            "annotations": {"summary": "DNS pin canary is failing"},
        }],
    })
    assert "Fleet canaries [firing]" in text
    assert "Egress DNS canary failing [firing]: DNS pin canary is failing" in text


def test_format_alert_resolved_and_truncates():
    alerts = [{
        "status": "resolved",
        "labels": {"alertname": f"a{i}"},
        "annotations": {"summary": "s"},
    } for i in range(10)]
    text = gar.format_alert({"status": "resolved", "alerts": alerts})
    assert "[resolved]" in text
    assert "and 2 more" in text


def test_operator_alert_argv_is_safe():
    argv = gar.operator_alert_argv(
        manager="c03rad0r@cobrador", topic="t", text="a b ' c"
    )
    assert argv[0] == "ssh"
    assert "BatchMode=yes" in argv
    assert argv[-2] == "c03rad0r@cobrador"
    assert "--topic t" in argv[-1]
    assert "a b" in argv[-1]


def test_post_to_operator_retries_transient_failure(monkeypatch):
    calls = []

    class Fail:
        returncode = 1
        stderr = "ssh: connect to host cobrador.fips port 22: Connection timed out"

    class Ok:
        returncode = 0
        stderr = ""

    responses = [Fail(), Fail(), Ok()]
    monkeypatch.setattr(gar.subprocess, "run",
                        lambda *a, **k: calls.append(1) or responses.pop(0))
    monkeypatch.setattr(gar.time, "sleep", lambda _s: None)
    assert gar.post_to_operator(manager="m", topic="t", text="x") is True
    assert len(calls) == 3
