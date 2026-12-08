"""Cashu settlement boundary.

The control plane does not hold a wallet. It asks a `CashuGateway` to redeem a
token for the receipt total and records the result. The token itself is never
stored; only a SHA-256 hash and the mint's response are kept.

`MemoryCashu` is the test/dry-run gateway. A real adapter should implement
`CashuGateway.redeem` against the mint (NUT-03 swap or a Lightning-backed
payment) and return the same `CashuResult`.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from .allocator import NotFound
from .models import CashuPayment, utcnow
from .store import Store


@dataclass
class CashuResult:
    ok: bool
    mint: str = ""
    amount_msat: int = 0
    detail: str = ""


class CashuGateway(Protocol):
    def redeem(self, token: str, amount_msat: int) -> CashuResult:
        ...


class MemoryCashu:
    """A deterministic gateway for tests and dry runs."""

    def __init__(self) -> None:
        self.tokens: dict[str, tuple[str, int]] = {}

    def register(self, token: str, amount_msat: int, mint: str = "memory") -> None:
        if not token:
            raise ValueError("token is required")
        if amount_msat < 0:
            raise ValueError("amount_msat must be zero or positive")
        self.tokens[token] = (mint, amount_msat)

    def redeem(self, token: str, amount_msat: int) -> CashuResult:
        item = self.tokens.get(token)
        if item is None:
            return CashuResult(False, detail="unknown or spent token")
        mint, value = item
        if value < amount_msat:
            return CashuResult(
                False, mint, value, f"insufficient: have {value}, need {amount_msat}"
            )
        self.tokens.pop(token, None)
        return CashuResult(True, mint, value, "settled")


@dataclass
class CommandCashuGateway:
    """Delegate redemption to an operator-provided wallet command.

    The token is passed in `CASHU_TOKEN` and the amount in
    `CASHU_AMOUNT_MSAT`, not on the command line. The command must print a JSON
    object with `ok`, and optionally `mint`, `amount_msat` and `detail`.
    """

    command: str
    timeout: int = 30
    runner: object = None

    def __post_init__(self) -> None:
        if self.runner is None:
            self.runner = subprocess.run

    def redeem(self, token: str, amount_msat: int) -> CashuResult:
        env = os.environ.copy()
        env["CASHU_TOKEN"] = token
        env["CASHU_AMOUNT_MSAT"] = str(amount_msat)
        try:
            result = self.runner(
                self.command,
                shell=True,
                capture_output=True,
                text=True,
                env=env,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired:
            return CashuResult(False, detail="wallet command timed out")
        except Exception as exc:  # pragma: no cover - runner-specific
            return CashuResult(False, detail=str(exc))

        if result.returncode != 0:
            return CashuResult(
                False,
                detail=(result.stderr or "wallet command failed").strip()[:500],
            )
        try:
            data = json.loads((result.stdout or "").strip() or "{}")
        except json.JSONDecodeError:
            return CashuResult(False, detail="wallet output is not JSON")
        return CashuResult(
            ok=bool(data.get("ok")),
            mint=str(data.get("mint", "")),
            amount_msat=int(data.get("amount_msat", 0)),
            detail=str(data.get("detail", "")),
        )


class SettlementManager:
    def __init__(self, store: Store, gateway: CashuGateway):
        self.store = store
        self.gateway = gateway

    def settle_receipt(
        self,
        receipt_id: str,
        token: str,
        *,
        now: datetime | None = None,
    ) -> CashuPayment:
        if not token:
            raise ValueError("token is required")

        receipt = self.store.get_receipt(receipt_id)
        if receipt is None:
            raise NotFound(f"receipt not found: {receipt_id}")

        existing = self.store.get_settled_payment(receipt_id)
        if existing is not None:
            return existing

        try:
            result = self.gateway.redeem(token, receipt.msat)
        except Exception as exc:  # pragma: no cover - gateway-specific
            result = CashuResult(False, detail=str(exc))

        payment = CashuPayment(
            id=f"payment-{uuid.uuid4().hex[:16]}",
            receipt_id=receipt_id,
            mint=result.mint,
            amount_msat=receipt.msat,
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            state="settled" if result.ok else "failed",
            detail=result.detail,
            created_at=now or utcnow(),
        )
        self.store.add_cashu_payment(payment)
        return payment

    def list(self, receipt_id: str | None = None) -> list[CashuPayment]:
        return self.store.list_cashu_payments(receipt_id)
