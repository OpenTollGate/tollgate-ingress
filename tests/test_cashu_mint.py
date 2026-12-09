from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WALLET_DIR = ROOT / "deploy/cashu-wallet"
IMAGE = "tollgate/cashu-wallet:0.16.5-py312"


def test_redeem_assets_exist() -> None:
    for path in (WALLET_DIR / "redeem.py", WALLET_DIR / "cashu-native-redeem"):
        assert path.is_file(), path


def test_redeem_uses_the_native_swap_and_v4_tokens() -> None:
    text = (WALLET_DIR / "redeem.py").read_text()
    assert "TokenV4" in text
    assert "Wallet.with_db" in text
    assert "wallet.redeem(proofs)" in text
    assert "CASHU_REDEEM" in text
    assert "received_msat" in text


def test_redeem_wrapper_mounts_the_persistent_wallet() -> None:
    text = (WALLET_DIR / "cashu-native-redeem").read_text()
    assert "--network host" in text
    assert "-v \"$DATA_DIR:/data\"" in text
    assert "-e CASHU_TOKEN" in text
    assert "-e CASHU_MINT_URL" in text
    assert "--read-only" in text
    assert "--cap-drop ALL" in text


def test_dockerfile_copies_the_redeem_script() -> None:
    text = (WALLET_DIR / "Dockerfile").read_text()
    assert "COPY redeem.py /redeem.py" in text


def test_cashu_mint_role_and_playbook_exist() -> None:
    for path in (
        ROOT / "ansible/roles/cashu_mint/tasks/main.yml",
        ROOT / "ansible/roles/cashu_mint/defaults/main.yml",
        ROOT / "ansible/playbooks/cashu-mint.yml",
    ):
        assert path.is_file(), path


@pytest.mark.skipif(
    os.environ.get("TOLLGATE_DOCKER_TESTS") != "1"
    or not os.environ.get("CASHU_TEST_MINT")
    or shutil.which("docker") is None
    or subprocess.run(
        ["docker", "image", "inspect", IMAGE], capture_output=True
    ).returncode
    != 0,
    reason="set TOLLGATE_DOCKER_TESTS=1 and CASHU_TEST_MINT with the wallet image built",
)
def test_native_nut03_swap_against_a_mint() -> None:
    mint = os.environ["CASHU_TEST_MINT"]
    script = """
import asyncio, json
from cashu.wallet.wallet import Wallet
from cashu.core.base import Proof, TokenV3, TokenV4

MINT = os.environ["CASHU_TEST_MINT"]

def proofs_from_token(token):
    if token.startswith("cashuB"):
        t = TokenV4.deserialize(token)
        return [Proof(id=e.i.hex(), amount=p.a, secret=p.s, C=p.c.hex(), dleq=None, witness=p.w)
                for e in t.t for p in e.p]
    t = TokenV3.deserialize(token)
    return [p for e in t.token for p in e.proofs]

async def main():
    wa = await Wallet.with_db(MINT, "/data/wa.db", "wa")
    await wa.load_mint()
    q = await wa.request_mint(1000)
    await asyncio.sleep(5)
    proofs = await wa.mint(1000, q.quote)
    token = await wa.serialize_proofs(proofs)
    wb = await Wallet.with_db(MINT, "/data/wb.db", "wb")
    await wb.load_mint()
    keep, send = await wb.redeem(proofs_from_token(token))
    print(json.dumps({"minted": sum(p.amount for p in proofs),
                      "redeemed": sum(p.amount for p in keep) + sum(p.amount for p in send)}))
asyncio.run(main())
"""
    import os as _os  # noqa: PLC0415

    script = "import os\n" + script
    with tempfile.TemporaryDirectory() as tmp:
        _os.chmod(tmp, 0o777)
        path = Path(tmp) / "flow.py"
        path.write_text(script)
        result = subprocess.run(
            [
                "docker", "run", "--rm", "--network", "host",
                "--user", f"{os.getuid()}:{os.getgid()}",
                "-e", f"CASHU_TEST_MINT={mint}",
                "-e", "CASHU_DIR=/data",
                "-v", f"{tmp}:/data",
                "-v", f"{path}:/app/flow.py:ro",
                "--entrypoint", "python3", IMAGE, "/app/flow.py",
            ],
            capture_output=True,
            text=True,
            timeout=240,
        )
    assert result.returncode == 0, result.stderr
    assert '"redeemed":' in result.stdout
