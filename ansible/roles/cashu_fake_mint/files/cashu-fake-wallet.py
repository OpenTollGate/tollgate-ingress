#!/usr/bin/env python3
"""Test double for a Cashu wallet.

Reads CASHU_TOKEN and CASHU_AMOUNT_MSAT, decodes the fake mint's token, and
reports whether the proofs cover the amount. This is for integration tests
only; it does not contact a mint or perform a NUT-03 swap.
"""
from __future__ import annotations

import base64
import json
import os
import sys


def main() -> int:
    token = (os.environ.get("CASHU_TOKEN") or "").strip()
    try:
        need_msat = int(os.environ.get("CASHU_AMOUNT_MSAT", "0"))
    except ValueError:
        print(json.dumps({"ok": False, "detail": "invalid amount"}))
        return 0

    try:
        if not token.startswith("cashuA"):
            raise ValueError("not a cashuA token")
        payload = token[len("cashuA") :]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        mint = ""
        amount = 0
        for entry in data.get("token") or []:
            mint = entry.get("mint") or mint
            for proof in entry.get("proofs") or []:
                amount += int(proof.get("amount", 0))
    except Exception as exc:
        print(json.dumps({"ok": False, "detail": str(exc)}))
        return 0

    needed_sat = (need_msat + 999) // 1000
    if amount < needed_sat:
        print(
            json.dumps(
                {
                    "ok": False,
                    "mint": mint,
                    "amount_msat": amount * 1000,
                    "detail": f"insufficient: have {amount} sat, need {needed_sat}",
                }
            )
        )
        return 0

    print(
        json.dumps(
            {
                "ok": True,
                "mint": mint,
                "amount_msat": amount * 1000,
                "detail": "fake wallet accepted token",
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
