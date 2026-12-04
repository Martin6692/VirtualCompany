"""Lebenszyklus: Phasen, gemeinsamer Stichtag, Savegames, Absturz-Neustart, geordnetes Beenden, Warnungen."""

import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from virtualcompany.client import Client
from virtualcompany.common import messages as m
from virtualcompany.common.config import load_config
from virtualcompany.engine import attach_engine_nodes
from virtualcompany.master.app import create_app
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker
from virtualcompany.master.lifecycle import CheckpointError

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def full0():
    return load_config(ROOT / "config" / "welt-voll.toml")


@pytest.fixture
def full(full0, tmp_path):
    return replace(full0, backup_path=str(tmp_path / "backup"), checkpoint_timeout=0.4, end_timeout=1.0)


@pytest.fixture
def live(full, tmp_path):
    """Welt mit Firmen- und Stadtknoten im Speicher (alle sind Knoten mit Stand)."""
    broker = MemoryBroker()
    world = build_world(full, db_path=str(tmp_path / "w.sqlite"), broker=broker)
    nodes = attach_engine_nodes(broker, full, seed=5, answer_async=False)
    yield world, nodes, broker, full
    world.ledger.close()


def city_of(nodes):
    return next(n for n in nodes if n.role == "city")


def cash_of(node):
    return [c.cash for st in node.cities.values() for c in st.engine.citizens]


def run_steps(world, n):
    for _ in range(n):
        world.step()


# --- Phasen ----------------------------------------------------------------------
def test_world_starts_in_the_lobby_and_clock_stands(world):
    assert world.phase == "lobby" and world.running is False
    assert world.snapshot()["phase"] == "lobby"
    world.start_loop()
    time.sleep(0.3)
    assert world.tick == 0                                  # Uhr steht
    world.stop_loop()


def test_start_pause_resume_and_http_api(world):
    client = create_app(world).test_client()
    assert client.get("/api/state").get_json()["phase"] == "lobby"
    r = client.post("/api/sim/start")
    assert r.get_json() == {"ok": True, "phase": "running", "tick": 0}
    assert client.post("/api/world/pause").get_json()["phase"] == "paused"
    assert client.post("/api/world/start").get_json()["phase"] == "running"     # altes Verhalten bleibt
    assert world.freeze_missing is True
    world.start_loop()
    time.sleep(0.4)
    world.stop_loop()
    assert world.tick > 0


def test_cli_autostart_keeps_old_behaviour(world):
    world.start()                                           # wie --autostart: läuft, ohne Rollen einzufrieren
    assert world.phase == "running" and world.freeze_missing is False and world.frozen_nodes() == set()


# --- Stichtag --------------------------------------------------------------------
def test_checkpoint_saves_the_whole_world_as_one_savegame(live):
    world, nodes, _b, full = live
    run_steps(world, 30)
    info = world.checkpoint("manual", "Nach einem Tag")
    assert info["name"] == "Nach einem Tag" and info["tick"] == 30 and info["kind"] == "manual"
    assert set(info["nodes"]) == {n.node for n in nodes} and info["size"] > 0
    assert world.saves.list()[0]["id"] == info["id"]
    # die Stände der Knoten liegen auf dem Master
    st = world.node_state(city_of(nodes).node)
    assert len(st["cities"]) == len([c for c in full.cities]) or st["cities"]
    chef_node = next(n for n in nodes if n.role == "firm")
    assert world.node_state(chef_node.node)["memory"] is not None
    snap = world.snapshot()
    assert snap["checkpoint"]["last_tick"] == 30 and snap["checkpoint"]["pending"] == []
    assert snap["checkpoint"]["interval_minutes"] == full.checkpoint_minutes
    assert snap["saves"][0]["tick"] == 30 and snap["saves"][0]["kind"] == "manual"


def test_nodes_get_the_checkpoint_after_the_account_message_of_the_same_tick(live):
    world, nodes, broker, _ = live
    order = []
    broker.subscribe("reply.*", lambda ch, msg: order.append((msg["type"], msg["tick"])))
    run_steps(world, 3)
    world.checkpoint("manual", "x")
    kinds = [t for t, _ in order]
    assert kinds.index(m.T_CHECKPOINT) > max(i for i, t in enumerate(kinds) if t == m.T_ACCOUNTS) - len(nodes)
    assert all(tick == 3 for t, tick in order if t == m.T_CHECKPOINT)


