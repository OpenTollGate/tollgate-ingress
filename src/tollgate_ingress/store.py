"""SQLite store for the control-plane core.

SQLite keeps the first slice reproducible and dependency-free. The interface
is deliberately small so a Postgres/API adapter can be added without changing
the allocator or the DNS reconciler.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .models import (
    CashuPayment,
    Commit,
    DnsRecord,
    DnsRecordType,
    Endpoint,
    Lease,
    LeaseState,
    Meter,
    MeterDirection,
    Protocol,
    Provider,
    ProviderGroup,
    Quote,
    QuoteState,
    Receipt,
    Service,
    ServiceType,
    Tunnel,
    Vip,
    from_iso,
    to_iso,
    utcnow,
)

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    jurisdiction TEXT NOT NULL DEFAULT '',
    payment_methods TEXT NOT NULL DEFAULT '[]',
    reputation REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_groups (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    providers TEXT NOT NULL DEFAULT '[]',
    dns_name TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL DEFAULT 'dns',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vips (
    id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES provider_groups(id),
    address TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'dns',
    health TEXT NOT NULL DEFAULT 'unknown',
    priority INTEGER NOT NULL DEFAULT 100,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS services (
    id TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL REFERENCES providers(id),
    service_type TEXT NOT NULL,
    protocol TEXT NOT NULL,
    public_ip TEXT NOT NULL DEFAULT '',
    port_start INTEGER NOT NULL DEFAULT 0,
    port_end INTEGER NOT NULL DEFAULT 0,
    target TEXT NOT NULL DEFAULT '',
    dns_name TEXT NOT NULL DEFAULT '',
    tls_mode TEXT NOT NULL DEFAULT 'none',
    health TEXT NOT NULL DEFAULT 'unknown',
    aup TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS endpoints (
    id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(id),
    public_ip TEXT NOT NULL,
    path TEXT NOT NULL,
    health TEXT NOT NULL DEFAULT 'unknown',
    priority INTEGER NOT NULL DEFAULT 100,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tunnels (
    id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(id),
    ingress_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    health TEXT NOT NULL DEFAULT 'unknown',
    priority INTEGER NOT NULL DEFAULT 100,
    desired INTEGER NOT NULL DEFAULT 1,
    start_command TEXT NOT NULL DEFAULT '',
    stop_command TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tunnels_service ON tunnels(service_id);

CREATE TABLE IF NOT EXISTS leases (
    id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(id),
    payer_id TEXT NOT NULL,
    public_ip TEXT NOT NULL,
    protocol TEXT NOT NULL,
    port_start INTEGER NOT NULL,
    port_end INTEGER NOT NULL,
    target TEXT NOT NULL,
    state TEXT NOT NULL,
    expires_at TEXT,
    quota_bytes INTEGER NOT NULL DEFAULT 0,
    used_bytes INTEGER NOT NULL DEFAULT 0,
    dns_name TEXT NOT NULL DEFAULT '',
    dedicated_ip INTEGER NOT NULL DEFAULT 0,
    ptr_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_leases_overlap
    ON leases(public_ip, protocol, port_start, port_end);
CREATE INDEX IF NOT EXISTS idx_leases_state ON leases(state);

CREATE TABLE IF NOT EXISTS quotes (
    id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(id),
    provider_id TEXT NOT NULL,
    price_msat INTEGER NOT NULL DEFAULT 0,
    rate_msat_per_byte INTEGER NOT NULL DEFAULT 0,
    unit TEXT NOT NULL DEFAULT 'byte',
    amount INTEGER NOT NULL DEFAULT 0,
    package TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'open',
    expires_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS commits (
    id TEXT PRIMARY KEY,
    quote_id TEXT NOT NULL REFERENCES quotes(id),
    payer_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL DEFAULT 'committed',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS commit_leases (
    commit_id TEXT NOT NULL REFERENCES commits(id),
    lease_id TEXT NOT NULL REFERENCES leases(id),
    quote_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (commit_id, lease_id)
);

CREATE TABLE IF NOT EXISTS commit_quotes (
    commit_id TEXT NOT NULL REFERENCES commits(id),
    quote_id TEXT NOT NULL REFERENCES quotes(id),
    PRIMARY KEY (commit_id, quote_id)
);

CREATE TABLE IF NOT EXISTS meters (
    lease_id TEXT NOT NULL REFERENCES leases(id),
    direction TEXT NOT NULL,
    bytes INTEGER NOT NULL DEFAULT 0,
    packets INTEGER NOT NULL DEFAULT 0,
    connections INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (lease_id, direction)
);

CREATE TABLE IF NOT EXISTS receipts (
    id TEXT PRIMARY KEY,
    commit_id TEXT NOT NULL REFERENCES commits(id),
    lease_id TEXT NOT NULL REFERENCES leases(id),
    provider_id TEXT NOT NULL,
    bytes_in INTEGER NOT NULL DEFAULT 0,
    bytes_out INTEGER NOT NULL DEFAULT 0,
    msat INTEGER NOT NULL DEFAULT 0,
    signature TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cashu_payments (
    id TEXT PRIMARY KEY,
    receipt_id TEXT NOT NULL REFERENCES receipts(id),
    mint TEXT NOT NULL DEFAULT '',
    amount_msat INTEGER NOT NULL DEFAULT 0,
    token_hash TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cashu_receipt ON cashu_payments(receipt_id);

CREATE TABLE IF NOT EXISTS dns_records (
    zone TEXT NOT NULL,
    name TEXT NOT NULL,
    record_type TEXT NOT NULL,
    value TEXT NOT NULL,
    ttl INTEGER NOT NULL DEFAULT 60,
    lease_id TEXT NOT NULL DEFAULT '',
    owned INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (zone, name, record_type)
);
"""


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        # FastAPI runs sync endpoints in a threadpool; SQLite serializes writes,
        # but the connection must be allowed to cross threads.
        self.conn = sqlite3.connect(
            self.path, isolation_level=None, check_same_thread=False
        )
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def initialize(self) -> None:
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Add the multi-leg quote column to pre-existing databases."""
        columns = {
            row["name"]
            for row in self.conn.execute("PRAGMA table_info(commit_leases)")
        }
        if "quote_id" not in columns:
            self.conn.execute(
                "ALTER TABLE commit_leases ADD COLUMN quote_id TEXT NOT NULL DEFAULT ''"
            )
        meter_columns = {
            row["name"]
            for row in self.conn.execute("PRAGMA table_info(meters)")
        }
        if "packets" not in meter_columns:
            self.conn.execute(
                "ALTER TABLE meters ADD COLUMN packets INTEGER NOT NULL DEFAULT 0"
            )

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    # --- providers ---------------------------------------------------------

    def add_provider(self, provider: Provider) -> Provider:
        self.conn.execute(
            """
            INSERT INTO providers
                (id, name, jurisdiction, payment_methods, reputation, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                provider.id,
                provider.name,
                provider.jurisdiction,
                json.dumps(provider.payment_methods),
                provider.reputation,
                to_iso(provider.created_at),
            ),
        )
        return provider

    def get_provider(self, provider_id: str) -> Provider | None:
        row = self.conn.execute(
            "SELECT * FROM providers WHERE id = ?", (provider_id,)
        ).fetchone()
        return self._provider(row) if row else None

    def list_providers(self) -> list[Provider]:
        rows = self.conn.execute(
            "SELECT * FROM providers ORDER BY id"
        ).fetchall()
        return [self._provider(row) for row in rows]

    # --- provider groups and VIPs -----------------------------------------

    def add_provider_group(self, group: ProviderGroup) -> ProviderGroup:
        self.conn.execute(
            """
            INSERT INTO provider_groups
                (id, name, providers, dns_name, tier, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                group.id,
                group.name,
                json.dumps(group.providers),
                group.dns_name,
                group.tier,
                to_iso(group.created_at),
            ),
        )
        return group

    def get_provider_group(self, group_id: str) -> ProviderGroup | None:
        row = self.conn.execute(
            "SELECT * FROM provider_groups WHERE id = ?", (group_id,)
        ).fetchone()
        return self._provider_group(row) if row else None

    def list_provider_groups(self) -> list[ProviderGroup]:
        rows = self.conn.execute(
            "SELECT * FROM provider_groups ORDER BY id"
        ).fetchall()
        return [self._provider_group(row) for row in rows]

    def add_vip(self, vip: Vip) -> Vip:
        self.conn.execute(
            """
            INSERT INTO vips
                (id, group_id, address, kind, health, priority, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                vip.id,
                vip.group_id,
                vip.address,
                vip.kind,
                vip.health,
                vip.priority,
                to_iso(vip.created_at),
            ),
        )
        return vip

    def get_vip(self, vip_id: str) -> Vip | None:
        row = self.conn.execute(
            "SELECT * FROM vips WHERE id = ?", (vip_id,)
        ).fetchone()
        return self._vip(row) if row else None

    def list_vips(self, group_id: str | None = None) -> list[Vip]:
        if group_id:
            rows = self.conn.execute(
                "SELECT * FROM vips WHERE group_id = ? ORDER BY priority, id",
                (group_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM vips ORDER BY group_id, priority, id"
            ).fetchall()
        return [self._vip(row) for row in rows]

    def set_vip_health(self, vip_id: str, health: str) -> Vip | None:
        self.conn.execute(
            "UPDATE vips SET health = ? WHERE id = ?", (health, vip_id)
        )
        return self.get_vip(vip_id)

    # --- services ----------------------------------------------------------

    def add_service(self, service: Service) -> Service:
        self.conn.execute(
            """
            INSERT INTO services
                (id, provider_id, service_type, protocol, public_ip, port_start,
                 port_end, target, dns_name, tls_mode, health, aup, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                service.id,
                service.provider_id,
                service.type.value,
                service.protocol.value,
                service.public_ip,
                service.port_start,
                service.port_end,
                service.target,
                service.dns_name,
                service.tls_mode,
                service.health,
                service.aup,
                to_iso(service.created_at),
            ),
        )
        return service

    def get_service(self, service_id: str) -> Service | None:
        row = self.conn.execute(
            "SELECT * FROM services WHERE id = ?", (service_id,)
        ).fetchone()
        return self._service(row) if row else None

    def list_services(self) -> list[Service]:
        rows = self.conn.execute("SELECT * FROM services ORDER BY id").fetchall()
        return [self._service(row) for row in rows]

    # --- endpoints ---------------------------------------------------------

    def add_endpoint(self, endpoint: Endpoint) -> Endpoint:
        self.conn.execute(
            """
            INSERT INTO endpoints
                (id, service_id, public_ip, path, health, priority, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                endpoint.id,
                endpoint.service_id,
                endpoint.public_ip,
                endpoint.path,
                endpoint.health,
                endpoint.priority,
                to_iso(endpoint.created_at),
            ),
        )
        return endpoint

    def list_endpoints(self, service_id: str | None = None) -> list[Endpoint]:
        if service_id:
            rows = self.conn.execute(
                "SELECT * FROM endpoints WHERE service_id = ? ORDER BY priority, id",
                (service_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM endpoints ORDER BY service_id, priority, id"
            ).fetchall()
        return [self._endpoint(row) for row in rows]

    def get_endpoint(self, endpoint_id: str) -> Endpoint | None:
        row = self.conn.execute(
            "SELECT * FROM endpoints WHERE id = ?", (endpoint_id,)
        ).fetchone()
        return self._endpoint(row) if row else None

    def set_endpoint_health(self, endpoint_id: str, health: str) -> Endpoint | None:
        self.conn.execute(
            "UPDATE endpoints SET health = ? WHERE id = ?", (health, endpoint_id)
        )
        return self.get_endpoint(endpoint_id)

    # --- tunnels -----------------------------------------------------------

    def add_tunnel(self, tunnel: Tunnel) -> Tunnel:
        self.conn.execute(
            """
            INSERT INTO tunnels
                (id, service_id, ingress_id, kind, endpoint, health, priority,
                 desired, start_command, stop_command, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tunnel.id,
                tunnel.service_id,
                tunnel.ingress_id,
                tunnel.kind,
                tunnel.endpoint,
                tunnel.health,
                tunnel.priority,
                int(tunnel.desired),
                tunnel.start_command,
                tunnel.stop_command,
                to_iso(tunnel.created_at),
                to_iso(tunnel.updated_at),
            ),
        )
        return tunnel

    def get_tunnel(self, tunnel_id: str) -> Tunnel | None:
        row = self.conn.execute(
            "SELECT * FROM tunnels WHERE id = ?", (tunnel_id,)
        ).fetchone()
        return self._tunnel(row) if row else None

    def list_tunnels(self, service_id: str | None = None) -> list[Tunnel]:
        if service_id:
            rows = self.conn.execute(
                "SELECT * FROM tunnels WHERE service_id = ? ORDER BY priority DESC, id",
                (service_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM tunnels ORDER BY service_id, priority DESC, id"
            ).fetchall()
        return [self._tunnel(row) for row in rows]

    def set_tunnel_health(self, tunnel_id: str, health: str) -> Tunnel | None:
        self.conn.execute(
            "UPDATE tunnels SET health = ?, updated_at = ? WHERE id = ?",
            (health, to_iso(utcnow()), tunnel_id),
        )
        return self.get_tunnel(tunnel_id)

    def set_tunnel_desired(self, tunnel_id: str, desired: bool) -> Tunnel | None:
        self.conn.execute(
            "UPDATE tunnels SET desired = ?, updated_at = ? WHERE id = ?",
            (int(desired), to_iso(utcnow()), tunnel_id),
        )
        return self.get_tunnel(tunnel_id)

    # --- leases ------------------------------------------------------------

    def overlapping_leases(
        self,
        public_ip: str,
        protocol: Protocol | str,
        port_start: int,
        port_end: int,
        states: list[LeaseState | str] | None = None,
    ) -> list[Lease]:
        if states is None:
            states = [
                LeaseState.QUOTED,
                LeaseState.COMMITTED,
                LeaseState.ACTIVE,
            ]
        state_values = [
            state.value if isinstance(state, LeaseState) else str(state)
            for state in states
        ]
        placeholders = ",".join("?" for _ in state_values)
        proto = protocol.value if isinstance(protocol, Protocol) else str(protocol)
        rows = self.conn.execute(
            f"""
            SELECT * FROM leases
            WHERE public_ip = ? AND protocol = ?
              AND state IN ({placeholders})
              AND NOT (port_end < ? OR port_start > ?)
            ORDER BY port_start
            """,
            (public_ip, proto, *state_values, port_start, port_end),
        ).fetchall()
        return [self._lease(row) for row in rows]

    def add_lease(self, lease: Lease) -> Lease:
        self.conn.execute(
            """
            INSERT INTO leases
                (id, service_id, payer_id, public_ip, protocol, port_start,
                 port_end, target, state, expires_at, quota_bytes, used_bytes,
                 dns_name, dedicated_ip, ptr_name, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lease.id,
                lease.service_id,
                lease.payer_id,
                lease.public_ip,
                lease.protocol.value,
                lease.port_start,
                lease.port_end,
                lease.target,
                lease.state.value,
                to_iso(lease.expires_at),
                lease.quota_bytes,
                lease.used_bytes,
                lease.dns_name,
                int(lease.dedicated_ip),
                lease.ptr_name,
                to_iso(lease.created_at),
                to_iso(lease.updated_at),
            ),
        )
        return lease

    def get_lease(self, lease_id: str) -> Lease | None:
        row = self.conn.execute(
            "SELECT * FROM leases WHERE id = ?", (lease_id,)
        ).fetchone()
        return self._lease(row) if row else None

    def list_leases(
        self,
        state: LeaseState | str | None = None,
        service_id: str | None = None,
    ) -> list[Lease]:
        clauses: list[str] = []
        values: list[object] = []
        if state is not None:
            clauses.append("state = ?")
            values.append(state.value if isinstance(state, LeaseState) else str(state))
        if service_id is not None:
            clauses.append("service_id = ?")
            values.append(service_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"SELECT * FROM leases {where} ORDER BY created_at, id", values
        ).fetchall()
        return [self._lease(row) for row in rows]

    def set_lease_state(
        self, lease_id: str, state: LeaseState | str, now=None
    ) -> Lease | None:
        when = now or utcnow()
        value = state.value if isinstance(state, LeaseState) else str(state)
        self.conn.execute(
            "UPDATE leases SET state = ?, updated_at = ? WHERE id = ?",
            (value, to_iso(when), lease_id),
        )
        return self.get_lease(lease_id)

    def renew_lease(self, lease_id: str, expires_at, now=None) -> Lease | None:
        when = now or utcnow()
        self.conn.execute(
            "UPDATE leases SET expires_at = ?, updated_at = ? WHERE id = ?",
            (to_iso(expires_at), to_iso(when), lease_id),
        )
        return self.get_lease(lease_id)

    def record_usage(self, lease_id: str, byte_count: int, now=None) -> Lease | None:
        when = now or utcnow()
        self.conn.execute(
            """
            UPDATE leases
            SET used_bytes = used_bytes + ?, updated_at = ?
            WHERE id = ?
            """,
            (int(byte_count), to_iso(when), lease_id),
        )
        return self.get_lease(lease_id)

    def expire_leases(self, now=None) -> int:
        when = now or utcnow()
        cursor = self.conn.execute(
            """
            UPDATE leases
            SET state = ?, updated_at = ?
            WHERE state IN (?, ?, ?)
              AND expires_at IS NOT NULL
              AND expires_at <= ?
            """,
            (
                LeaseState.EXPIRED.value,
                to_iso(when),
                LeaseState.QUOTED.value,
                LeaseState.COMMITTED.value,
                LeaseState.ACTIVE.value,
                to_iso(when),
            ),
        )
        return cursor.rowcount

    # --- quotes ------------------------------------------------------------

    def add_quote(self, quote: Quote) -> Quote:
        self.conn.execute(
            """
            INSERT INTO quotes
                (id, service_id, provider_id, price_msat, rate_msat_per_byte,
                 unit, amount, package, state, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                quote.id,
                quote.service_id,
                quote.provider_id,
                quote.price_msat,
                quote.rate_msat_per_byte,
                quote.unit,
                quote.amount,
                quote.package,
                quote.state.value,
                to_iso(quote.expires_at),
                to_iso(quote.created_at),
            ),
        )
        return quote

    def get_quote(self, quote_id: str) -> Quote | None:
        row = self.conn.execute(
            "SELECT * FROM quotes WHERE id = ?", (quote_id,)
        ).fetchone()
        return self._quote(row) if row else None

    def list_quotes(self, state: QuoteState | str | None = None) -> list[Quote]:
        if state is None:
            rows = self.conn.execute(
                "SELECT * FROM quotes ORDER BY created_at, id"
            ).fetchall()
        else:
            value = state.value if isinstance(state, QuoteState) else str(state)
            rows = self.conn.execute(
                "SELECT * FROM quotes WHERE state = ? ORDER BY created_at, id",
                (value,),
            ).fetchall()
        return [self._quote(row) for row in rows]

    def set_quote_state(
        self, quote_id: str, state: QuoteState | str
    ) -> Quote | None:
        value = state.value if isinstance(state, QuoteState) else str(state)
        self.conn.execute(
            "UPDATE quotes SET state = ? WHERE id = ?", (value, quote_id)
        )
        return self.get_quote(quote_id)

    def expire_quotes(self, now=None) -> int:
        when = now or utcnow()
        cursor = self.conn.execute(
            """
            UPDATE quotes
            SET state = ?
            WHERE state = ?
              AND expires_at IS NOT NULL
              AND expires_at <= ?
            """,
            (QuoteState.EXPIRED.value, QuoteState.OPEN.value, to_iso(when)),
        )
        return cursor.rowcount

    # --- commits -----------------------------------------------------------

    def add_commit(self, commit: Commit) -> Commit:
        self.conn.execute(
            """
            INSERT INTO commits
                (id, quote_id, payer_id, idempotency_key, state, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                commit.id,
                commit.quote_id,
                commit.payer_id,
                commit.idempotency_key,
                commit.state,
                to_iso(commit.created_at),
            ),
        )
        return commit

    def get_commit(self, commit_id: str) -> Commit | None:
        row = self.conn.execute(
            "SELECT * FROM commits WHERE id = ?", (commit_id,)
        ).fetchone()
        return self._commit(row) if row else None

    def get_commit_by_idempotency(self, key: str) -> Commit | None:
        row = self.conn.execute(
            "SELECT * FROM commits WHERE idempotency_key = ?", (key,)
        ).fetchone()
        return self._commit(row) if row else None

    def list_commits(self) -> list[Commit]:
        rows = self.conn.execute(
            "SELECT * FROM commits ORDER BY created_at, id"
        ).fetchall()
        return [self._commit(row) for row in rows]

    def link_commit_lease(
        self, commit_id: str, lease_id: str, quote_id: str = ""
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO commit_leases (commit_id, lease_id, quote_id)
            VALUES (?, ?, ?)
            """,
            (commit_id, lease_id, quote_id),
        )

    def link_commit_quote(self, commit_id: str, quote_id: str) -> None:
        self.conn.execute(
            "INSERT INTO commit_quotes (commit_id, quote_id) VALUES (?, ?)",
            (commit_id, quote_id),
        )

    def list_commit_quotes(self, commit_id: str) -> list[Quote]:
        rows = self.conn.execute(
            """
            SELECT quotes.*
            FROM quotes
            JOIN commit_quotes ON commit_quotes.quote_id = quotes.id
            WHERE commit_quotes.commit_id = ?
            ORDER BY commit_quotes.rowid
            """,
            (commit_id,),
        ).fetchall()
        return [self._quote(row) for row in rows]

    def get_quote_for_lease(self, commit_id: str, lease_id: str) -> Quote | None:
        row = self.conn.execute(
            """
            SELECT quotes.*
            FROM quotes
            JOIN commit_leases ON commit_leases.quote_id = quotes.id
            WHERE commit_leases.commit_id = ? AND commit_leases.lease_id = ?
            """,
            (commit_id, lease_id),
        ).fetchone()
        if row:
            return self._quote(row)
        commit = self.get_commit(commit_id)
        return self.get_quote(commit.quote_id) if commit else None

    def list_commit_leases(self, commit_id: str) -> list[Lease]:
        rows = self.conn.execute(
            """
            SELECT leases.*
            FROM leases
            JOIN commit_leases ON commit_leases.lease_id = leases.id
            WHERE commit_leases.commit_id = ?
            ORDER BY commit_leases.rowid
            """,
            (commit_id,),
        ).fetchall()
        return [self._lease(row) for row in rows]

    # --- meters ------------------------------------------------------------

    def upsert_meter(self, meter: Meter) -> Meter:
        self.conn.execute(
            """
            INSERT INTO meters
                (lease_id, direction, bytes, packets, connections, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(lease_id, direction) DO UPDATE SET
                bytes = meters.bytes + excluded.bytes,
                packets = meters.packets + excluded.packets,
                connections = meters.connections + excluded.connections,
                updated_at = excluded.updated_at
            """,
            (
                meter.lease_id,
                meter.direction.value,
                meter.bytes,
                meter.packets,
                meter.connections,
                to_iso(meter.updated_at),
            ),
        )
        updated = self.get_meter(meter.lease_id, meter.direction)
        assert updated is not None
        return updated

    def get_meter(
        self, lease_id: str, direction: MeterDirection | str
    ) -> Meter | None:
        value = (
            direction.value
            if isinstance(direction, MeterDirection)
            else str(direction)
        )
        row = self.conn.execute(
            "SELECT * FROM meters WHERE lease_id = ? AND direction = ?",
            (lease_id, value),
        ).fetchone()
        return self._meter(row) if row else None

    def list_meters(self, lease_id: str | None = None) -> list[Meter]:
        if lease_id:
            rows = self.conn.execute(
                "SELECT * FROM meters WHERE lease_id = ? ORDER BY direction",
                (lease_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM meters ORDER BY lease_id, direction"
            ).fetchall()
        return [self._meter(row) for row in rows]

    # --- receipts ----------------------------------------------------------

    def add_receipt(self, receipt: Receipt) -> Receipt:
        self.conn.execute(
            """
            INSERT INTO receipts
                (id, commit_id, lease_id, provider_id, bytes_in, bytes_out,
                 msat, signature, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                receipt.id,
                receipt.commit_id,
                receipt.lease_id,
                receipt.provider_id,
                receipt.bytes_in,
                receipt.bytes_out,
                receipt.msat,
                receipt.signature,
                to_iso(receipt.created_at),
            ),
        )
        return receipt

    def list_receipts(self, commit_id: str | None = None) -> list[Receipt]:
        if commit_id:
            rows = self.conn.execute(
                "SELECT * FROM receipts WHERE commit_id = ? ORDER BY created_at, id",
                (commit_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM receipts ORDER BY created_at, id"
            ).fetchall()
        return [self._receipt(row) for row in rows]

    def get_receipt(self, receipt_id: str) -> Receipt | None:
        row = self.conn.execute(
            "SELECT * FROM receipts WHERE id = ?", (receipt_id,)
        ).fetchone()
        return self._receipt(row) if row else None

    # --- Cashu settlement --------------------------------------------------

    def add_cashu_payment(self, payment: CashuPayment) -> CashuPayment:
        self.conn.execute(
            """
            INSERT INTO cashu_payments
                (id, receipt_id, mint, amount_msat, token_hash, state, detail,
                 created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payment.id,
                payment.receipt_id,
                payment.mint,
                payment.amount_msat,
                payment.token_hash,
                payment.state,
                payment.detail,
                to_iso(payment.created_at),
            ),
        )
        return payment

    def get_cashu_payment(self, payment_id: str) -> CashuPayment | None:
        row = self.conn.execute(
            "SELECT * FROM cashu_payments WHERE id = ?", (payment_id,)
        ).fetchone()
        return self._cashu_payment(row) if row else None

    def list_cashu_payments(
        self, receipt_id: str | None = None
    ) -> list[CashuPayment]:
        if receipt_id:
            rows = self.conn.execute(
                "SELECT * FROM cashu_payments WHERE receipt_id = ? ORDER BY created_at, id",
                (receipt_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM cashu_payments ORDER BY created_at, id"
            ).fetchall()
        return [self._cashu_payment(row) for row in rows]

    def get_settled_payment(self, receipt_id: str) -> CashuPayment | None:
        row = self.conn.execute(
            """
            SELECT * FROM cashu_payments
            WHERE receipt_id = ? AND state = 'settled'
            ORDER BY created_at
            LIMIT 1
            """,
            (receipt_id,),
        ).fetchone()
        return self._cashu_payment(row) if row else None

    # --- DNS projection ----------------------------------------------------

    def upsert_dns_record(self, record: DnsRecord) -> DnsRecord:
        self.conn.execute(
            """
            INSERT INTO dns_records
                (zone, name, record_type, value, ttl, lease_id, owned, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(zone, name, record_type) DO UPDATE SET
                value = excluded.value,
                ttl = excluded.ttl,
                lease_id = excluded.lease_id,
                owned = excluded.owned,
                updated_at = excluded.updated_at
            """,
            (
                record.zone,
                record.name,
                record.type.value,
                record.value,
                record.ttl,
                record.lease_id,
                int(record.owned),
                to_iso(record.updated_at),
            ),
        )
        return record

    def list_dns_records(self, zone: str) -> list[DnsRecord]:
        rows = self.conn.execute(
            "SELECT * FROM dns_records WHERE zone = ? ORDER BY name, record_type",
            (zone,),
        ).fetchall()
        return [self._dns(row) for row in rows]

    def delete_dns_record(
        self, zone: str, name: str, record_type: DnsRecordType | str
    ) -> None:
        value = (
            record_type.value
            if isinstance(record_type, DnsRecordType)
            else str(record_type)
        )
        self.conn.execute(
            "DELETE FROM dns_records WHERE zone = ? AND name = ? AND record_type = ?",
            (zone, name, value),
        )

    def counts(self) -> dict[str, int]:
        tables = (
            "providers",
            "provider_groups",
            "vips",
            "services",
            "endpoints",
            "tunnels",
            "leases",
            "quotes",
            "commits",
            "meters",
            "receipts",
            "cashu_payments",
            "dns_records",
        )
        return {
            table: self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in tables
        }

    # --- row conversion ----------------------------------------------------

    @staticmethod
    def _provider(row: sqlite3.Row) -> Provider:
        return Provider(
            id=row["id"],
            name=row["name"],
            jurisdiction=row["jurisdiction"],
            payment_methods=json.loads(row["payment_methods"] or "[]"),
            reputation=row["reputation"],
            created_at=from_iso(row["created_at"]),
        )

    @staticmethod
    def _provider_group(row: sqlite3.Row) -> ProviderGroup:
        return ProviderGroup(
            id=row["id"],
            name=row["name"],
            providers=json.loads(row["providers"] or "[]"),
            dns_name=row["dns_name"],
            tier=row["tier"],
            created_at=from_iso(row["created_at"]),
        )

    @staticmethod
    def _vip(row: sqlite3.Row) -> Vip:
        return Vip(
            id=row["id"],
            group_id=row["group_id"],
            address=row["address"],
            kind=row["kind"],
            health=row["health"],
            priority=row["priority"],
            created_at=from_iso(row["created_at"]),
        )

    @staticmethod
    def _service(row: sqlite3.Row) -> Service:
        return Service(
            id=row["id"],
            provider_id=row["provider_id"],
            type=ServiceType(row["service_type"]),
            protocol=Protocol(row["protocol"]),
            public_ip=row["public_ip"],
            port_start=row["port_start"],
            port_end=row["port_end"],
            target=row["target"],
            dns_name=row["dns_name"],
            tls_mode=row["tls_mode"],
            health=row["health"],
            aup=row["aup"],
            created_at=from_iso(row["created_at"]),
        )

    @staticmethod
    def _endpoint(row: sqlite3.Row) -> Endpoint:
        return Endpoint(
            id=row["id"],
            service_id=row["service_id"],
            public_ip=row["public_ip"],
            path=row["path"],
            health=row["health"],
            priority=row["priority"],
            created_at=from_iso(row["created_at"]),
        )

    @staticmethod
    def _tunnel(row: sqlite3.Row) -> Tunnel:
        return Tunnel(
            id=row["id"],
            service_id=row["service_id"],
            ingress_id=row["ingress_id"],
            kind=row["kind"],
            endpoint=row["endpoint"],
            health=row["health"],
            priority=row["priority"],
            desired=bool(row["desired"]),
            start_command=row["start_command"],
            stop_command=row["stop_command"],
            created_at=from_iso(row["created_at"]),
            updated_at=from_iso(row["updated_at"]),
        )

    @staticmethod
    def _lease(row: sqlite3.Row) -> Lease:
        return Lease(
            id=row["id"],
            service_id=row["service_id"],
            payer_id=row["payer_id"],
            public_ip=row["public_ip"],
            protocol=Protocol(row["protocol"]),
            port_start=row["port_start"],
            port_end=row["port_end"],
            target=row["target"],
            state=LeaseState(row["state"]),
            expires_at=from_iso(row["expires_at"]),
            quota_bytes=row["quota_bytes"],
            used_bytes=row["used_bytes"],
            dns_name=row["dns_name"],
            dedicated_ip=bool(row["dedicated_ip"]),
            ptr_name=row["ptr_name"],
            created_at=from_iso(row["created_at"]),
            updated_at=from_iso(row["updated_at"]),
        )

    @staticmethod
    def _dns(row: sqlite3.Row) -> DnsRecord:
        return DnsRecord(
            zone=row["zone"],
            name=row["name"],
            type=DnsRecordType(row["record_type"]),
            value=row["value"],
            ttl=row["ttl"],
            lease_id=row["lease_id"],
            owned=bool(row["owned"]),
            updated_at=from_iso(row["updated_at"]),
        )

    @staticmethod
    def _quote(row: sqlite3.Row) -> Quote:
        return Quote(
            id=row["id"],
            service_id=row["service_id"],
            provider_id=row["provider_id"],
            price_msat=row["price_msat"],
            rate_msat_per_byte=row["rate_msat_per_byte"],
            unit=row["unit"],
            amount=row["amount"],
            package=row["package"],
            state=QuoteState(row["state"]),
            expires_at=from_iso(row["expires_at"]),
            created_at=from_iso(row["created_at"]),
        )

    @staticmethod
    def _commit(row: sqlite3.Row) -> Commit:
        return Commit(
            id=row["id"],
            quote_id=row["quote_id"],
            payer_id=row["payer_id"],
            idempotency_key=row["idempotency_key"],
            state=row["state"],
            created_at=from_iso(row["created_at"]),
        )

    @staticmethod
    def _meter(row: sqlite3.Row) -> Meter:
        return Meter(
            lease_id=row["lease_id"],
            direction=MeterDirection(row["direction"]),
            bytes=row["bytes"],
            packets=row["packets"],
            connections=row["connections"],
            updated_at=from_iso(row["updated_at"]),
        )

    @staticmethod
    def _receipt(row: sqlite3.Row) -> Receipt:
        return Receipt(
            id=row["id"],
            commit_id=row["commit_id"],
            lease_id=row["lease_id"],
            provider_id=row["provider_id"],
            bytes_in=row["bytes_in"],
            bytes_out=row["bytes_out"],
            msat=row["msat"],
            signature=row["signature"],
            created_at=from_iso(row["created_at"]),
        )

    @staticmethod
    def _cashu_payment(row: sqlite3.Row) -> CashuPayment:
        return CashuPayment(
            id=row["id"],
            receipt_id=row["receipt_id"],
            mint=row["mint"],
            amount_msat=row["amount_msat"],
            token_hash=row["token_hash"],
            state=row["state"],
            detail=row["detail"],
            created_at=from_iso(row["created_at"]),
        )
