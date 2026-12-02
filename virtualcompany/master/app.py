"""Web-Oberfläche und API des Masters.

Seiten:
    /               Leitstelle (alles sehen, alles steuern)
    /firma/<n>      vereinfachte Ansicht einer Firma (Kiosk auf dem Client)
    /stadt/<n>      vereinfachte Ansicht einer Stadt (Kiosk auf dem Stadt-PC)

API (JSON):
    GET  /api/state                     Gesamtzustand
    GET  /api/view/<firm|city>/<id>     Zustand einer Firma/Stadt
    GET  /api/logs?since=<id>&node=<n>  neue Log-Einträge
    GET  /api/transactions?limit=&account=
    POST /api/world/start | pause | step
    POST /api/world/speed               {"ticks_per_second": 2}
    POST /api/events                    {"kind": "krise", "params": {...}, "duration": 24}
    POST /api/nodes/<node>/<pause|resume|reset>   {"agent": "..."} optional
"""

from __future__ import annotations

from typing import Any

from flask import Flask, abort, jsonify, render_template, request

from virtualcompany.master.world import World


def _entity_id(prefix: str, value: str) -> str:
    """/firma/1 -> firma-1, /firma/firma-1 -> firma-1"""
    return f"{prefix}-{value}" if value.isdigit() else value


