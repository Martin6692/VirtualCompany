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
    GET  /api/wealth[/<id>]             Vermögen (Familien, Personen)
    GET  /api/catalog?q=&category=      Materialkatalog
    GET  /api/patents, /api/insolvency  Patentregister, Insolvenzgericht
    POST /api/world/start | pause | step
    POST /api/world/speed               {"ticks_per_second": 2}
    POST /api/sim/speed                 {"minutes_per_world_hour": 2.0}  Echtminuten je Weltstunde (live)
    POST /api/sim/start | stop          Simulation starten (aus der Lobby) / geordnet beenden
    POST /api/machines/<id>/approve     {"node": "client-2"} optional, sonst nächster freier Platz
    POST /api/machines/<id>/reject | assign
    GET  /api/saves                     Liste der Savegames
    POST /api/saves                     {"name": "Vor der Krise"}: Savegame jetzt anlegen
    POST /api/saves/<id>/load           zurückspringen
    DELETE /api/saves/<id>
    POST /api/warnings/<id>/dismiss
    GET  /api/models, /models/<datei>   KI-Modelle für die Clients (Download)
    POST /api/events                    {"kind": "krise", "params": {...}, "duration": 24}
    POST /api/nodes/<node>/<pause|resume|reset>   {"agent": "..."} optional
