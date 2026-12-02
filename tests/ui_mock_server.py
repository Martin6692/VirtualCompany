"""Beispielwelt zum Ansehen und Testen der Oberflächen (nicht Teil der ausgelieferten Software).

Früher eine Attrappe; inzwischen läuft hier der ECHTE Master (create_app, World, Engine-Knoten im Prozess).
``seed_demo`` ergänzt nur Beispieldaten, die sonst echte Clients und die Zeit liefern würden:
angemeldete Rechner (samt Hardware-Messwerten), Warnungen, Spielstände, ein Patent, ein Insolvenzverfahren.
Alle Routen sind die des echten Masters (Parameter und Antworten identisch).

    PYTHONPATH=. python tests/ui_mock_server.py --port 8097 [--phase lobby|running] [--ticks 40]
"""

from __future__ import annotations

import argparse
import tempfile
import time
from pathlib import Path

from virtualcompany.common.config import load_config
from virtualcompany.master.app import create_app
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import make_broker

ROOT = Path(__file__).resolve().parents[1]

HARDWARE = [
    ("pc-lager-01", {"cpu": "Intel Core i5-4570", "cores": 4, "ram_gb": 16, "ram_free_gb": 11.2, "gpu": "Intel HD 4600",
                     "tokens_per_s": 9.5, "bench_source": "gemessen"}, "client-1", 2),
    ("pc-lager-02", {"cpu": "Intel Core i5-4570", "cores": 4, "ram_gb": 16, "ram_free_gb": 12.0, "gpu": "Intel HD 4600",
                     "tokens_per_s": 8.8, "bench_source": "gemessen"}, "client-2", 1),
    ("pc-lager-03", {"cpu": "AMD A8-6600K", "cores": 4, "ram_gb": 8, "ram_free_gb": 3.1, "gpu": "",
                     "tokens_per_s": 3.2, "bench_source": "geschätzt"}, "client-3", 340),
    ("pc-neu-04", {"cpu": "Intel Core i3-4130", "cores": 2, "ram_gb": 16, "ram_free_gb": 13.5, "gpu": "GTX 750",
                   "tokens_per_s": 6.1, "bench_source": "gemessen"}, None, 5),
    ("", {"cpu": "Intel Core i7-3770", "cores": 8, "ram_gb": 16, "ram_free_gb": 14.0, "gpu": "",
          "tokens_per_s": 12.4, "bench_source": "geschätzt"}, None, 41),
]


def seed_demo(world, phase: str = "running", ticks: int = 0) -> None:
    """Beispielrechner, Warnungen, Spielstände, Patent und Insolvenzfall in die echte Welt eintragen."""
    now = time.time()
    for i, (host, hw, node, seen) in enumerate(HARDWARE, start=1):
        mac = f"aa:bb:cc:00:00:{i:02x}"
        mid = f"pc-{mac.replace(':', '')}"
        world.registry.touch(mid, hostname=host, hardware=hw, mac=mac, now=now - seen)
        if node:
            world.registry.approve(mid, node)
    for _ in range(ticks):
        world.step()
    world.warn("warn", "Client client-3 antwortet nicht mehr (seit 5 Minuten). Seine Rolle pausiert.", "client-3", key="demo-1")
    world.warn("info", "Neuer Rechner pc-neu-04 wartet auf Freigabe.", None, key="demo-2")
    if phase == "running" and world.patents is not None and world.config.firms:
        firm = world.config.firms[0]
        for g in list(world.config.goods):
            try:
                world.patents.file(firm.id, g, world.tick, license_fee=300)
                break
            except Exception:
                continue
    if phase == "running":
        try:
            world.checkpoint("manual", "Vor der Krise", timeout=10)
            world.checkpoint("auto", "auto 10:30", timeout=10)
        except Exception:
            pass
    if world.insolvency is not None and len(world.config.firms) > 1 and phase == "running":
        try:
            world.insolvency.open_case(world.config.firms[-1].id, "Beispielverfahren (Demo)", world.tick)
        except Exception:
            pass


def build_demo(phase: str = "running", ticks: int = 0, config_path: str | Path | None = None):
    """Baut Welt, Engine-Knoten und App. Gibt (app, world, broker) zurück; der Aufrufer startet die Schleife."""
    config = load_config(config_path or ROOT / "config" / "welt-voll.toml")
    tmp = Path(tempfile.mkdtemp(prefix="vc-ui-demo-"))
    broker = make_broker("memory", "")
    world = build_world(config, db_path=str(tmp / "welt.sqlite"), broker=broker)
    from virtualcompany.engine import attach_engine_nodes
    attach_engine_nodes(broker, config, memory_dir=str(tmp / "gedaechtnis"))
    world.start_loop()
    if phase == "running":
        world.start()
    seed_demo(world, phase, ticks)
    return create_app(world), world, broker


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8097)
    ap.add_argument("--phase", default="running", choices=["lobby", "running"])
    ap.add_argument("--ticks", type=int, default=0, help="so viele Ticks vorab rechnen (Verläufe füllen)")
    ap.add_argument("--config", default=str(ROOT / "config" / "welt-voll.toml"))
    args = ap.parse_args()
    app, world, broker = build_demo(args.phase, args.ticks, args.config)
    try:
        app.run(host="127.0.0.1", port=args.port, threaded=True)
    finally:
        world.stop_loop()
        broker.close()
        world.ledger.close()


if __name__ == "__main__":
    main()
