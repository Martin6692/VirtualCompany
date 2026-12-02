"""Zuteilung: Rechner melden sich beim Master und bekommen Firma oder Stadt-Platz."""

import pytest

from virtualcompany.client import Client, hardware_info, machine_id
from virtualcompany.common.config import ConfigError, load_config_text
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker
from virtualcompany.master.app import create_app


def new_client(broker, name, hw=None):
    c = Client(broker, name, hardware=hw if hw is not None else {"cpu": "Test-CPU", "cores": 4, "ram_gb": 8.0})
    c.connect()
    return c


def settle(client):
    """Die Rolle übernehmen, wie es die Hauptschleife tut."""
    a, client.assignment = client.assignment, None
    if a is not None:
        client._apply(a)


def test_machines_get_the_next_free_slot_in_order(world, broker, config):
    slots = [n for n, _ in world.slots()]
    assert slots == [config.firms[0].node, config.cities[0].node]
    a, b = new_client(broker, "pc-a"), new_client(broker, "pc-b")
    a.ask_master(); b.ask_master()
    settle(a); settle(b)
    assert a.node_id == slots[0] and a.node.role == "firm"
    assert b.node_id == slots[1] and b.node.role == "city"
    assert world.nodes[slots[0]].role == "firm"            # der Master hat die Anmeldung gesehen


def test_client_needs_no_local_config_the_master_sends_it(world, broker):
    a = new_client(broker, "pc-a")
    a.ask_master()
    assert "[[firm]]" in a.assignment["config"]
    settle(a)
    assert a.node.config.firms[0].id == world.config.firms[0].id


def test_assignment_is_sticky_and_survives_a_master_restart(world, broker, config, tmp_path):
    a = new_client(broker, "pc-a"); a.ask_master(); settle(a)
    first = a.node_id
    world.ledger.close()
    w2 = build_world(config, db_path=str(tmp_path / "welt.sqlite"), broker=broker)
    a2 = new_client(broker, "pc-a"); a2.ask_master()
    assert a2.assignment["node"] == first
    other = new_client(broker, "pc-b"); other.ask_master()
    assert other.assignment["node"] != first
    w2.ledger.close()


def test_no_free_slot_means_wait(world, broker):
    for n in ("pc-1", "pc-2"):
        c = new_client(broker, n); c.ask_master()
    late = new_client(broker, "pc-3"); late.ask_master()
    assert late.assignment["ok"] is False and "vergeben" in late.assignment["error"]
    settle(late)
    assert late.node is None                               # wartet, startet nichts
    assert [m["node"] for m in world.machine_list(0) if m["machine"] == "pc-3"] == [None]


def test_control_room_can_move_machines(world, broker):
    a, b = new_client(broker, "pc-a"), new_client(broker, "pc-b")
    a.ask_master(); b.ask_master(); settle(a); settle(b)
    na, nb = a.node_id, b.node_id
    world.assign("pc-a", nb)                              # tauscht: pc-b verliert seinen Platz
    settle(a); settle(b)
    assert a.node_id == nb and b.node is None
    world.assign("pc-b", na)
    settle(b)
    assert b.node_id == na
    world.assign("pc-a", None)
    settle(a)
    assert a.node is None
    with pytest.raises(KeyError):
        world.assign("pc-a", "gibt-es-nicht")
    with pytest.raises(KeyError):
        world.assign("unbekannt", na)


def test_hardware_is_recorded_and_http_api_works(world, broker):
    a = new_client(broker, "pc-a", {"cpu": "Ryzen", "cores": 8, "ram_gb": 16.0, "gpu": "Radeon"})
    a.ask_master()
    snap = world.snapshot()
    m = next(x for x in snap["machines"] if x["machine"] == "pc-a")
    assert m["hardware"]["ram_gb"] == 16.0 and m["node"] and snap["free_slots"] == [world.slots()[1][0]]
    client = create_app(world).test_client()
    assert client.post("/api/machines/pc-a/assign", json={"node": None}).status_code == 200
    assert client.post("/api/machines/pc-a/assign", json={"node": "nix"}).status_code == 404
    assert client.post("/api/machines/nix/assign", json={"node": None}).status_code == 404


def test_machine_id_and_hardware_info():
    assert machine_id() == machine_id() and machine_id().startswith("pc-")
    hw = hardware_info()
    assert hw["cores"] >= 1


def test_load_config_text_roundtrip(config):
    again = load_config_text(config.raw_text)
    assert [f.id for f in again.firms] == [f.id for f in config.firms] and again.raw_text == config.raw_text
    with pytest.raises(ConfigError):
        load_config_text("das ist [ kein toml")
