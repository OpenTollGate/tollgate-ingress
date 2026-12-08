from __future__ import annotations

import pytest

from tollgate_ingress import (
    GroupSelector,
    NotFound,
    ProviderGroup,
    Receipt,
    Store,
    Vip,
    settlement_split,
)


@pytest.fixture()
def store(tmp_path):
    db = Store(tmp_path / "groups.db")
    db.initialize()
    db.add_provider_group(
        ProviderGroup(
            id="g1",
            name="EU ingress",
            providers=["p1", "p2"],
            dns_name="ingress.example",
            tier="floating-ip",
        )
    )
    yield db
    db.close()


def add_vip(store, vip_id, priority, health):
    store.add_vip(
        Vip(
            id=vip_id,
            group_id="g1",
            address="203.0.113.10",
            kind="floating",
            priority=priority,
            health=health,
        )
    )


def test_select_highest_priority_up(store) -> None:
    add_vip(store, "v1", 10, "up")
    add_vip(store, "v2", 100, "up")
    selected = GroupSelector(store).select("g1")
    assert selected.id == "v2"


def test_select_skips_down(store) -> None:
    add_vip(store, "v1", 10, "up")
    add_vip(store, "v2", 100, "down")
    assert GroupSelector(store).select("g1").id == "v1"


def test_select_none_and_allow_unknown(store) -> None:
    add_vip(store, "v1", 10, "down")
    add_vip(store, "v2", 100, "unknown")
    assert GroupSelector(store).select("g1") is None
    assert GroupSelector(store).select("g1", allow_unknown=True).id == "v2"


def test_mark_changes_selection(store) -> None:
    add_vip(store, "v1", 10, "up")
    add_vip(store, "v2", 100, "up")
    selector = GroupSelector(store)
    assert selector.select("g1").id == "v2"
    selector.mark("v2", "down")
    assert selector.select("g1").id == "v1"


def test_missing_group(store) -> None:
    with pytest.raises(NotFound):
        GroupSelector(store).select("missing")


def test_settlement_split_by_serving_provider(store) -> None:
    receipts = [
        Receipt(
            id="r1",
            commit_id="c1",
            lease_id="l1",
            provider_id="p1",
            bytes_in=0,
            bytes_out=1,
            msat=100,
        ),
        Receipt(
            id="r2",
            commit_id="c2",
            lease_id="l2",
            provider_id="p2",
            bytes_in=0,
            bytes_out=1,
            msat=200,
        ),
        Receipt(
            id="r3",
            commit_id="c3",
            lease_id="l3",
            provider_id="p1",
            bytes_in=0,
            bytes_out=1,
            msat=300,
        ),
    ]
    assert settlement_split(receipts) == {"p1": 400, "p2": 200}
    assert GroupSelector(store).settlement("g1", receipts) == {
        "p1": 400,
        "p2": 200,
    }


def test_group_settlement_filters_other_providers(store) -> None:
    receipts = [
        Receipt(
            id="r1",
            commit_id="c1",
            lease_id="l1",
            provider_id="p1",
            bytes_in=0,
            bytes_out=1,
            msat=100,
        ),
        Receipt(
            id="r2",
            commit_id="c2",
            lease_id="l2",
            provider_id="p9",
            bytes_in=0,
            bytes_out=1,
            msat=999,
        ),
    ]
    assert GroupSelector(store).settlement("g1", receipts) == {"p1": 100}
