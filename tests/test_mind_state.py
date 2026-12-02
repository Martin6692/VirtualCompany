"""Bürger-Geist und Gespräche sind Teil des Stichtag-Speicherstands: Savegame laden -> gleiche Erinnerungen,
Beziehungen, Gerüchte und Gesprächsstand. Dazu: Anzahl der gemeldeten Personen ist konfigurierbar."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from virtualcompany.city.node import CityNode
from virtualcompany.common.config import ConfigError, load_config, load_config_text
from virtualcompany.engine import attach_engine_nodes
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def full0():
    return load_config(ROOT / "config" / "welt-voll.toml")


def _snapshot(node):
    out = {}
    for cid, st in node.cities.items():
        out[cid] = {"minds": json.loads(json.dumps(st.engine.minds.to_state())),
                    "social": json.loads(json.dumps(st.social.to_state()))}
    return out


def test_savegame_restores_minds_relations_memories_and_conversations(full0, tmp_path):
    cfg = replace(full0, backup_path=str(tmp_path / "backup"), checkpoint_timeout=2.0)
    broker = MemoryBroker()
    world = build_world(cfg, db_path=str(tmp_path / "w.sqlite"), broker=broker)
    nodes = attach_engine_nodes(broker, cfg, seed=5, answer_async=False)
    try:
        for _ in range(24 * 6):
            world.step()
        city = next(n for n in nodes if n.role == "city")
        before = _snapshot(city)
        st = next(iter(city.cities.values()))
        minds = before[st.city.id]["minds"]["minds"]
        # Der Test muss etwas Gehaltvolles vergleichen
        assert any(m["relations"] for m in minds.values()), "keine Beziehungen entstanden"
        assert any(m["memory"] for m in minds.values()), "keine Erinnerungen entstanden"
        assert before[st.city.id]["social"]["stats"].get("talks", 0) > 0, "keine Gespräche"
        info = world.checkpoint("manual", "Mit Geist")
        for _ in range(24 * 2):
            world.step()
        assert _snapshot(city) != before                    # inzwischen hat sich etwas verändert
        world.load_save(info["id"])
        assert _snapshot(city) == before                    # Savegame geladen: gleicher Geist, gleiche Gespräche
    finally:
        world.ledger.close()


def test_client_state_path_restores_minds(full0):
    """Der Weg Neustart/Client: to_state -> JSON (Master-Datenbank) -> neuer Knoten mit state=."""
    broker = MemoryBroker()
    world = build_world(full0, db_path=":memory:", broker=broker)
    nodes = attach_engine_nodes(broker, full0, seed=5, answer_async=False)
    world.start()
    for _ in range(24 * 4):
        world.step()
    city = next(n for n in nodes if n.role == "city")
    state = json.loads(json.dumps(city.to_state()))
    again = CityNode(MemoryBroker(), city.node, full0, seed=99, state=state)
    assert _snapshot(again) == _snapshot(city)
    world.ledger.close()


def test_status_people_is_configurable(full0):
    cfg = replace(full0, status_people=25)
    node = CityNode(MemoryBroker(), cfg.cities[0].node, cfg, seed=1)
    st = next(iter(node.cities.values()))
    assert len(st.engine.cast(node.sim_time, st.city.name, cfg.status_people)) == 25
    assert full0.status_people == 10                       # Vorgabe


def test_status_people_config_key_and_limits():
    text = (ROOT / "config" / "welt-voll.toml").read_text()
    assert load_config_text(text + "\n[ui]\nstatus_people = 40\n").status_people == 40
    for bad in ("0", "1000"):
        with pytest.raises(ConfigError):
            load_config_text(text + f"\n[ui]\nstatus_people = {bad}\n")
