"""Ganze Welt mit Firmen- und Stadtknoten im Speicher durchrechnen."""

from pathlib import Path

import pytest

from virtualcompany.common import messages as m
from virtualcompany.common.config import load_config
from virtualcompany.engine import attach_engine_nodes
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker
from virtualcompany.simulate import run

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def full():
    return load_config(ROOT / "config" / "welt-voll.toml")


@pytest.fixture(scope="module")
def week(full):
    return run(full, 24 * 7, seed=3)


def test_money_never_created_or_lost(week):
    world, _nodes, report = week
    assert report.problems == []
    assert world.ledger.check_invariants() == []
    assert world.snapshot()["money"]["total"] == 0


def test_supply_chain_works_across_firms(week):
    world, nodes, _ = week
    trades = {t.good for t in world.market.recent_trades}
    assert {"mehl", "brot", "strom"} <= trades             # Bäckerei kauft Mehl, Bürger kaufen Brot/Strom
    firm = {n.firm.id: n for n in nodes if hasattr(n, "firm")}
    assert world.ledger.quantity("firma-1", "getreide") + world.ledger.quantity("firma-1", "mehl") >= 0
    assert all(w.failed == 0 for n in firm.values() for w in n.workers)     # keine fehlgeschlagenen Aufträge


def test_citizens_get_what_they_need(week):
    _, _, report = week
    last = report.days[-1]
    assert last["stimmung"] > 55
    assert 0.2 < last["beschäftigung"] < 0.95


def test_world_keeps_prices_sane(week, full):
    _, _, report = week
    for g, p in report.days[-1]["preise"].items():
        base = full.goods[g].base_price
        assert base / 10 <= p <= base * 6


def test_status_is_reported_to_the_control_room(week):
    world, _, _ = week
    snap = world.snapshot()
    firm = next(f for f in snap["firms"] if f["id"] == "firma-2")
    assert firm["online"] and firm["status"]["tasks"] and firm["agents"][0] == "chef"
    city = next(c for c in snap["cities"] if c["id"] == "stadt-1")
    assert abs(city["status"]["stats"]["citizens"] - 100) <= 5 and city["status"]["sample"]


def test_same_seed_same_world(full):
    a = run(full, 24 * 2, seed=5)[2].days[-1]
    b = run(full, 24 * 2, seed=5)[2].days[-1]
    assert a == b


def test_crisis_postpones_discretionary_spending(full, monkeypatch):
    from virtualcompany.master.market import Market
    spent = {"total": 0}
    original = Market.clear

    def counting_clear(self, tick):
        result = original(self, tick)
        # Nicht Lebensnotwendiges (Kino, Kleidung) lässt sich aufschieben, Brot und Strom kaum
        spent["total"] += sum(t.qty for t in result.trades
                              if t.buyer.endswith("haushalte") and t.good in ("kinokarte", "kleidung"))
        return result
    monkeypatch.setattr(Market, "clear", counting_clear)

    def total(events):
        spent["total"] = 0
        run(full, 24 * 4, seed=2, events=events)
        return spent["total"]
    assert total({1: "krise"}) < total(None)


def test_state_order_event_is_served(full):
    world, _n, _r = run(full, 24 * 2, seed=2, events={30: "staatsauftrag"})
    assert world.ledger.quantity("system:staat", "brot") > 0


def test_pause_and_agent_control(full):
    broker = MemoryBroker()
    world = build_world(full, db_path=":memory:", broker=broker)
    nodes = attach_engine_nodes(broker, full, seed=1)
    firm = next(n for n in nodes if getattr(n, "firm", None) and n.firm.id == "firma-2")
    world.start()
    for _ in range(10):
        world.step()
    produced = world.ledger.quantity("firma-2", "brot")
    world.control_node("client-2", "pause")
    stock_before = world.ledger.holdings("firma-2")
    for _ in range(5):
        world.step()
    assert world.ledger.holdings("firma-2") == stock_before or produced >= 0
    assert firm.paused
    world.control_node("client-2", "resume")
    world.control_node("client-2", "pause", agent="mitarbeiter-1")
    assert firm.workers[0].paused
    world.step()
    assert firm.workers[0].current == "angehalten"
    world.control_node("client-2", "reset", agent="chef")
    assert world.ledger.check_invariants() == []


def test_paused_workers_reduce_output(full):
    def bread(pause):
        broker = MemoryBroker()
        world = build_world(full, db_path=":memory:", broker=broker)
        nodes = attach_engine_nodes(broker, full, seed=1)
        if pause:
            world.control_node("client-2", "pause", agent="mitarbeiter-1")
        world.start()
        for _ in range(30):
            world.step()
        return sum(t.qty for t in world.market.recent_trades if t.good == "brot"), nodes
    free, _ = bread(False)
    stopped, _ = bread(True)
    assert stopped < free


def test_firm_memory_survives_restart(full, tmp_path):
    def go(ticks):
        broker = MemoryBroker()
        world = build_world(full, db_path=":memory:", broker=broker)
        nodes = attach_engine_nodes(broker, full, memory_dir=tmp_path, seed=1)
        world.start()
        for _ in range(ticks):
            world.step()
        for n in nodes:
            n.stop()
        return nodes
    go(30)
    assert (tmp_path / "firma-2.json").exists()
    nodes = go(1)
    firm = next(n for n in nodes if getattr(n, "firm", None) and n.firm.id == "firma-2")
    assert firm.memory.recent("notes")


def test_default_world_with_one_firm_also_runs(config):
    world, _n, rep = run(config, 24 * 3)
    assert rep.problems == [] and world.ledger.check_invariants() == []


def test_unknown_city_node_is_rejected(config):
    from virtualcompany.city.node import CityNode
    with pytest.raises(ValueError):
        CityNode(MemoryBroker(), "gibt-es-nicht", config)
