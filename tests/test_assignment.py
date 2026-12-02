"""Anmeldung und Zuteilung: Rechner melden sich beim Master, warten auf die Freigabe und bekommen dann
Firma oder Stadt-Platz."""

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


def test_new_machine_waits_and_gets_no_role_or_config(world, broker):
    a = new_client(broker, "pc-aabbccddeeff")
    a.ask_master()
    assert a.assignment["ok"] is False and a.assignment["waiting"] is True
    assert a.assignment["config"] == "" and a.assignment["state"] is None and a.assignment["node"] is None
    settle(a)
    assert a.node is None                                   # startet nichts
    m = world.machine_list(0)[0]
    assert m["status"] == "waiting" and m["node"] is None and m["mac"] == "aa:bb:cc:dd:ee:ff"


def test_machines_get_the_next_free_slot_in_order_after_approval(world, broker, config):
    slots = [n for n, _ in world.slots()]
    assert slots == [config.firms[0].node, config.cities[0].node]
    a, b = new_client(broker, "pc-a"), new_client(broker, "pc-b")
    a.ask_master(); b.ask_master()
    assert world.approve("pc-a") == slots[0]
    assert world.approve("pc-b") == slots[1]
    settle(a); settle(b)
    assert a.node_id == slots[0] and a.node.role == "firm"
    assert b.node_id == slots[1] and b.node.role == "city"
    assert world.nodes[slots[0]].role == "firm"            # der Master hat die Anmeldung gesehen
    assert {m["status"] for m in world.machine_list(0)} == {"online"}


def test_client_needs_no_local_config_the_master_sends_it(world, broker):
    a = new_client(broker, "pc-a")
    a.ask_master()
    world.approve("pc-a")
    assert "[[firm]]" in a.assignment["config"]
    settle(a)
    assert a.node.config.firms[0].id == world.config.firms[0].id


def test_assignment_is_sticky_and_survives_a_master_restart(world, broker, config, tmp_path):
    a = new_client(broker, "pc-a"); a.ask_master(); world.approve("pc-a"); settle(a)
    first = a.node_id
    world.ledger.close()
    w2 = build_world(config, db_path=str(tmp_path / "welt.sqlite"), broker=broker)
    a2 = new_client(broker, "pc-a"); a2.ask_master()
    assert a2.assignment["node"] == first                  # derselbe Rechner, dieselbe Rolle, ohne neue Freigabe
    other = new_client(broker, "pc-b"); other.ask_master()
    assert other.assignment["node"] is None                # ein neuer Rechner wartet wieder
    w2.approve("pc-b")
    assert other.assignment["node"] != first
    w2.ledger.close()


def test_no_free_slot_means_wait_and_approve_fails(world, broker):
    for n in ("pc-1", "pc-2"):
        c = new_client(broker, n); c.ask_master(); world.approve(n)
    late = new_client(broker, "pc-3"); late.ask_master()
    assert late.assignment["ok"] is False and "Freigabe" in late.assignment["error"]
    with pytest.raises(ValueError, match="vergeben"):
        world.approve("pc-3")
    settle(late)
    assert late.node is None                               # wartet, startet nichts
    assert [m["node"] for m in world.machine_list(0) if m["machine"] == "pc-3"] == [None]


def test_control_room_can_move_machines(world, broker):
    a, b = new_client(broker, "pc-a"), new_client(broker, "pc-b")
    a.ask_master(); b.ask_master(); world.approve("pc-a"); world.approve("pc-b"); settle(a); settle(b)
    na, nb = a.node_id, b.node_id
    world.assign("pc-a", nb)                              # tauscht: pc-b verliert seinen Platz
    settle(a); settle(b)
    assert a.node_id == nb and b.node is None
    assert {m["machine"]: m["status"] for m in world.machine_list(0)}["pc-b"] == "waiting"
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


def test_reject_removes_the_role_and_keeps_waiting(world, broker):
    a = new_client(broker, "pc-a"); a.ask_master(); world.approve("pc-a"); settle(a)
    assert a.node is not None
    world.reject("pc-a")
    assert a.assignment["ok"] is False and a.assignment["rejected"] is True
    settle(a)
    assert a.node is None
    m = world.machine_list(0)[0]
    assert m["status"] == "waiting" and m["rejected"] is True
    world.approve("pc-a")
    assert world.machine_list(0)[0]["rejected"] is False
    with pytest.raises(KeyError):
        world.reject("unbekannt")


def test_hardware_is_recorded_and_http_api_works(world, broker):
    a = new_client(broker, "pc-a", {"cpu": "Ryzen", "cores": 8, "ram_gb": 16.0, "gpu": "Radeon"})
    a.ask_master()
    client = create_app(world).test_client()
    snap = client.get("/api/state").get_json()
    m = next(x for x in snap["machines"] if x["machine"] == "pc-a")
    assert m["hardware"]["ram_gb"] == 16.0 and m["hardware"]["gpu"] == "Radeon"
    assert m["node"] is None and m["status"] == "waiting" and snap["free_slots"] == [n for n, _ in world.slots()]
    assert {"mac", "hostname", "role", "online", "seen", "checkpoint_tick", "checkpoint_age"} <= set(m)
    r = client.post("/api/machines/pc-a/approve", json={})
    assert r.status_code == 200 and r.get_json()["node"] == world.slots()[0][0]
    r = client.post("/api/machines/pc-a/approve", json={"node": world.slots()[1][0]})
    assert r.get_json()["node"] == world.slots()[1][0]
    assert client.post("/api/machines/pc-a/approve", json={"node": "nix"}).status_code == 404
    assert client.post("/api/machines/nix/approve").status_code == 404
    assert client.post("/api/machines/pc-a/assign", json={"node": None}).status_code == 200
    assert client.post("/api/machines/pc-a/assign", json={"node": "nix"}).status_code == 404
    assert client.post("/api/machines/nix/assign", json={"node": None}).status_code == 404
    assert client.post("/api/machines/pc-a/reject").status_code == 200
    assert client.post("/api/machines/nix/reject").status_code == 404
    assert client.post("/api/machines/pc-a/approve").get_json()["ok"] is True
    b = new_client(broker, "pc-b"); b.ask_master()
    client.post("/api/machines/pc-b/approve")
    c = new_client(broker, "pc-c"); c.ask_master()
    r = client.post("/api/machines/pc-c/approve")
    assert r.status_code == 409 and r.get_json()["ok"] is False


def test_machine_id_is_the_mac_not_the_machine_id():
    assert machine_id("AA:BB:CC:DD:EE:FF") == "pc-aabbccddeeff"
    assert machine_id() == machine_id() and machine_id().startswith("pc-") and len(machine_id()) == 15
    hw = hardware_info()
    assert hw["cores"] >= 1


def test_load_config_text_roundtrip(config):
    again = load_config_text(config.raw_text)
    assert [f.id for f in again.firms] == [f.id for f in config.firms] and again.raw_text == config.raw_text
    with pytest.raises(ConfigError):
        load_config_text("das ist [ kein toml")
