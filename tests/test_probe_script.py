from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "tollgate-ingress-probe.sh"


def test_script_syntax() -> None:
    subprocess.run(["sh", "-n", str(SCRIPT)], check=True)


def test_units() -> None:
    service = (ROOT / "deploy/systemd/tollgate-ingress-probe.service").read_text()
    timer = (ROOT / "deploy/systemd/tollgate-ingress-probe.timer").read_text()
    assert "ExecStart=/usr/local/sbin/tollgate-ingress-probe.sh" in service
    assert "EnvironmentFile=-/etc/tollgate-ingress/probe.env" in service
    assert "OnUnitActiveSec=60s" in timer
    assert "Unit=tollgate-ingress-probe.service" in timer


def run_probe(tmp_path, exit_code: int):
    fake = tmp_path / "fake-tollgate-ingress"
    fake.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$@" > "$FAKE_LOG"\n'
        'exit "${FAKE_EXIT:-0}"\n'
    )
    fake.chmod(0o755)
    log = tmp_path / "args.log"
    alert = tmp_path / "alert.txt"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "TOLLGATE_PROBE_ENV": "/dev/null",
        "TOLLGATE_BIN": str(fake),
        "TOLLGATE_DB": str(tmp_path / "ingress.db"),
        "TOLLGATE_SERVICE": "web",
        "TOLLGATE_URL": "https://{host}/health",
        "TOLLGATE_ALERT_COMMAND": f"printf alert > {alert}",
        "FAKE_LOG": str(log),
        "FAKE_EXIT": str(exit_code),
    }
    result = subprocess.run(
        ["sh", str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
    )
    return result, log, alert


def test_probe_success_does_not_alert(tmp_path) -> None:
    result, log, alert = run_probe(tmp_path, 0)
    assert result.returncode == 0
    assert "synthetic-probe" in log.read_text()
    assert alert.exists() is False


def test_probe_failure_runs_alert(tmp_path) -> None:
    result, log, alert = run_probe(tmp_path, 1)
    assert result.returncode == 1
    args = log.read_text()
    assert "synthetic-probe" in args
    assert "--service" in args
    assert alert.read_text() == "alert"
