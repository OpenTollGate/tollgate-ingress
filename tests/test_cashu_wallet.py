from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WALLET_DIR = ROOT / "deploy/cashu-wallet"
WALLET = WALLET_DIR / "wallet.py"
WRAPPER = WALLET_DIR / "cashu-native-wallet"
IMAGE = "tollgate/cashu-wallet:0.16.5-py312"


def _token(amount: int, mint: str = "http://127.0.0.1:3338") -> str:
    payload = {
        "token": [
            {
                "mint": mint,
                "proofs": [{"amount": amount, "id": "00", "secret": "x", "C": "02"}],
            }
        ],
        "unit": "sat",
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return "cashuA" + encoded


def test_wallet_assets_exist() -> None:
    for path in (WALLET, WRAPPER, WALLET_DIR / "Dockerfile"):
        assert path.is_file(), path


def test_wrapper_forwards_token_via_environment() -> None:
    text = WRAPPER.read_text()
    assert "-e CASHU_TOKEN" in text
    assert "-e CASHU_AMOUNT_MSAT" in text
    assert "--network none" in text
    assert "--read-only" in text
    assert "CASHU_TOKEN=" not in text


def test_image_pins_the_buildable_toolchain() -> None:
    text = (WALLET_DIR / "Dockerfile").read_text()
    assert "python:3.12" in text
    assert 'cashu==0.16.5' in text
    assert 'marshmallow<4' in text


def test_ansible_role_and_playbook_exist() -> None:
    for path in (
        ROOT / "ansible/roles/cashu_wallet/tasks/main.yml",
        ROOT / "ansible/roles/cashu_wallet/defaults/main.yml",
        ROOT / "ansible/playbooks/cashu-wallet.yml",
    ):
        assert path.is_file(), path


def _run(token: str, amount_msat: int, mint: str = "") -> dict:
    env = dict(os.environ)
    env.update(
        CASHU_TOKEN=token,
        CASHU_AMOUNT_MSAT=str(amount_msat),
        CASHU_EXPECTED_MINT=mint,
    )
    result = subprocess.run(
        [str(WRAPPER)], env=env, capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(
    os.environ.get("TOLLGATE_DOCKER_TESTS") != "1"
    or shutil.which("docker") is None
    or subprocess.run(
        ["docker", "image", "inspect", IMAGE],
        capture_output=True,
    ).returncode
    != 0,
    reason="set TOLLGATE_DOCKER_TESTS=1 and build the wallet image",
)
def test_container_accepts_and_rejects() -> None:
    accepted = _run(_token(5), 5000, "http://127.0.0.1:3338")
    assert accepted["ok"] is True
    assert accepted["amount_msat"] == 5000

    short = _run(_token(1), 5000)
    assert short["ok"] is False
    assert "insufficient" in short["detail"]

    wrong = _run(_token(5), 1000, "https://mint.example")
    assert wrong["ok"] is False
    assert "mint mismatch" in wrong["detail"]
