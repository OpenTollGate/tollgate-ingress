#!/usr/bin/env python3
"""Native Cashu wallet check for the tollgate control plane.

Runs inside a pinned Python 3.12 container because the `cashu` package does
not build on this workstation's Python 3.14 (coincurve). It decodes a Cashu
token with the real library, pins the mint, and reports whether the proofs
cover the requested amount. It never prints the token or any secret.

Input (environment):
  CASHU_TOKEN          cashuA / cashuB token
  CASHU_AMOUNT_MSAT    amount the receipt needs, in millisatoshis
  CASHU_EXPECTED_MINT  optional mint URL the token must belong to

Output: one JSON object on stdout, exit code 0 even for a rejected token.
"""
from __future__ import annotations

import json
import os
import sys

try:  # pragma: no cover - exercised inside the container
    from cashu.core.base import TokenV3, TokenV4
except Exception as exc:  # pragma: no cover
    print(json.dumps({"ok": False, "detail": f"cashu import failed: {exc}"}))
    raise SystemExit(0)


def _proofs_v3(token: TokenV3) -> tuple[list[str], list[int], str]:
    mints: list[str] = []
    amounts: list[int] = []
    for entry in token.token:
        mint = str(getattr(entry, "mint", "") or "")
        if mint and mint not in mints:
            mints.append(mint)
        for proof in getattr(entry, "proofs", []) or []:
            amounts.append(int(getattr(proof, "amount", 0) or 0))
    return mints, amounts, str(getattr(token, "_unit", "") or "sat")


def _proofs_v4(token: TokenV4) -> tuple[list[str], list[int], str]:
    mint = str(getattr(token, "m", "") or "")
    amounts: list[int] = []
    for entry in getattr(token, "t", []) or []:
        for proof in getattr(entry, "p", []) or []:
            amounts.append(int(getattr(proof, "a", 0) or 0))
    return ([mint] if mint else []), amounts, str(getattr(token, "u", "") or "sat")


def decode(token_value: str) -> tuple[list[str], list[int], str]:
    token_value = token_value.strip()
    if token_value.startswith("cashuB"):
        return _proofs_v4(TokenV4.deserialize(token_value))
    return _proofs_v3(TokenV3.deserialize(token_value))


def main() -> int:
    token_value = (os.environ.get("CASHU_TOKEN") or "").strip()
    expected_mint = (os.environ.get("CASHU_EXPECTED_MINT") or "").strip()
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
        mints, amounts, unit = decode(token_value)
    except Exception as exc:
        print(json.dumps({"ok": False, "detail": f"invalid token: {exc}"}))
        return 0

    if unit and unit not in ("sat", "satoshis"):
        print(json.dumps({"ok": False, "detail": f"unsupported token unit: {unit}"}))
        return 0

    mint = mints[0] if mints else ""
    if len(mints) > 1:
        print(json.dumps({"ok": False, "detail": "token spans multiple mints"}))
        return 0
    if expected_mint and mint != expected_mint:
        print(
            json.dumps(
                {
                    "ok": False,
                    "mint": mint,
                    "detail": f"mint mismatch: expected {expected_mint}",
                }
            )
        )
        return 0
    if not amounts or any(amount <= 0 for amount in amounts):
        print(json.dumps({"ok": False, "mint": mint, "detail": "empty or invalid proofs"}))
        return 0

    amount_sat = sum(amounts)
    need_sat = (need_msat + 999) // 1000
    if amount_sat < need_sat:
        print(
            json.dumps(
                {
                    "ok": False,
                    "mint": mint,
                    "amount_msat": amount_sat * 1000,
                    "detail": f"insufficient: have {amount_sat} sat, need {need_sat}",
                }
            )
        )
        return 0

    print(
        json.dumps(
            {
                "ok": True,
                "mint": mint,
                "amount_msat": amount_sat * 1000,
                "detail": "native cashu token accepted",
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
