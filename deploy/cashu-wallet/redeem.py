#!/usr/bin/env python3
"""Native Cashu NUT-03 redeem gateway for the tollgate control plane.

Runs inside the pinned Python 3.12 container. Unlike `wallet.py` (parse and
amount check only), this script swaps the token's proofs at the mint and keeps
the result in a persistent wallet DB.

Input (environment):
  CASHU_TOKEN          cashuA / cashuB token
  CASHU_AMOUNT_MSAT    amount the receipt needs, in millisatoshis
  CASHU_EXPECTED_MINT  optional mint URL the token must belong to
  CASHU_MINT_URL       mint URL to swap at (required for redeem)
  CASHU_WALLET_DB      persistent wallet SQLite path (default /data/wallet.db)
  CASHU_REDEEM         "1" (default) to swap; "0" for parse-only

Output: one JSON object on stdout, exit code 0 even for a rejected token.
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path

try:  # pragma: no cover - exercised inside the container
    from cashu.core.base import Proof, TokenV3, TokenV4
    from cashu.wallet.wallet import Wallet
except Exception as exc:  # pragma: no cover
    print(json.dumps({"ok": False, "detail": f"cashu import failed: {exc}"}))
    raise SystemExit(0)


def decode(token_value: str) -> tuple[str, str, list[Proof]]:
    """Return (mint_url, unit, proofs) for a cashuA/cashuB token."""
    token_value = token_value.strip()
    if token_value.startswith("cashuB"):
        token = TokenV4.deserialize(token_value)
        # TokenV4Proof carries raw bytes; the wallet API wants Proof objects.
        proofs = [
            Proof(
                id=entry.i.hex(),
                amount=proof.a,
                secret=proof.s,
                C=proof.c.hex(),
                dleq=None,
                witness=proof.w,
            )
            for entry in token.t
            for proof in entry.p
        ]
        return str(token.m), str(token.u or "sat"), proofs
    token = TokenV3.deserialize(token_value)
    mint = str(token.token[0].mint) if token.token else ""
    proofs = [proof for entry in token.token for proof in entry.proofs]
    return mint, str(getattr(token, "_unit", "sat") or "sat"), proofs


def _wallet_db() -> str:
    db = os.environ.get("CASHU_WALLET_DB", "/data/wallet.db")
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    return db


async def _redeem(mint_url: str, proofs: list[Proof]) -> int:
    wallet = await Wallet.with_db(mint_url, _wallet_db(), "tollgate")
    await wallet.load_mint()
    keep, send = await wallet.redeem(proofs)
    return sum(proof.amount for proof in keep) + sum(proof.amount for proof in send)


def main() -> int:
    token_value = (os.environ.get("CASHU_TOKEN") or "").strip()
    expected_mint = (os.environ.get("CASHU_EXPECTED_MINT") or "").strip()
    mint_url = (os.environ.get("CASHU_MINT_URL") or "").strip().rstrip("/")
    redeem = (os.environ.get("CASHU_REDEEM", "1") or "1").lower() not in ("0", "false", "no")
    try:
        need_msat = int(os.environ.get("CASHU_AMOUNT_MSAT", "0"))
    except ValueError:
        print(json.dumps({"ok": False, "detail": "invalid CASHU_AMOUNT_MSAT"}))
        return 0
    if need_msat < 0:
        print(json.dumps({"ok": False, "detail": "negative amount"}))
        return 0
    if not token_value:
        print(json.dumps({"ok": False, "detail": "empty token"}))
        return 0

    try:
        mint, unit, proofs = decode(token_value)
    except Exception as exc:
        print(json.dumps({"ok": False, "detail": f"invalid token: {exc}"}))
        return 0

    if unit and unit not in ("sat", "satoshis"):
        print(json.dumps({"ok": False, "detail": f"unsupported token unit: {unit}"}))
        return 0
    if not proofs or any(proof.amount <= 0 for proof in proofs):
        print(json.dumps({"ok": False, "mint": mint, "detail": "empty or invalid proofs"}))
        return 0
    if expected_mint and mint != expected_mint:
        print(json.dumps({
            "ok": False, "mint": mint,
            "detail": f"mint mismatch: expected {expected_mint}",
        }))
        return 0

    face_sat = sum(proof.amount for proof in proofs)
    need_sat = (need_msat + 999) // 1000
    if face_sat < need_sat:
        print(json.dumps({
            "ok": False, "mint": mint, "amount_msat": face_sat * 1000,
            "detail": f"insufficient: have {face_sat} sat, need {need_sat}",
        }))
        return 0

    if not redeem:
        print(json.dumps({
            "ok": True, "mint": mint, "amount_msat": face_sat * 1000,
            "detail": "native token accepted (redeem disabled)",
        }))
        return 0

    if not mint_url:
        print(json.dumps({"ok": False, "mint": mint, "detail": "CASHU_MINT_URL is required to redeem"}))
        return 0
    if mint_url != mint:
        print(json.dumps({
            "ok": False, "mint": mint,
            "detail": f"CASHU_MINT_URL {mint_url} does not match token mint {mint}",
        }))
        return 0

    try:
        net_sat = asyncio.run(_redeem(mint_url, proofs))
    except sqlite3.Error as exc:
        print(json.dumps({"ok": False, "mint": mint, "detail": f"wallet db error: {exc}"}))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "mint": mint, "detail": f"redeem failed: {exc}"}))
        return 0

    print(json.dumps({
        "ok": True,
        "mint": mint,
        "amount_msat": face_sat * 1000,
        "received_msat": net_sat * 1000,
        "detail": f"native NUT-03 swap; received {net_sat} sat",
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