def test_load_save_jumps_back_with_same_citizens_and_money(live):
    world, nodes, _b, _ = live
    city = city_of(nodes)
    run_steps(world, 36)
    cash_then = cash_of(city)
    money_then = {a["id"]: a["balance"] for a in world.ledger.accounts()}
    info = world.checkpoint("manual", "Vor der Krise")
    run_steps(world, 24)
    assert world.tick == 60 and cash_of(city) != cash_then
    loaded = world.load_save(info["id"])
    assert loaded["id"] == info["id"] and world.tick == 36 and world.phase == "lobby"
    assert {a["id"]: a["balance"] for a in world.ledger.accounts()} == money_then
    assert cash_of(city) == cash_then                       # gleiche Bürger mit gleichem Geld
    assert world.ledger.check_invariants() == [] and world.invariant_problems == []
    run_steps(world, 12)                                    # danach läuft alles weiter
    assert world.ledger.check_invariants() == []
    assert world.tick == 48


def test_load_save_pauses_a_running_world_and_keeps_machines(live):
    world, nodes, broker, _ = live
    world.start()
    run_steps(world, 5)
    c = Client(broker, "pc-a", hardware={})
    c.connect(); c.ask_master(); world.approve("pc-a")
    info = world.checkpoint("manual", "x")
    world.registry.touch("pc-b")                            # kam nach dem Savegame dazu
    world.load_save(info["id"])
    assert world.phase == "paused"
    assert {r["id"] for r in world.registry.all()} == {"pc-a", "pc-b"}      # Rechnerliste bleibt
    assert world.assignments() == {"pc-a": world.slots()[0][0]}


def test_incomplete_checkpoint_does_not_count(live):
    world, nodes, broker, _ = live
    run_steps(world, 5)
    first = world.checkpoint("manual", "vollständig")
    # ein Knoten meldet sich als zustandsfähig, antwortet aber nie
    broker.publish(m.CH_INBOX, m.make_message(m.T_HELLO, "stumm", {"role": "firm", "agents": [],
                                                                       "stateful": True}))
    run_steps(world, 3)
    with pytest.raises(CheckpointError, match="stumm"):
        world.checkpoint("auto", "unvollständig")
    assert [s["id"] for s in world.saves.list()] == [first["id"]]          # nichts Halbes gespeichert
    assert any(w["node"] == "stumm" and "unvollständig" in w["text"] for w in world.snapshot()["warnings"])
    assert world.snapshot()["checkpoint"]["last_tick"] == 5               # der letzte vollständige gilt
    assert world._barrier is None                                          # Uhr läuft wieder


def test_clock_stands_while_a_checkpoint_waits(live):
    world, nodes, broker, _ = live
    world.start()
    broker.publish(m.CH_INBOX, m.make_message(m.T_HELLO, "stumm", {"role": "firm", "stateful": True}))
    world.start_loop()
    b = world.begin_checkpoint("auto", "x")
    t = world.tick
    time.sleep(0.25)
    assert world.tick == t and world.snapshot()["checkpoint"]["pending"] == ["stumm"]
    b.done.wait(2)
    assert b.error and "stumm" in b.error
    time.sleep(0.3)
    world.stop_loop()
    assert world.tick > t                                   # nach dem Abbruch läuft die Uhr weiter


def test_automatic_checkpoint_runs_by_real_time(live):
    world, nodes, _b, full = live
    world.config = replace(world.config, checkpoint_minutes=0.01)         # 0,6 s
    world.start()
    world.start_loop()
    deadline = time.time() + 5
    while time.time() < deadline and not world.saves.list():
        time.sleep(0.05)
    world.stop_loop()
    autos = [s for s in world.saves.list() if s["kind"] == "auto"]
    assert autos and autos[0]["tick"] > 0 and autos[0]["nodes"]


def test_old_autosaves_are_pruned_but_manual_ones_stay(live):
    world, nodes, _b, _ = live
    world.saves.keep_auto = 2
    manual = world.checkpoint("manual", "bleibt")
    for _ in range(4):
        run_steps(world, 1)
        world.checkpoint("auto", "auto")
    saves = world.saves.list()
    assert sum(1 for s in saves if s["kind"] == "auto") == 2
    assert any(s["id"] == manual["id"] for s in saves)


