"""Lebenszyklus verteilt über ein echtes Redis: Anmeldung, Freigabe, Stichtag, Wiederkehr eines Clients mit
seinem Stand vom Master, geordnetes Beenden (wird übersprungen, wenn kein redis-server installiert ist)."""

import shutil
import socket
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from virtualcompany.client import Client
from virtualcompany.common.config import load_config
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import RedisBroker

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("redis-server") is None, reason="redis-server nicht installiert")


@pytest.fixture
def redis_url(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(["redis-server", "--port", str(port), "--save", "", "--appendonly", "no",
                             "--dir", str(tmp_path)], stdout=subprocess.DEVNULL)
    url = f"redis://127.0.0.1:{port}/0"
    for _ in range(50):
        try:
            RedisBroker(url).close()
            break
        except Exception:
            time.sleep(0.1)
    yield url
    proc.terminate()
    proc.wait(timeout=5)


def wait_for(cond, seconds=10.0, what="Bedingung"):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError(f"Zeitüberschreitung: {what}")


class Host:
    """Ein Client-Rechner mit eigener Redis-Verbindung und Attrappe zum Herunterfahren."""

    def __init__(self, redis_url, name, tmp_path):
        self.bus = RedisBroker(redis_url)
        self.dir = tmp_path / name
        (self.dir / "models").mkdir(parents=True, exist_ok=True)
        (self.dir / "models" / "m.gguf").write_text("x")
        self.shutdowns = []
        self.client = Client(self.bus, name, hardware={"cpu": "T", "cores": 2, "ram_gb": 8.0}, data_dir=self.dir,
                             shutdown_fn=lambda: self.shutdowns.append(name))
        self.thread = threading.Thread(target=self.client.run, daemon=True)
        self.thread.start()

    def kill(self):
        """Absturz: der Client verschwindet ohne zu löschen."""
        self.client.stop()
        self.thread.join(5)
        self.bus.close()


def cash(node):
    return [c.cash for st in node.cities.values() for c in st.engine.citizens]


def test_full_lifecycle_over_redis(redis_url, tmp_path):
    cfg = replace(load_config(ROOT / "config" / "welt.toml"), checkpoint_timeout=10.0, end_timeout=10.0,
                  backup_path=str(tmp_path / "bk"), ticks_per_second=20.0)
    master_bus = RedisBroker(redis_url)
    world = build_world(cfg, db_path=str(tmp_path / "w.sqlite"), broker=master_bus)
    hosts = []
    try:
        hosts = [Host(redis_url, "pc-aabbccdd0001", tmp_path), Host(redis_url, "pc-aabbccdd0002", tmp_path)]
        wait_for(lambda: len(world.registry.all()) == 2, what="beide Rechner melden sich")
        # In der Lobby: wartend, ohne Rolle und ohne Konfiguration
        assert all(m["status"] == "waiting" and m["node"] is None for m in world.machine_list(time.time()))
        assert all(h.client.node is None for h in hosts)
        time.sleep(0.3)
        assert world.tick == 0 and world.phase == "lobby"

        world.approve("pc-aabbccdd0001")                                # Firma
        world.approve("pc-aabbccdd0002")                                # Stadt
        wait_for(lambda: all(h.client.node is not None for h in hosts), what="Rollen übernommen")
        wait_for(lambda: all(n.online(time.time()) for n in world.nodes.values() if n.stateful),
                 what="Knoten online")

        world.start_loop()
        world.start_sim()
        wait_for(lambda: world.tick >= 30, what="30 Ticks")
        info = world.checkpoint("manual", "Stichtag im Test")
        assert set(info["nodes"]) == {"client-1", "stadt-pc"}
        world.pause()
        snap = world.snapshot()
        assert snap["phase"] == "paused" and snap["checkpoint"]["last_tick"] == info["tick"]
        assert {m["status"] for m in snap["machines"]} == {"online"}
        assert all(m["checkpoint_tick"] == info["tick"] for m in snap["machines"])

        # Der Stadt-Client stürzt ab; ein neuer mit derselben MAC übernimmt Rolle UND Bürger vom Master
        city_host = hosts[1]
        saved_cash = cash(city_host.client.node)
        city_host.kill()
        again = Host(redis_url, "pc-aabbccdd0002", tmp_path)
        hosts.append(again)
        wait_for(lambda: again.client.node is not None, what="neuer Client übernimmt die Rolle")
        assert cash(again.client.node) == saved_cash                  # gleiche Bürger mit gleichem Geld
        assert world.ledger.check_invariants() == []

        # Zurückspringen: Savegame laden, die Knoten bekommen ihren Stand
        world.start()
        wait_for(lambda: world.tick >= info["tick"] + 10, what="weitere Ticks")
        world.load_save(info["id"])
        assert world.tick == info["tick"] and world.phase == "paused"
        wait_for(lambda: cash(again.client.node) == saved_cash, what="Stand der Stadt zurückgesetzt")

        # Geordnetes Beenden
        world.stop_sim(wait=True)
        assert world.phase == "ended"
        wait_for(lambda: all(h.shutdowns or h is city_host for h in hosts), what="Clients fahren herunter")
        for h in (hosts[0], again):
            assert h.shutdowns == [h.client.machine] and not h.dir.exists()
        assert any(s["name"].startswith("Endstand") for s in world.saves.list())
        assert world.snapshot()["warnings"] == []
    finally:
        world.stop_loop()
        for h in hosts:
            h.client.stop()
            h.bus.close()
        master_bus.close()
        world.ledger.close()