def create_app(world: World) -> Flask:
    app = Flask(__name__)
    app.json.ensure_ascii = False  # Umlaute lesbar im JSON
    app.config["WORLD"] = world

    def ok(**data: Any):
        return jsonify({"ok": True, **data})

    def fail(message: str, status: int = 400):
        return jsonify({"ok": False, "error": message}), status

    # --- Seiten ----------------------------------------------------------------
    @app.get("/")
    def dashboard():
        return render_template("dashboard.html", name=world.config.name)

    @app.get("/firma/<value>")
    def firm_page(value: str):
        fid = _entity_id("firma", value)
        if not any(f.id == fid for f in world.config.firms):
            abort(404)
        return render_template("view.html", name=world.config.name, kind="firm", entity_id=fid)

    @app.get("/stadt/<value>")
    def city_page(value: str):
        cid = _entity_id("stadt", value)
        if not any(c.id == cid for c in world.config.cities):
            abort(404)
        return render_template("view.html", name=world.config.name, kind="city", entity_id=cid)

    # --- Lesen -----------------------------------------------------------------
    @app.get("/api/state")
    def state():
        return jsonify(world.snapshot())

    @app.get("/api/view/<kind>/<entity_id>")
    def view(kind: str, entity_id: str):
        try:
            return jsonify(world.view(kind, entity_id))
        except KeyError:
            return fail("unbekannt", 404)

    @app.get("/api/logs")
    def logs():
        since = request.args.get("since", default=0, type=int)
        node = request.args.get("node") or None
        return jsonify(world.logs.since(since, node=node))

    @app.get("/api/transactions")
    def transactions():
        limit = request.args.get("limit", default=50, type=int)
        account = request.args.get("account") or None
        return jsonify(world.ledger.transactions(limit, account))

    # --- Steuerung -------------------------------------------------------------
    @app.post("/api/world/<action>")
    def world_action(action: str):
        if action == "start":
            world.start()
        elif action == "pause":
            world.pause()
        elif action == "step":
            if world.running:
                return fail("Einzelschritt nur bei pausierter Welt")
            world.step()
        elif action == "speed":
            body = request.get_json(silent=True) or {}
            try:
                tps = world.set_speed(float(body.get("ticks_per_second", 1)))
            except (TypeError, ValueError):
                return fail("ticks_per_second muss eine Zahl sein")
            return ok(ticks_per_second=tps)
        else:
            return fail(f"unbekannte Aktion: {action}", 404)
        return ok(tick=world.tick, running=world.running)

    @app.get("/api/central")
    def central():
        """Zentralfirmen (Konten, Gebühren, Chef-Meldungen) und Ereignis-Takt."""
        if world.central is None:
            return jsonify({"enabled": False, "firms": [], "log": []})
        return jsonify(world.central.snapshot(world.tick))

    @app.post("/api/events")
    def trigger_event():
        body = request.get_json(silent=True) or {}
        try:
            ev = world.trigger_event(str(body.get("kind", "")), body.get("params") or None,
                                     body.get("duration"))
        except Exception as e:  # Ereignis-/Order-Prüfung liefert lesbare Gründe
            return fail(str(e))
        return ok(event=ev)

    @app.post("/api/nodes/<node_id>/<command>")
    def node_command(node_id: str, command: str):
        body = request.get_json(silent=True) or {}
        try:
            world.control_node(node_id, command, body.get("agent") or None)
        except KeyError as e:
            return fail(str(e), 404)
        except ValueError as e:
            return fail(str(e))
        return ok()

    @app.post("/api/ask")
    def ask_person():
        """Frage an eine Person. Body: {"node": "client-2", "agent": "chef", "question": "..."}"""
        body = request.get_json(silent=True) or {}
        try:
            ask_id = world.ask(str(body.get("node", "")), str(body.get("agent", "")), str(body.get("question", "")))
        except KeyError as e:
            return fail(str(e), 404)
        except ConnectionError as e:
            return fail(str(e), 503)
        except ValueError as e:
            return fail(str(e))
        return jsonify({"ok": True, "ask_id": ask_id})

    @app.get("/api/chat")
    def chat_history():
        return jsonify(world.conversation(request.args.get("node", ""), request.args.get("agent", "")))

    @app.post("/api/machines/<machine>/assign")
    def machine_assign(machine: str):
        """Einem Rechner einen Platz zuteilen. Body: {"node": "client-2"} oder {"node": null} zum Freigeben."""
        body = request.get_json(silent=True) or {}
        try:
            world.assign(machine, body.get("node") or None)
        except KeyError as e:
            return fail(str(e), 404)
        return ok()

    # --- Zentralbank -----------------------------------------------------------
    @app.get("/api/bank")
    def bank_state():
        return jsonify(world.bank.summary())

    @app.get("/api/bank/loans")
    def bank_loans():
        return jsonify(world.bank.loans_list(request.args.get("status") or None, request.args.get("borrower") or None))

    @app.post("/api/bank/rate")
    def bank_rate():
        """Body: {"rate": 0.035} setzt den Leitzins von Hand, {"rate": null} gibt ihn dem Bankchef zurück."""
        body = request.get_json(silent=True) or {}
        try:
            return ok(**world.bank.set_rate(body.get("rate")))
        except (TypeError, ValueError) as e:
            return fail(str(e))

    @app.post("/api/bank/block")
    def bank_block():
        """Body: {"frozen": true} sperrt alle neuen Kredite; {"borrower": "firma-1", "blocked": true} einen Kreditnehmer."""
        body = request.get_json(silent=True) or {}
        if "frozen" in body:
            world.bank.set_frozen(bool(body["frozen"]))
        if body.get("borrower"):
            world.bank.set_blocked(str(body["borrower"]), bool(body.get("blocked", True)))
        if "frozen" not in body and not body.get("borrower"):
            return fail("frozen oder borrower angeben")
        return ok(frozen=world.bank.frozen, blocked=sorted(world.bank.blocked))

    @app.post("/api/bank/loans")
    def bank_manual_loan():
        """Leitstelle vergibt einen Kredit ohne Bonitätsprüfung. Body: {"account", "amount", "term_days"}."""
        body = request.get_json(silent=True) or {}
        try:
            with world._lock:
                res = world.bank.manual_loan(str(body.get("account", "")), int(body.get("amount", 0)),
                                             int(body.get("term_days", 14)), world.tick)
        except (TypeError, ValueError, KeyError) as e:
            return fail(str(e))
        return jsonify(res)

    @app.errorhandler(404)
    def not_found(_e):
        if request.path.startswith("/api/"):
            return fail("nicht gefunden", 404)
        return "Seite nicht gefunden", 404

    return app