"""

from __future__ import annotations

import time
from typing import Any

from flask import Flask, abort, jsonify, render_template, request, send_from_directory

from virtualcompany.master.lifecycle import CheckpointError
from virtualcompany.master.ledger import LedgerError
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

    # --- Anzeige auf dem Client-Bildschirm --------------------------------------
    @app.get("/anzeige/<machine>")
    def display_page(machine: str):
        return render_template("anzeige.html", name=world.config.name, machine=machine)

    @app.get("/api/anzeige/<machine>")
    def display_target(machine: str):
        """Welche Seiten der Bildschirm dieses Rechners zeigen soll (leer: noch ohne Rolle)."""
        rec = next((r for r in world.machine_list(time.time()) if r["machine"] == machine), None)
        node = rec["node"] if rec else None
        pages = []
        if node:
            pages = ([f"/firma/{f.id}" for f in world.config.firms if f.node == node] +
                     [f"/stadt/{c.id}" for c in world.config.cities if c.node == node])
        return jsonify({"node": node, "pages": pages, "known": rec is not None})

    # --- Verlauf des Gesamtsystems ----------------------------------------------
    @app.get("/verlauf")
    def history_page():
        return render_template("verlauf.html", name=world.config.name)

    @app.get("/api/system")
    def system():
        return jsonify(world.ledger.system_history())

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

    @app.get("/api/wealth")
    def wealth():
        """Zentralbank-Sicht: Vermögen aller Familien und Personen (optional ?city=<id>&top=<n>)."""
        city = request.args.get("city") or None
        parent = next((c.households_account for c in world.config.cities if c.id == city), None) if city else None
        if city and parent is None:
            return fail("unbekannte Stadt", 404)
        return jsonify(world.ledger.wealth_overview(parent, request.args.get("top", default=10, type=int)))

    @app.get("/api/wealth/<sub_id>")
    def wealth_of(sub_id: str):
        """Eine Familie (<stadt>:h<N>) oder Person (<stadt>:p<N>)."""
        try:
            if ":p" in sub_id:
                return jsonify(world.ledger.person_wealth(sub_id))
            return jsonify(world.ledger.family_wealth(sub_id))
        except LedgerError:
            return fail("unbekannt", 404)

    @app.get("/api/catalog")
    def catalog_search():
        """Materialkatalog durchsuchen: ?q=<Text>&category=<Kategorie>&limit=<n>."""
        if world.catalog is None:
            return jsonify({"enabled": False, "summary": {}, "items": []})
        limit = max(1, min(request.args.get("limit", default=100, type=int), 500))
        found = world.catalog.search(request.args.get("q", ""), request.args.get("category") or None)
        items = [{**x.to_dict(), "active": x.id in world.config.goods} for x in found[:limit]]
        return jsonify({"enabled": True, "summary": world.catalog.summary(), "total": len(found), "items": items,
                        "categories": world.catalog.categories()})

    @app.get("/api/patents")
    def patents_list():
        return jsonify(world.patents.summary() if world.patents is not None else [])

    @app.get("/api/insolvency")
    def insolvency_state():
        """Insolvenzgericht: offene Not-Fälle, freie Firmenplätze und die letzten Verfahren."""
        if world.insolvency is None:
            return jsonify({"enabled": False, "vacant": [], "distress": {}, "cases": []})
        return jsonify({"enabled": True, **world.insolvency.summary()})

    # --- Steuerung -------------------------------------------------------------
    @app.post("/api/world/<action>")
    def world_action(action: str):
        if action == "start":
            try:
                world.start_sim()
            except ValueError as e:
                return fail(str(e), 409)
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
        return ok(tick=world.tick, running=world.running, phase=world.phase)

    # --- Lebenszyklus ----------------------------------------------------------
    @app.post("/api/sim/start")
    def sim_start():
        """Simulation starten (aus Lobby, Pause oder nach dem Ende). Fehlende Rollen pausieren."""
        try:
            world.start_sim()
        except ValueError as e:
            return fail(str(e), 409)
        return ok(phase=world.phase, tick=world.tick)

    @app.post("/api/sim/speed")
    def sim_speed():
        """Echtminuten je Weltstunde live ändern: wirkt im Tick-Takt und im Denkbudget der Knoten (docs/07)."""
        body = request.get_json(silent=True) or {}
        try:
            mpwh = world.set_minutes_per_world_hour(float(body.get("minutes_per_world_hour")))
        except (TypeError, ValueError):
            return fail("minutes_per_world_hour muss eine Zahl größer 0 sein")
        return ok(minutes_per_world_hour=mpwh, ticks_per_second=world.ticks_per_second)

    @app.post("/api/sim/stop")
    def sim_stop():
        """Geordnet beenden: Endstand holen, alle Clients löschen ihre Daten und fahren herunter."""
        try:
            world.stop_sim()
        except ValueError as e:
            return fail(str(e), 409)
        return ok(phase=world.phase)

    @app.get("/api/saves")
    def saves_list():
        return jsonify(world.saves.list())

    @app.post("/api/saves")
    def saves_create():
        body = request.get_json(silent=True) or {}
        name = str(body.get("name", "")).strip()
        if not name:
            return fail("name fehlt")
        try:
            info = world.checkpoint("manual", name)
        except CheckpointError as e:
            return fail(str(e), 409 if "läuft schon" in str(e) else 504)
        return ok(save=info)

    @app.post("/api/saves/<save_id>/load")
    def saves_load(save_id: str):
        try:
            info = world.load_save(save_id)
        except KeyError as e:
            return fail(str(e), 404)
        except ValueError as e:
            return fail(str(e), 409)
        return ok(save=info, tick=world.tick, phase=world.phase)

    @app.delete("/api/saves/<save_id>")
    def saves_delete(save_id: str):
        try:
            world.saves.delete(save_id)
        except KeyError as e:
            return fail(str(e), 404)
        return ok()

    @app.post("/api/warnings/<int:warning_id>/dismiss")
    def warning_dismiss(warning_id: int):
        if not world.warnings.dismiss(warning_id):
            return fail("unbekannte Warnung", 404)
        return ok()

    # --- Modelle für die Clients (nur Intranet, Prüfsumme im Katalog) ----------
    @app.get("/api/models")
    def models_list():
        return jsonify(world.models.entries())

    @app.get("/models/<path:name>")
    def models_download(name: str):
        if world.models.get(name) is None:
            abort(404)
        return send_from_directory(world.models.dir.resolve(), name, as_attachment=True, conditional=True)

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

    @app.get("/api/console/<node>")
    def console(node: str):
        """Live-Mitschrift der Modellaufrufe eines Knotens (nur lesend)."""
        return jsonify({"entries": world.console(node)})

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

    @app.post("/api/machines/<machine>/approve")
    def machine_approve(machine: str):
        """Wartenden Rechner freigeben. Body: {"node": "client-2"} optional, sonst der nächste freie Platz."""
        body = request.get_json(silent=True) or {}
        try:
            node = world.approve(machine, body.get("node") or None)
        except KeyError as e:
            return fail(str(e), 404)
        except ValueError as e:
            return fail(str(e), 409)
        return ok(node=node)

    @app.post("/api/machines/<machine>/reject")
    def machine_reject(machine: str):
        try:
            world.reject(machine)
        except KeyError as e:
            return fail(str(e), 404)
        return ok()

    @app.errorhandler(404)
    def not_found(_e):
        if request.path.startswith("/api/"):
            return fail("nicht gefunden", 404)
        return "Seite nicht gefunden", 404

    return app
