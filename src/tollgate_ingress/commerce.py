"""Quote, commit, metering and receipts.

A quote is a priced offer. A commit is the atomic purchase that turns it into
one or more leases. Meters are directional counters per lease. A receipt is a
snapshot of usage and price, ready for Cashu settlement.

This slice deliberately keeps settlement out of the store: it records the
amount and a signature placeholder, and the Cashu adapter can replace the
signature when it exists.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from .allocator import LeaseAllocator, NotFound
from .models import (
    Commit,
    Lease,
    Meter,
    MeterDirection,
    Protocol,
    Quote,
    QuoteState,
    Receipt,
    utcnow,
)
from .store import Store


class CommerceError(Exception):
    """Base class for quote/commit/meter failures."""


class QuoteNotOpen(CommerceError):
    """The quote was already committed or expired."""


class QuoteExpired(QuoteNotOpen):
    """The quote's expiry has passed."""


class QuoteManager:
    def __init__(self, store: Store):
        self.store = store

    def create(
        self,
        service_id: str,
        price_msat: int,
        *,
        rate_msat_per_byte: int = 0,
        unit: str = "byte",
        amount: int = 0,
        package: str = "",
        ttl_seconds: int = 300,
        now: datetime | None = None,
    ) -> Quote:
        service = self.store.get_service(service_id)
        if service is None:
            raise NotFound(f"service not found: {service_id}")
        if price_msat < 0 or rate_msat_per_byte < 0:
            raise ValueError("price and rate must be zero or positive")
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds must be zero or positive")

        when = now or utcnow()
        quote = Quote(
            id=f"quote-{uuid.uuid4().hex[:16]}",
            service_id=service.id,
            provider_id=service.provider_id,
            price_msat=price_msat,
            rate_msat_per_byte=rate_msat_per_byte,
            unit=unit,
            amount=amount,
            package=package,
            state=QuoteState.OPEN,
            expires_at=when + timedelta(seconds=ttl_seconds),
            created_at=when,
        )
        self.store.add_quote(quote)
        return quote

    def get(self, quote_id: str) -> Quote | None:
        return self.store.get_quote(quote_id)

    def list(self, state: QuoteState | str | None = None) -> list[Quote]:
        return self.store.list_quotes(state)

    def expire(self, now: datetime | None = None) -> int:
        return self.store.expire_quotes(now)


@dataclass
class CommitRequest:
    """One leg of a commit: a quote plus optional allocation overrides."""

    quote_id: str
    public_ip: str | None = None
    protocol: Protocol | str | None = None
    port: int | None = None
    port_start: int | None = None
    port_end: int | None = None
    target: str | None = None
    ttl_seconds: int | None = None
    quota_bytes: int = 0
    dns_name: str = ""
    dedicated_ip: bool = False
    ptr_name: str = ""