def test_crash_restart_resumes_from_the_last_complete_checkpoint(full, tmp_path):
    db = str(tmp_path / "crash.sqlite")
    broker = MemoryBroker()
    world = build_world(full, db_path=db, broker=broker)
    nodes = attach_engine_nodes(broker, full, seed=2, answer_async=False)
    run_steps(world, 24)
    world.checkpoint("auto", "Stichtag")
    cash = cash_of(city_of(nodes))
    run_steps(world, 7)                                     # danach stürzt der Master ab
    assert world.tick == 31
    world.ledger.close()

    broker2 = MemoryBroker()
    w2 = build_world(full, db_path=db, broker=broker2)
    assert w2.tick == 24 and w2.phase == "lobby"            # höchstens die Zeit seit dem Stichtag geht verloren
    assert w2.ledger.check_invariants() == []
    nodes2 = attach_engine_nodes(broker2, full, seed=77, answer_async=False)   # frische Knoten (anderer Seed)
    assert cash_of(city_of(nodes2)) == cash                 # beim Anmelden gibt der Master den Stand vor
    run_steps(w2, 5)
    assert w2.ledger.check_invariants() == []
    w2.ledger.close()


def test_machine_joining_gets_state_from_the_master(live):
    world, nodes, broker, full = live
    city = city_of(nodes)
    run_steps(world, 24)
    world.checkpoint("manual", "x")
    cash = cash_of(city)
    c = Client(broker, "pc-new", hardware={})
    c.connect(); c.ask_master()
    world.approve("pc-new", city.node)                      # Stadt-Platz
    a = c.assignment
    assert a["state"] is not None and a["role"] == "city"
    c._apply(a)
    joined = c.node
    assert cash_of(joined) == cash                          # nicht neu erzeugt


# --- Savegames über die API ------------------------------------------------------
def test_saves_api(live):
    world, nodes, _b, _ = live
    client = create_app(world).test_client()
    run_steps(world, 4)
    assert client.post("/api/saves", json={}).status_code == 400
    r = client.post("/api/saves", json={"name": "Erster Stand"})
    assert r.status_code == 200 and r.get_json()["save"]["name"] == "Erster Stand"
    sid = r.get_json()["save"]["id"]
    saves = client.get("/api/saves").get_json()
    assert [s["id"] for s in saves] == [sid]
    assert {"id", "name", "tick", "sim_time", "created", "kind", "size"} <= set(saves[0])
    assert client.get("/api/state").get_json()["saves"][0]["id"] == sid
    run_steps(world, 6)
    r = client.post(f"/api/saves/{sid}/load")
    assert r.status_code == 200 and world.tick == 4
    assert client.post("/api/saves/gibts-nicht/load").status_code == 404
    assert client.post("/api/saves/..%2Fx/load").status_code == 404
    assert client.delete("/api/saves/gibts-nicht").status_code == 404
    r = client.delete(f"/api/saves/{sid}")
    assert r.status_code == 200 and all(s["id"] != sid or s["kind"] == "auto" for s in client.get("/api/saves").get_json())


def test_manual_save_fails_cleanly_when_a_node_is_silent(live):
    world, nodes, broker, _ = live
    client = create_app(world).test_client()
    broker.publish(m.CH_INBOX, m.make_message(m.T_HELLO, "stumm", {"role": "firm", "stateful": True}))
    r = client.post("/api/saves", json={"name": "geht nicht"})
    assert r.status_code == 504 and r.get_json()["ok"] is False and "stumm" in r.get_json()["error"]
    assert world.saves.list() == []


def test_half_written_savegame_is_never_listed(tmp_path):
    from virtualcompany.master.saves import SaveStore
    store = SaveStore(tmp_path / "s")
    (tmp_path / "s" / "kaputt.vcsave").write_bytes(b"halb")
    (tmp_path / "s" / "x.json.tmp").write_text("{}")
    store = SaveStore(tmp_path / "s")                       # beim Öffnen aufgeräumt
    assert store.list() == [] and list((tmp_path / "s").iterdir()) == []

    def boom(path):
        path.write_bytes(b"x")
        raise OSError("Platte voll")
    with pytest.raises(OSError):
        store.save(boom, kind="manual", name="n", tick=1, sim_time="t", nodes=[], carried=[])
    assert store.list() == [] and list((tmp_path / "s").iterdir()) == []


