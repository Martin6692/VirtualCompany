"""Zustand von Stadt, Chef-Gedächtnis und Firma: to_state()/from_state() über JSON, ohne Verlust."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from virtualcompany.city.engine import CityEngine
from virtualcompany.city.node import CityNode
from virtualcompany.common.config import load_config
from virtualcompany.firm.memory import FirmMemory
from virtualcompany.firm.node import FirmNode
from virtualcompany.master.broker import MemoryBroker

ROOT = Path(__file__).resolve().parents[1]
NOON = datetime(2027, 1, 1, 12)
PRICES = {"brot": 250, "strom": 30, "kleidung": 2500, "kinokarte": 900}


@pytest.fixture(scope="module")
def full():
    return load_config(ROOT / "config" / "welt-voll.toml")


def roundtrip(state):
    return json.loads(json.dumps(state))


def lived_in_engine(config):
    e = CityEngine(config.cities[0], config, seed=11)
    e.init_wealth(config.cities[0].households_capital)
    for _ in range(30):
        e.tick_needs(NOON)
    batches = e.plan(PRICES, {}, NOON, 10**9)
    for b in batches[:3]:
        e.apply_fill(b, b.qty, b.limit)
    e.consume()
    e.set_employment({1: "firma-1", 2: "firma-2"}, {1: 300, 2: 280})
    return e


def test_city_state_is_json_and_restores_every_citizen(config):
    e = lived_in_engine(config)
    state = roundtrip(e.to_state())
    again = CityEngine.from_state(config.cities[0], config, state)
    assert len(again.citizens) == len(e.citizens)
    for a, b in zip(e.citizens, again.citizens):
        assert a == b                                   # Geld, Vorrat, Bedürfnisse, Arbeitgeber, Eigenschaften
    assert again.wallet_sum() == e.wallet_sum()
    assert again.initialized and again.clock == e.clock and again.income_ema == e.income_ema
    assert again.citizens[0].employer == "firma-1" and again.citizens[1].wage == 280
    assert again.to_state() == e.to_state()


def test_restored_city_continues_exactly_like_the_original(config):
    """Auch der Zufallszustand ist gesichert: beide Städte entwickeln sich danach gleich."""
    e = lived_in_engine(config)
    again = CityEngine.from_state(config.cities[0], config, roundtrip(e.to_state()))
    for eng in (e, again):
        for _ in range(10):
            eng.tick_needs(NOON)
        eng.quit_some(0.2)
    assert again.to_state() == e.to_state()


def test_city_state_refuses_unknown_version(config):
    e = lived_in_engine(config)
    state = e.to_state()
    state["version"] = 99
    with pytest.raises(ValueError):
        CityEngine.from_state(config.cities[0], config, state)


def test_city_node_state_keeps_citizens_instead_of_creating_new_ones(config):
    node = CityNode(MemoryBroker(), config.cities[0].node, config, seed=3)
    st = next(iter(node.cities.values()))
    st.engine.init_wealth(10_000_000)
    st.engine.citizens[0].cash += 123
    st.labor_active = True
    state = roundtrip(node.to_state())
    other = CityNode(MemoryBroker(), config.cities[0].node, config, seed=99, state=state)   # anderer Seed
    mine = next(iter(other.cities.values()))
    assert [c.cash for c in mine.engine.citizens] == [c.cash for c in st.engine.citizens]
    assert [c.name for c in mine.engine.citizens] == [c.name for c in st.engine.citizens]
    assert mine.labor_active is True and mine.engine.initialized


def test_firm_memory_state(tmp_path):
    mem = FirmMemory(None)
    mem.note("Brot läuft gut", 5)
    mem.lesson("Idee abgelehnt", 6)
    mem.set_goals(["Gewinn steigern"])
    mem.set_price_bias({"brot": 1.1})
    state = roundtrip(mem.to_state())
    again = FirmMemory.from_state(state)
    assert again.goals == ["Gewinn steigern"] and again.price_bias == {"brot": 1.1}
    assert again.recent("notes") == ["Brot läuft gut"] and again.recent("lessons") == ["Idee abgelehnt"]
    assert again.path is None and again.to_state() == mem.to_state()
    # ohne lokale Datei: nichts wird geschrieben
    again.note("neu", 7)
    again.save()
    assert list(tmp_path.iterdir()) == []


def test_firm_node_state_roundtrip(full):
    firm = full.firms[0]
    node = FirmNode(MemoryBroker(), firm, full, memory=FirmMemory(None))
    node.tick = 50
    node.memory.set_goals(["Mehr Brot"])
    node.prices_ask = {"brot": 333}
    node.sales.record("brot", 7, 49)
    node.wage_worker = 111
    node.target_units = 2
    node.idea_spend = 5000
    node.workers[0].done, node.workers[0].paused = 9, True
    node.history.append((49, 100, 0))
    state = roundtrip(node.to_state())
    again = FirmNode(MemoryBroker(), firm, full, memory=FirmMemory(None), state=state)
    assert again.memory.goals == ["Mehr Brot"] and again.prices_ask == {"brot": 333}
    assert again.sales.rate("brot", 50) == node.sales.rate("brot", 50) > 0
    assert again.wage_worker == 111 and again.target_units == 2 and again.idea_spend == 5000
    assert again.workers[0].done == 9 and again.workers[0].paused
    assert list(again.history) == [(49, 100, 0)]
    assert again.to_state() == node.to_state()