class CommitManager:
    def __init__(self, store: Store, allocator: LeaseAllocator | None = None):
        self.store = store
        self.allocator = allocator or LeaseAllocator(store)

    def commit(
        self,
        quote_id: str,
        payer_id: str,
        idempotency_key: str,
        *,
        public_ip: str | None = None,
        protocol=None,
        port: int | None = None,
        port_start: int | None = None,
        port_end: int | None = None,
        target: str | None = None,
        ttl_seconds: int | None = None,
        quota_bytes: int = 0,
        dns_name: str = "",
        dedicated_ip: bool = False,
        ptr_name: str = "",
        now: datetime | None = None,
    ) -> tuple[Commit, list[Lease]]:
        return self.commit_many(
            payer_id,
            idempotency_key,
            [
                CommitRequest(
                    quote_id=quote_id,
                    public_ip=public_ip,
                    protocol=protocol,
                    port=port,
                    port_start=port_start,
                    port_end=port_end,
                    target=target,
                    ttl_seconds=ttl_seconds,
                    quota_bytes=quota_bytes,
                    dns_name=dns_name,
                    dedicated_ip=dedicated_ip,
                    ptr_name=ptr_name,
                )
            ],
            now=now,
        )

    def commit_many(
        self,
        payer_id: str,
        idempotency_key: str,
        requests: list[CommitRequest],
        *,
        now: datetime | None = None,
    ) -> tuple[Commit, list[Lease]]:
        if not idempotency_key:
            raise ValueError("idempotency_key is required")
        if not requests:
            raise ValueError("at least one commit request is required")
        quote_ids = [request.quote_id for request in requests]
        if len(set(quote_ids)) != len(quote_ids):
            raise ValueError("a quote cannot appear twice in one commit")

        when = now or utcnow()
        self.store.expire_quotes(when)

        existing = self.store.get_commit_by_idempotency(idempotency_key)
        if existing is not None:
            return existing, self.store.list_commit_leases(existing.id)

        try:
            with self.store.transaction():
                existing = self.store.get_commit_by_idempotency(idempotency_key)
                if existing is not None:
                    return existing, self.store.list_commit_leases(existing.id)

                leases: list[Lease] = []
                for request in requests:
                    quote = self.store.get_quote(request.quote_id)
                    if quote is None:
                        raise NotFound(f"quote not found: {request.quote_id}")
                    self._require_open(quote, when)

                    ttl = request.ttl_seconds
                    if ttl is None:
                        ttl = (
                            quote.amount
                            if quote.unit == "second" and quote.amount > 0
                            else 3600
                        )

                    lease = self.allocator.allocate(
                        quote.service_id,
                        payer_id,
                        public_ip=request.public_ip,
                        protocol=request.protocol,
                        port=request.port,
                        port_start=request.port_start,
                        port_end=request.port_end,
                        target=request.target,
                        ttl_seconds=ttl,
                        quota_bytes=request.quota_bytes,
                        dns_name=request.dns_name,
                        dedicated_ip=request.dedicated_ip,
                        ptr_name=request.ptr_name,
                        now=when,
                        _in_transaction=True,
                    )
                    leases.append(lease)

                commit = Commit(
                    id=f"commit-{uuid.uuid4().hex[:16]}",
                    quote_id=quote_ids[0],
                    payer_id=payer_id,
                    idempotency_key=idempotency_key,
                    state="committed",
                    created_at=when,
                )
                self.store.add_commit(commit)
                for request, lease in zip(requests, leases):
                    self.store.link_commit_lease(
                        commit.id, lease.id, request.quote_id
                    )
                    self.store.link_commit_quote(commit.id, request.quote_id)
                    self.store.set_quote_state(
                        request.quote_id, QuoteState.COMMITTED
                    )
        except sqlite3.IntegrityError:
            existing = self.store.get_commit_by_idempotency(idempotency_key)
            if existing is not None:
                return existing, self.store.list_commit_leases(existing.id)
            raise

        return commit, leases

    @staticmethod
    def _require_open(quote: Quote, when: datetime) -> None:
        if quote.expires_at is not None and quote.expires_at <= when:
            raise QuoteExpired(f"quote {quote.id} expired at {quote.expires_at}")
        if quote.state is not QuoteState.OPEN:
            raise QuoteNotOpen(f"quote {quote.id} is {quote.state.value}")


class MeterStore:
    def __init__(self, store: Store):
        self.store = store

    def record(
        self,
        lease_id: str,
        direction: MeterDirection | str,
        byte_count: int,
        *,
        packets: int = 0,
        connections: int = 0,
        now: datetime | None = None,
    ) -> Meter:
        lease = self.store.get_lease(lease_id)
        if lease is None:
            raise NotFound(f"lease not found: {lease_id}")
        if byte_count < 0 or packets < 0 or connections < 0:
            raise ValueError(
                "byte_count, packets and connections must be zero or positive"
            )

        when = now or utcnow()
        meter = Meter(
            lease_id=lease_id,
            direction=MeterDirection(direction),
            bytes=byte_count,
            packets=packets,
            connections=connections,
            updated_at=when,
        )
        updated = self.store.upsert_meter(meter)
        # Keep the lease total in sync; quota exhaustion moves the lease to expired.
        LeaseAllocator(self.store).record_usage(lease_id, byte_count, when)
        return updated

    def list(self, lease_id: str | None = None) -> list[Meter]:
        return self.store.list_meters(lease_id)


class ReceiptManager:
    def __init__(self, store: Store):
        self.store = store

    def create(
        self,
        commit_id: str,
        lease_id: str,
        *,
        now: datetime | None = None,
    ) -> Receipt:
        commit = self.store.get_commit(commit_id)
        if commit is None:
            raise NotFound(f"commit not found: {commit_id}")
        leases = {lease.id: lease for lease in self.store.list_commit_leases(commit_id)}
        if lease_id not in leases:
            raise NotFound(f"lease {lease_id} is not part of commit {commit_id}")
        quote = self.store.get_quote_for_lease(commit_id, lease_id)
        if quote is None:
            raise NotFound(f"quote not found for lease {lease_id}")

        meters = {
            meter.direction: meter for meter in self.store.list_meters(lease_id)
        }
        bytes_in = meters.get(MeterDirection.INGRESS, Meter(lease_id, MeterDirection.INGRESS)).bytes
        bytes_out = meters.get(MeterDirection.EGRESS, Meter(lease_id, MeterDirection.EGRESS)).bytes
        msat = quote.price_msat + quote.rate_msat_per_byte * (bytes_in + bytes_out)

        when = now or utcnow()
        receipt = Receipt(
            id=f"receipt-{uuid.uuid4().hex[:16]}",
            commit_id=commit_id,
            lease_id=lease_id,
            provider_id=quote.provider_id,
            bytes_in=bytes_in,
            bytes_out=bytes_out,
            msat=msat,
            signature="",
            created_at=when,
        )
        self.store.add_receipt(receipt)
        return receipt

    def list(self, commit_id: str | None = None) -> list[Receipt]:
        return self.store.list_receipts(commit_id)