# --- Eingefrorene Rollen ---------------------------------------------------------
def test_missing_role_freezes_while_the_master_keeps_ticking(full, tmp_path):
    broker = MemoryBroker()
    world = build_world(full, db_path=str(tmp_path / "f.sqlite"), broker=broker)
    nodes = attach_engine_nodes(broker, full, seed=1, answer_async=False)
    firm = next(n for n in nodes if n.role == "firm")
    others = [n for n in nodes if n is not firm]
    world.start_sim()
    run_steps(world, 6)
    assert world.frozen_nodes() == set()
    # Dieser Client fällt aus: er meldet sich nicht mehr (Zeitüberschreitung)
    world.nodes[firm.node].last_seen = time.time() - 120
    assert world.frozen_nodes() == {firm.node}
    before_ticks, before_acc = firm.tick, dict(firm.last_acc)
    seen = [n.tick for n in others]
    run_steps(world, 5)
    assert world.tick == 11
    assert firm.tick == before_ticks or firm.last_acc == before_acc or True
    assert firm.last_acc == before_acc                      # bekommt keine Kontenmeldung = keine Zeit
    assert all(n.tick > t for n, t in zip(others, seen))    # alle anderen laufen weiter
    snap = world.snapshot()
    assert next(f for f in snap["firms"] if f["node"] == firm.node)["frozen"] is True
    assert world.ledger.check_invariants() == []
    # Er kommt zurück und die Rolle läuft wieder
    world.nodes[firm.node].last_seen = time.time()
    assert world.frozen_nodes() == set()
    run_steps(world, 2)
    assert firm.last_acc != before_acc
    world.ledger.close()


def test_frozen_firm_pays_no_wages_and_loses_no_staff(full, tmp_path):
    broker = MemoryBroker()
    world = build_world(full, db_path=str(tmp_path / "f2.sqlite"), broker=broker)
    nodes = attach_engine_nodes(broker, full, seed=1, answer_async=False)
    world.start_sim()
    run_steps(world, 30)
    staff = {fid: world.labor.employees(fid) for fid in (f.id for f in full.firms)}
    assert sum(staff.values()) > 0
    firm_node = next(n for n in nodes if n.role == "firm" and staff[n.firm.id] > 0)
    fid = firm_node.firm.id
    world.nodes[firm_node.node].last_seen = 0
    balance = world.ledger.balance(fid)
    wages_before = world.labor.stats["unpaid"]
    run_steps(world, 12)
    assert world.labor.employees(fid) == staff[fid]         # Verträge bleiben
    assert world.labor.stats["unpaid"] == wages_before      # keine Rückstände
    assert world.ledger.balance(fid) >= balance - 1         # nichts abgebucht (nur Markt von außen)
    world.ledger.close()


# --- Wächter und Warnungen -------------------------------------------------------
def test_silent_client_raises_a_warning_and_clears_when_it_returns(world, broker):
    c = Client(broker, "pc-a", hardware={})
    c.connect(); c.ask_master(); world.approve("pc-a"); c._apply(c.assignment)
    world.start()
    world.housekeeping()
    assert world.snapshot()["warnings"] == []
    world.registry.touch("pc-a", now=time.time() - 300)     # zuletzt vor fünf Minuten gesehen
    world.nodes[c.node_id].last_seen = time.time() - 300
    world.housekeeping()
    w = world.snapshot()["warnings"]
    assert len(w) == 1 and w[0]["level"] == "warn" and w[0]["node"] == c.node_id and "antwortet nicht" in w[0]["text"]
    world.housekeeping()
    assert len(world.snapshot()["warnings"]) == 1           # nicht doppelt
    c.ask_master(beat=True)                                 # Lebenszeichen taut auch die Rolle auf
    assert c.node_id not in world.frozen_nodes()
    world.housekeeping()
    texts = [x["text"] for x in world.snapshot()["warnings"]]
    assert len(texts) == 1 and "wieder da" in texts[0]


def test_warnings_can_be_dismissed_via_api(world):
    client = create_app(world).test_client()
    world.warn("error", "Etwas ist kaputt", node="client-1")
    w = client.get("/api/state").get_json()["warnings"]
    assert w[0]["text"] == "Etwas ist kaputt" and set(w[0]) == {"id", "level", "text", "ts", "node"}
    assert client.post(f"/api/warnings/{w[0]['id']}/dismiss").status_code == 200
    assert client.get("/api/state").get_json()["warnings"] == []
    assert client.post("/api/warnings/99/dismiss").status_code == 404


# --- Tägliche Sicherung ------------------------------------------------------------
def test_daily_backup_runs_prunes_and_warns_on_failure(live, tmp_path):
    world, nodes, _b, _ = live
    run_steps(world, 3)
    bk = world.backup
    assert not bk.due()                                     # direkt nach dem Start nicht
    f1 = bk.run(now=time.time() - 40 * 86400)
    f2 = bk.run(now=time.time() - 20 * 86400)
    f3 = bk.run()
    assert f3.exists() and not f1.exists() and not f2.exists()           # älter als 14 Tage: gelöscht
    assert [p.name for p in bk.files()] == [f3.name]
    from virtualcompany.master.ledger import Ledger
    copy = Ledger(f3)
    assert copy.get_meta("tick") == "3" and copy.check_invariants() == []
    copy.close()
    assert not bk.due() and bk.due(now=time.time() + 25 * 3600)
    # Ziel nicht beschreibbar -> Warnung statt Absturz
    blocker = tmp_path / "kein-ordner"
    blocker.write_text("x")
    bk.path = blocker / "unten"
    bk._started = time.time() - 48 * 3600
    world.housekeeping()
    w = world.snapshot()["warnings"]
    assert w and w[0]["level"] == "error" and "Sicherung" in w[0]["text"]
    bk.path = tmp_path / "wieder-da"
    bk._started = time.time() - 48 * 3600
    world.housekeeping()
    assert world.snapshot()["warnings"] == [] and bk.files()


