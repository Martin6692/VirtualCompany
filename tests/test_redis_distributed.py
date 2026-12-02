"""Verteilter Betrieb über ein echtes Redis (wird übersprungen, wenn kein redis-server installiert ist)."""

import shutil
import socket
import subprocess
import time

import pytest

from virtualcompany.city.node import CityNode
from virtualcompany.common.config import load_config
from virtualcompany.firm.node import FirmNode
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import RedisBroker

from pathlib import Path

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


def test_nodes_with_own_connections_run_the_world(redis_url, tmp_path):
    cfg = load_config(ROOT / "config" / "welt-voll.toml")
    master_bus = RedisBroker(redis_url)
    world = build_world(cfg, db_path=str(tmp_path / "w.sqlite"), broker=master_bus)
    buses = [master_bus]
    nodes = []
    for f in cfg.firms:                            # jeder Knoten hat eine eigene Verbindung wie ein eigener Rechner
        bus = RedisBroker(redis_url)
        buses.append(bus)
        nodes.append(FirmNode(bus, f, cfg))
    bus = RedisBroker(redis_url)
    buses.append(bus)
    nodes.append(CityNode(bus, "stadt-pc", cfg, seed=1))
    for n in nodes:
        n.start()
    time.sleep(0.3)
    try:
        for _ in range(60):
            world.step()
            time.sleep(0.02)
        time.sleep(0.5)
        snap = world.snapshot()
        assert snap["tick"] == 60
        assert snap["money"]["total"] == 0 and world.ledger.check_invariants() == []
        assert all(n["online"] for n in snap["nodes"]), snap["nodes"]
        assert {t.good for t in world.market.recent_trades} >= {"brot", "strom"}
        assert world.logs.since(0, limit=500)
    finally:
        for b in buses:
            b.close()
        world.ledger.close()
