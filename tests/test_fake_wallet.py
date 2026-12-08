from __future__ import annotations

import base64
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WALLET = ROOT / "ansible/roles/cashu_fake_mint/files/cashu-fake-wallet.py"


def token(amount: int) -> str:
    payload = {
        "token": [
            {
                "mint": "http://127.0.0.1:3338",
                "proofs": [{"amount": amount, "id": "00", "secret": "x", "C": "02"}],
            }
        ],
        "unit": "sat",
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return "cashuA" + encoded


def run(token_value: str, amount_msat: int):
    env = {
        "PATH": os.environ.get("PATH", ""),
        "CASHU_TOKEN": token_value,
        "CASHU_AMOUNT_MSAT": str(amount_msat),
    }
    result = subprocess.run(
        ["python3", str(WALLET)],
        env=env,
        capture_output=True,
        text=True,
    )
    return result.returncode, json.loads(result.stdout)


def test_fake_wallet_accepts_covering_token() -> None:
    code, out = run(token(5), 5000)
    assert code == 0
    assert out["ok"] is True
    assert out["mint"] == "http://127.0.0.1:3338"
    assert out["amount_msat"] == 5000


def test_fake_wallet_rejects_short_token() -> None:
    code, out = run(token(1), 5000)
    assert code == 0
    assert out["ok"] is False
    assert "insufficient" in out["detail"]


def test_fake_wallet_rejects_garbage() -> None:
    code, out = run("not-a-token", 1000)
    assert code == 0
    assert out["ok"] is False


def test_ansible_assets_exist() -> None:
    for path in (
        "ansible/roles/cashu_fake_mint/tasks/main.yml",
        "ansible/roles/cashu_fake_mint/defaults/main.yml",
        "ansible/playbooks/cashu-fake-mint.yml",
        "ansible/inventory/cashu.yml",
    ):
        assert (ROOT / path).is_file(), path
