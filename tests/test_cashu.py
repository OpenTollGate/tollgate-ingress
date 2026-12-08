from __future__ import annotations

import pytest

from tollgate_ingress import (
    CommandCashuGateway,
    CommitManager,
    MemoryCashu,
    MeterStore,
    Protocol,
    Provider,
    QuoteManager,
    ReceiptManager,
    Service,
    ServiceType,
    SettlementManager,
    Store,
)


@pytest.fixture()
def store(tmp_path):
    db = Store(tmp_path / "cashu.db")
    db.initialize()
    db.add_provider(Provider(id="p1", name="Test", payment_methods=["cashu"]))
    db.add_service(
        Service(
            id="s1",
            provider_id="p1",
            type=ServiceType.INGRESS,
            protocol=Protocol.TCP,
            public_ip="203.0.113.10",
            port_start=10000,
            port_end=10000,
            target="fd00::1:8080",
        )
    )
    yield db
    db.close()


@pytest.fixture()
def receipt(store):
    quote = QuoteManager(store).create("s1", 1000, rate_msat_per_byte=2)
    commit, leases = CommitManager(store).commit(
        quote.id, "payer", "idem-settle"
    )
    MeterStore(store).record(leases[0].id, "egress", 10)
    return ReceiptManager(store).create(commit.id, leases[0].id)


def test_settle_receipt_and_hash_token(store, receipt) -> None:
    gateway = MemoryCashu()
    gateway.register("cashuA-test-token", receipt.msat, "mint.test")
    payment = SettlementManager(store, gateway).settle_receipt(
        receipt.id, "cashuA-test-token"
    )
    assert payment.state == "settled"
    assert payment.mint == "mint.test"
    assert payment.amount_msat == receipt.msat
    assert payment.token_hash != "cashuA-test-token"
    assert len(payment.token_hash) == 64


def test_replay_returns_the_settled_payment(store, receipt) -> None:
    gateway = MemoryCashu()
    gateway.register("token-1", receipt.msat)
    manager = SettlementManager(store, gateway)
    first = manager.settle_receipt(receipt.id, "token-1")
    replay = manager.settle_receipt(receipt.id, "different-token")
    assert replay.id == first.id
    assert len(manager.list(receipt.id)) == 1


def test_insufficient_token_then_retry(store, receipt) -> None:
    gateway = MemoryCashu()
    gateway.register("small", receipt.msat - 1)
    manager = SettlementManager(store, gateway)

    failed = manager.settle_receipt(receipt.id, "small")
    assert failed.state == "failed"
    assert "insufficient" in failed.detail

    gateway.register("enough", receipt.msat)
    settled = manager.settle_receipt(receipt.id, "enough")
    assert settled.state == "settled"
    assert len(manager.list(receipt.id)) == 2


def test_unknown_token_fails(store, receipt) -> None:
    payment = SettlementManager(store, MemoryCashu()).settle_receipt(
        receipt.id, "unknown"
    )
    assert payment.state == "failed"
    assert "unknown" in payment.detail


def test_command_gateway(tmp_path) -> None:
    script = tmp_path / "wallet.sh"
    script.write_text(
        "#!/bin/sh\n"
        'if [ "$CASHU_TOKEN" = "token-ok" ]; then\n'
        '  printf \'{"ok":true,"mint":"mint.test","amount_msat":%s}\\n\' "$CASHU_AMOUNT_MSAT"\n'
        "else\n"
        '  printf \'{"ok":false,"detail":"bad token"}\\n\'\n'
        "fi\n"
    )
    script.chmod(0o755)
    gateway = CommandCashuGateway(str(script), timeout=5)

    ok = gateway.redeem("token-ok", 1200)
    assert ok.ok is True
    assert ok.mint == "mint.test"
    assert ok.amount_msat == 1200

    bad = gateway.redeem("token-bad", 1200)
    assert bad.ok is False
    assert "bad token" in bad.detail


def test_command_gateway_failure_and_bad_json(tmp_path) -> None:
    failed = tmp_path / "failed.sh"
    failed.write_text("#!/bin/sh\necho boom >&2\nexit 2\n")
    failed.chmod(0o755)
    result = CommandCashuGateway(str(failed)).redeem("token", 1)
    assert result.ok is False
    assert "boom" in result.detail

    not_json = tmp_path / "not-json.sh"
    not_json.write_text("#!/bin/sh\necho not-json\n")
    not_json.chmod(0o755)
    result = CommandCashuGateway(str(not_json)).redeem("token", 1)
    assert result.ok is False
    assert "not JSON" in result.detail