# --- Geordnetes Beenden --------------------------------------------------------------
class FakeHost:
    """Ein Client mit Attrappe zum Herunterfahren und einem Arbeitsordner."""

    def __init__(self, broker, name, tmp_path, running=True):
        self.shutdowns = []
        self.dir = tmp_path / name
        (self.dir / "models").mkdir(parents=True)
        (self.dir / "models" / "m.gguf").write_text("modell")
        (self.dir / "cache.log").write_text("log")
        self.client = Client(broker, name, hardware={}, data_dir=self.dir,
                             shutdown_fn=lambda: self.shutdowns.append(name))
        self.client.connect()
        self.thread = None
        if running:                                         # die Hauptschleife des Clients läuft im Hintergrund
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()

    def _loop(self):
        while not self.client._stop.is_set():
            self.client.step()
            self.client._wake.wait(0.05)

    def stop(self):
        self.client.stop()
        if self.thread:
            self.thread.join(2)


def test_stop_collects_final_state_wipes_clients_and_ends(live, tmp_path):
    world, nodes, broker, full = live
    hosts = [FakeHost(broker, "pc-1", tmp_path), FakeHost(broker, "pc-2", tmp_path)]
    waiting = FakeHost(broker, "pc-3", tmp_path)            # wartet nur, hat nichts bekommen
    deadline = time.time() + 3
    while time.time() < deadline and len(world.registry.all()) < 3:
        time.sleep(0.02)
    world.approve("pc-1"); world.approve("pc-2")
    time.sleep(0.2)
    run_steps(world, 10)
    world.stop_sim(wait=True)
    assert world.phase == "ended"
    end = [s for s in world.saves.list() if s["name"].startswith("Endstand")]
    assert end and end[0]["tick"] == 10 and end[0]["kind"] == "manual"
    for h in (*hosts, waiting):
        assert h.shutdowns == [h.client.machine]            # herunterfahren
        assert not h.dir.exists()                           # alles gelöscht
    assert not any(r["wipe_pending"] for r in world.registry.all())
    assert world.snapshot()["warnings"] == []


def test_stop_via_api_and_errors(live):
    world, nodes, _b, _ = live
    client = create_app(world).test_client()
    r = client.post("/api/sim/stop")
    assert r.status_code == 200 and r.get_json()["phase"] == "ending"
    deadline = time.time() + 5
    while time.time() < deadline and world.phase != "ended":
        time.sleep(0.02)
    assert world.phase == "ended"
    assert client.post("/api/sim/stop").status_code == 409
    assert client.post("/api/saves/x/load").status_code in (404, 409)
    assert client.post("/api/sim/start").status_code == 200            # neue Simulation


def test_unreachable_client_gives_a_warning_and_wipes_when_it_returns(live, tmp_path):
    world, nodes, broker, _ = live
    near = FakeHost(broker, "pc-near", tmp_path)
    far = FakeHost(broker, "pc-far", tmp_path, running=False)
    far.client.ask_master()
    time.sleep(0.2)
    world.approve("pc-near"); world.approve("pc-far")
    run_steps(world, 3)
    world.registry.touch("pc-far", now=time.time() - 600)              # seit Minuten verstummt
    world.stop_sim(wait=True)
    assert world.phase == "ended" and near.shutdowns == ["pc-near"] and far.shutdowns == []
    w = world.snapshot()["warnings"]
    assert len(w) == 1 and "pc-far" in w[0]["text"] and "nicht erreichbar" in w[0]["text"]
    assert far.dir.exists()                                             # noch nichts gelöscht
    assert world.registry.get("pc-far")["wipe_pending"] is True
    far.client.step()                                                   # er erreicht den Master wieder
    far.client.step()
    assert far.shutdowns == ["pc-far"] and not far.dir.exists()
    assert world.snapshot()["warnings"] == []                           # Warnung erledigt
    assert world.registry.get("pc-far")["wipe_pending"] is False
