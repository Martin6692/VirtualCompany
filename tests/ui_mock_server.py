"""Attrappen-Master zum lokalen Ansehen der Oberflächen (nicht Teil der ausgelieferten Software).

Startet die echte Welt samt Engine und ergänzt /api/state um die Felder, die das Backend
(Anmeldung, Freigabe, Spielstände, Warnungen) erst noch liefert, samt der zugehörigen Aktionen:

    PYTHONPATH=. python tests/ui_mock_server.py --port 8097 [--phase lobby|running]

Ohne Backend-Arbeit zeigt die Leitstelle damit alle Reiter mit Beispieldaten.
"""

from __future__ import annotations

import argparse
import copy
import tempfile
import threading
import time
from pathlib import Path

from flask import jsonify, request

from virtualcompany.common.config import load_config
from virtualcompany.master.app import create_app
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import make_broker

ROOT = Path(__file__).resolve().parents[1]


def mock_extras(world, phase: str = "running"):
    """Erzeugt Flask-App und veränderlichen Attrappen-Zustand."""
    app = create_app(world)
    lock = threading.Lock()
    now = time.time()
    st = {
        "phase": phase,
        "machines": [
            {"machine": "aa:bb:cc:00:00:01", "mac": "aa:bb:cc:00:00:01", "hostname": "pc-lager-01", "node": "client-1", "status": "online",
             "hardware": {"cpu": "Intel Core i5-4570", "cores": 4, "ram_gb": 16, "gpu": "Intel HD 4600"}, "seen": 2, "checkpoint_tick": 480},
            {"machine": "aa:bb:cc:00:00:02", "mac": "aa:bb:cc:00:00:02", "hostname": "pc-lager-02", "node": "client-2", "status": "online",
             "hardware": {"cpu": "Intel Core i5-4570", "cores": 4, "ram_gb": 16, "gpu": "Intel HD 4600"}, "seen": 1, "checkpoint_tick": 480},
            {"machine": "aa:bb:cc:00:00:03", "mac": "aa:bb:cc:00:00:03", "hostname": "pc-lager-03", "node": "client-3", "status": "offline",
             "hardware": {"cpu": "AMD A8-6600K", "cores": 4, "ram_gb": 8, "gpu": ""}, "seen": 340, "checkpoint_tick": 456},
            {"machine": "aa:bb:cc:00:00:04", "mac": "aa:bb:cc:00:00:04", "hostname": "pc-neu-04", "node": None, "status": "waiting",
             "hardware": {"cpu": "Intel Core i3-4130", "cores": 2, "ram_gb": 16, "gpu": "GTX 750"}, "seen": 5},
            {"machine": "aa:bb:cc:00:00:05", "mac": "aa:bb:cc:00:00:05", "hostname": "", "node": None, "status": "waiting",
             "hardware": {"cpu": "Intel Core i7-3770", "cores": 8, "ram_gb": 16, "gpu": ""}, "seen": 41},
        ],
        "saves": [
            {"id": "s3", "name": "Vor der Krise", "tick": 400, "sim_time": "2027-01-01T08:00:00", "created": now - 7200, "kind": "manual", "size": 48213504},
            {"id": "s2", "name": "auto 10:40", "tick": 480, "sim_time": "2027-01-03T00:00:00", "created": now - 600, "kind": "auto", "size": 51200000},
            {"id": "s1", "name": "auto 10:30", "tick": 456, "sim_time": "2027-01-02T00:00:00", "created": now - 1200, "kind": "auto", "size": 50987776},
        ],
        "warnings": [
            {"id": "w1", "level": "warn", "text": "Client client-3 antwortet nicht mehr (seit 5 Minuten). Seine Rolle pausiert.", "ts": now - 300, "node": "client-3"},
            {"id": "w2", "level": "error", "text": "Sicherung Tick 480: client-3 hat seinen Stand nicht geschickt, letzter vollständiger Stichtag ist Tick 456.", "ts": now - 590, "node": "client-3"},
            {"id": "w3", "level": "info", "text": "Neuer Rechner pc-neu-04 wartet auf Freigabe.", "ts": now - 20, "node": None},
        ],
        "checkpoint": {"last_tick": 480, "last_time": now - 600, "interval_minutes": 10, "pending": False},
    }
    slots = [n.id for n in world.nodes.values()]

    def free_slots():
        used = {m["node"] for m in st["machines"] if m["node"]}
        return [s for s in slots if s not in used]

    def find(mid):
        return next((m for m in st["machines"] if m["machine"] == mid), None)

    def bad(msg, code=400):
        return jsonify({"ok": False, "error": msg}), code

    @app.after_request
    def inject(resp):
        if request.path == "/api/state" and resp.is_json and resp.status_code == 200:
            data = resp.get_json()
            with lock:
                ph = st["phase"]
                if ph in ("running", "paused"):
                    ph = "running" if data["running"] else "paused"
                data.update({"phase": ph, "machines": copy.deepcopy(st["machines"]), "saves": copy.deepcopy(st["saves"]),
                             "warnings": copy.deepcopy(st["warnings"]), "checkpoint": dict(st["checkpoint"]),
                             "free_slots": free_slots(), "minutes_per_tick": world.config.minutes_per_tick})
                for m in data["machines"]:
                    m["online"] = m["status"] == "online"
                    m["role"] = "Firma" if m["node"] else ""
            resp.set_data(app.json.dumps(data))
        return resp

    # Das echte Backend hat diese Routen inzwischen; die Attrappe ersetzt sie nur, wo sie noch fehlen.
    _real = {(r.rule, m) for r in app.url_map.iter_rules() for m in r.methods}

    def _mock(rule: str, method: str):
        def deco(fn):
            if (rule, method) in _real:
                for ep in [r.endpoint for r in app.url_map.iter_rules() if r.rule == rule and method in r.methods]:
                    app.view_functions[ep] = fn
                return fn
            return app.route(rule, methods=[method])(fn)
        return deco

    @_mock("/api/sim/start", "POST")
    def sim_start():
        with lock:
            st["phase"] = "running"
        world.start()
        return jsonify({"ok": True})

    @_mock("/api/sim/stop", "POST")
    def sim_stop():
        with lock:
            st["phase"] = "ending"
        world.pause()
        return jsonify({"ok": True})

    @_mock("/api/machines/<mid>/approve", "POST")
    def approve(mid):
        body = request.get_json(silent=True) or {}
        with lock:
            m = find(mid)
            if not m:
                return bad("unbekannter Rechner", 404)
            node = body.get("node") or (free_slots() or [None])[0]
            if not node:
                return bad("kein freier Platz")
            m.update(node=node, status="approved")
        return jsonify({"ok": True})

    @_mock("/api/machines/<mid>/reject", "POST")
    def reject(mid):
        with lock:
            m = find(mid)
            if not m:
                return bad("unbekannter Rechner", 404)
            st["machines"].remove(m)
        return jsonify({"ok": True})

    @_mock("/api/machines/<mid>/assign", "POST")
    def assign(mid):
        body = request.get_json(silent=True) or {}
        with lock:
            m = find(mid)
            if not m:
                return bad("unbekannter Rechner", 404)
            m.update(node=body.get("node") or None, status="online" if body.get("node") else "waiting")
        return jsonify({"ok": True})

    @_mock("/api/saves", "POST")
    def save_new():
        name = (request.get_json(silent=True) or {}).get("name", "").strip()
        if not name:
            return bad("Name fehlt")
        with lock:
            st["saves"].insert(0, {"id": f"s{int(time.time())}", "name": name, "tick": world.tick, "sim_time": world.sim_time(),
                                   "created": time.time(), "kind": "manual", "size": 50_000_000})
        return jsonify({"ok": True})

    @_mock("/api/saves/<sid>/load", "POST")
    def save_load(sid):
        return jsonify({"ok": True})

    @_mock("/api/saves/<sid>", "DELETE")
    def save_delete(sid):
        with lock:
            st["saves"] = [s for s in st["saves"] if s["id"] != sid]
        return jsonify({"ok": True})

    @_mock("/api/warnings/<wid>/dismiss", "POST")
    def dismiss(wid):
        with lock:
            st["warnings"] = [w for w in st["warnings"] if w["id"] != wid]
        return jsonify({"ok": True})

    return app


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8097)
    ap.add_argument("--phase", default="running", choices=["lobby", "running"])
    ap.add_argument("--config", default=str(ROOT / "config" / "welt-voll.toml"))
    args = ap.parse_args()
    config = load_config(args.config)
    tmp = Path(tempfile.mkdtemp(prefix="vc-ui-mock-"))
    broker = make_broker("memory", "")
    world = build_world(config, db_path=str(tmp / "welt.sqlite"), broker=broker)
    from virtualcompany.engine import attach_engine_nodes
    attach_engine_nodes(broker, config, memory_dir=str(tmp / "gedaechtnis"))
    world.start_loop()
    if args.phase == "running":
        world.start()
    app = mock_extras(world, args.phase)
    app.run(host="127.0.0.1", port=args.port, threaded=True)


if __name__ == "__main__":
    main()
