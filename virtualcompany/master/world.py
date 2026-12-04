"""Welt-Engine: Zeittakt, Annahme aller Anfragen, Steuerung.

Pro Tick:
1. Tick hochzählen
2. Markt abrechnen
3. abgelaufene Ereignisse beenden
4. Tick-Nachricht an alle (Zeit, Preise, Ereignisse, Nachfrage-Faktoren)
5. jedem Knoten seine Kontostände und Lager schicken

Anfragen der Knoten (Orders, Produktion, Überweisungen, Ideen, Logs) kommen
über den Kanal master.inbox und werden sofort geprüft und beantwortet.
Ein Knoten darf nur über die Konten verfügen, die ihm laut Konfiguration gehören.
"""

from __future__ import annotations

import json
import logging
import tempfile
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from virtualcompany.common import messages as m
from virtualcompany.common.config import Config
from virtualcompany.common.thinkbudget import recommend_max_citizens
from virtualcompany.master.bank import Bank
from virtualcompany.common.modelstore import ModelCatalog
from virtualcompany.master.backup import BackupService
from virtualcompany.master.broker import Broker
from virtualcompany.master.events import EventManager
from virtualcompany.master.history import History
from virtualcompany.master.ideas import IdeaReviewer
from virtualcompany.master.labor import CityPayroll, LaborMarket
from virtualcompany.master.insolvency import InsolvencyError
from virtualcompany.master.ledger import SYSTEM_BANK, SYSTEM_STATE, Ledger, LedgerError
from virtualcompany.master.lifecycle import Barrier, CheckpointError, LifecycleMixin  # noqa: F401
from virtualcompany.master.logs import LogBuffer
from virtualcompany.master.machines import MachineRegistry
from virtualcompany.master.market import ClearingResult, Market, OrderRejected
from virtualcompany.master.patents import PatentError
from virtualcompany.master.production import Production, ProductionError
from virtualcompany.master.saves import SaveStore
from virtualcompany.master.warnings import Warnings

log = logging.getLogger(__name__)

CONSOLE_KEEP = 6             # so viele Modellaufrufe je Knoten zeigt die KI-Konsole
NODE_TIMEOUT = 30.0          # Sekunden ohne Nachricht -> offline
INVARIANT_EVERY = 24         # Ticks zwischen zwei Ledger-Prüfungen
MIN_TPS, MAX_TPS = 0.001, 50.0       # 0,001 Ticks/s = 1000 s je Tick (16 Echtminuten je Weltstunde bei 60-Minuten-Ticks)

EXPECTED_ERRORS = (LedgerError, OrderRejected, ProductionError, PermissionError,
                   ValueError, KeyError, TypeError)


@dataclass
class NodeInfo:
    id: str
    role: str = "?"
    last_seen: float = 0.0
    console: dict = field(default_factory=dict)     # KI-Konsole: die letzten Modellaufrufe (nur im Speicher)
    paused: bool = False
    agents: list[str] = field(default_factory=list)
    status: dict[str, Any] = field(default_factory=dict)
    stateful: bool = False          # schickt zum Stichtag seinen Stand
    state_synced: bool = True       # hat den Stand des Masters schon (False nach Savegame-Laden/Neustart)

    def online(self, now: float) -> bool:
        return now - self.last_seen < NODE_TIMEOUT

    def to_dict(self, now: float, frozen: bool = False) -> dict[str, Any]:
        return {"id": self.id, "role": self.role, "online": self.online(now), "paused": self.paused,
                "frozen": frozen,
                "last_seen": round(now - self.last_seen, 1) if self.last_seen else None,
                "agents": self.agents, "status": self.status}


class World(LifecycleMixin):
    NODE_TIMEOUT = NODE_TIMEOUT

    def __init__(self, config: Config, ledger: Ledger, broker: Broker, market: Market,
                 production: Production, ideas: IdeaReviewer, events: EventManager, logs: LogBuffer,
                 labor: LaborMarket | None = None, saves: SaveStore | None = None,
                 backup: BackupService | None = None, models: ModelCatalog | None = None):
        self.config = config
        self.ledger = ledger
        self.broker = broker
        self.market = market
        self.production = production
        self.ideas = ideas
        self.events = events
        self.logs = logs
        self.labor = labor or LaborMarket(ledger, config, production)
        self.bank = Bank(self)                 # Zentralbank: Leitzins, Kredite, Sparkonten
        # Hooks (bootstrap setzt sie): Materialkatalog, Patente, Insolvenz, Bank (master/bank.py, optional)
        self.catalog = None
        self.patents = None
        self.insolvency = None

        self.tick = int(ledger.get_meta("tick", "0") or 0)
        self.phase = "lobby"                   # lobby | running | paused | ending | ended
        self.freeze_missing = False            # Rollen ohne Client einfrieren (ab "Start" in der Leitstelle)
        self.warnings = Warnings()
        self.registry = MachineRegistry(ledger)
        if saves is None:
            if config.saves_dir:
                saves_dir = Path(config.saves_dir)
            elif ledger.path == ":memory:":
                saves_dir = Path(tempfile.mkdtemp(prefix="vc-saves-"))
            else:
                saves_dir = Path(ledger.path).parent / "saves"
            saves = SaveStore(saves_dir, config.keep_auto_saves)
        self.saves = saves
        self.backup = backup or BackupService(ledger, config.backup_path, config.backup_keep_days,
                                              config.backup_interval_hours)
        self.models = models or ModelCatalog(config.models_dir, config.model_file, config.model_name)
        self._step_lock = threading.RLock()    # ein Tick (samt Versand) und ein Stichtag nie gleichzeitig
        self._barrier: Barrier | None = None
        self._next_checkpoint: float | None = None
        self.last_checkpoint: dict[str, Any] = {"tick": None, "time": None, "ts": None}
        self.ticks_per_second = config.ticks_per_second
        self._sync_world_hour()
        self.invariant_problems: list[str] = []
        self.central = None                    # Zentralfirmen (bootstrap hängt sie ein)
        self.history = History()               # Verlauf für die Diagramme der Kiosk-Ansichten

        self.owners: dict[str, str] = {}       # Konto -> Knoten
        self.nodes: dict[str, NodeInfo] = {}
        for f in config.firms:
            self.owners[f.id] = f.node
            self.nodes[f.node] = NodeInfo(f.node, role="firm")
        for c in config.cities:
            self.owners[c.id] = c.node
            self.owners[c.households_account] = c.node
            self.nodes.setdefault(c.node, NodeInfo(c.node, role="city"))

        self.chats: dict[tuple[str, str], deque[dict[str, Any]]] = {}   # (Knoten, Person) -> Gespräch
        self._pending_asks: dict[str, tuple[str, str, float]] = {}      # ask_id -> (Knoten, Person, Zeit)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- Einrichtung -----------------------------------------------------------
    def _ensure_accounts(self) -> None:
        """Konten und Anlagen anlegen, die es noch nicht gibt (beim ersten Start mit Startkapital)."""
        led = self.ledger
        led.ensure_account(SYSTEM_BANK, "Zentralbank", "system", allow_negative=True)
        led.ensure_account(SYSTEM_STATE, "Staat", "system", allow_negative=True)
        for f in self.config.firms:
            if led.ensure_account(f.id, f.name, "firm", tick=self.tick) and f.start_capital > 0:
                led.transfer(SYSTEM_BANK, f.id, f.start_capital, "start_capital", "Startkapital", self.tick)
            self.production.register(f.id, f.labor_per_tick, f.recipes)
        for c in self.config.cities:
            if led.ensure_account(c.id, f"{c.name} (Stadtkasse)", "city", tick=self.tick) and c.treasury > 0:
                led.transfer(SYSTEM_BANK, c.id, c.treasury, "start_capital", "Startkapital", self.tick)
            hh = c.households_account
            if led.ensure_account(hh, f"{c.name} (Haushalte)", "households", tick=self.tick) \
                    and c.households_capital > 0:
                led.transfer(SYSTEM_BANK, hh, c.households_capital, "start_capital", "Ersparnisse", self.tick)

    def _migrate_assignments(self) -> None:
        """Alte Datenbanken: Zuteilungen standen in meta["assignments"], jetzt in der Rechnertabelle."""
        try:
            old = dict(json.loads(self.ledger.get_meta("assignments", "{}") or "{}"))
        except ValueError:
            old = {}
        for machine, node in old.items():
            if self.registry.get(machine) is None:
                self.registry.touch(machine)
                self.registry.approve(machine, node)
        if old:
            self.ledger.set_meta("assignments", "{}")

    def setup(self) -> None:
        """Vom letzten vollständigen Stichtag starten (falls es einen gibt), Konten anlegen, Inbox abonnieren.
        Die Welt beginnt in der Lobby: Die Uhr steht, bis die Leitstelle "Start" drückt."""
        with self._lock:
            self.restore_latest_on_startup()
            self._ensure_accounts()
            self.bank.setup()
            self._migrate_assignments()
            self.invariant_problems = self.ledger.check_invariants()
            led = self.ledger
        self.broker.subscribe(m.CH_INBOX, self._on_message)
        self.logs.add("master", f"Welt bereit bei Tick {self.tick}: {len(self.config.firms)} Firma(en), "
                                f"{len(self.config.cities)} Stadt/Städte", tick=self.tick)
        if self.invariant_problems:
            for p in self.invariant_problems:
                self.logs.add("master", f"Ledger-Prüfung: {p}", level="error", tick=self.tick)

    # --- Zeit ------------------------------------------------------------------
    def sim_time(self, tick: int | None = None) -> str:
        t = self.tick if tick is None else tick
        return (self.config.start_time + timedelta(minutes=t * self.config.minutes_per_tick)).isoformat()

    def set_speed(self, ticks_per_second: float) -> float:
        tps = max(MIN_TPS, min(MAX_TPS, float(ticks_per_second)))
        self.ticks_per_second = tps
        self._sync_world_hour()
        return tps

    @property
    def minutes_per_world_hour(self) -> float:
        """Echtminuten je Weltstunde (der Regler der Leitstelle; Grundlage des Denkbudgets der Knoten)."""
        return self.config.minutes_per_world_hour

    def _sync_world_hour(self) -> None:
        """Config.minutes_per_world_hour folgt dem Tick-Takt: 1 Tick = minutes_per_tick Weltminuten."""
        mpwh = round(1.0 / (max(1, self.config.minutes_per_tick) * self.ticks_per_second), 6)
        object.__setattr__(self.config, "minutes_per_world_hour", mpwh)   # Config ist eingefroren, der Regler nicht

    def set_minutes_per_world_hour(self, minutes: float) -> float:
        """Echtminuten je Weltstunde einstellen (wirkt im nächsten Tick-Takt und in der Tick-Nachricht an die
        Knoten). Gibt den tatsächlich gesetzten Wert zurück (Tempo-Grenzen MIN_TPS..MAX_TPS)."""
        minutes = float(minutes)
        if not minutes > 0:
            raise ValueError("minutes_per_world_hour muss größer als 0 sein")
        self.set_speed(1.0 / (max(1, self.config.minutes_per_tick) * minutes))
        return self.minutes_per_world_hour

    def recommended_max_citizens(self, hardware: dict[str, Any] | None) -> int | None:
        """Bürger je Stadt-PC aus den gemeldeten Messwerten (tokens_per_s, ram_free_gb); None ohne Messung."""
        hw = hardware or {}
        if not hw.get("tokens_per_s"):
            return None
        return recommend_max_citizens(hw, self.minutes_per_world_hour)

    def step(self) -> int:
        with self._step_lock:
            return self._step()

    def _step(self) -> int:
        with self._lock:
            frozen = self.frozen_nodes()
            self.tick += 1
            tick = self.tick
            result = self.market.clear(tick)
            payroll = self.labor.step(tick, self._frozen_accounts(frozen))
            bank_out = self.bank.step(tick)
            ended = self.events.expire(tick)
            if self.patents is not None:
                for p in self.patents.expire(tick):
                    self.logs.add("master", f"Patent auf {p.product} (Inhaber {p.owner}) ist abgelaufen",
                                  tick=tick)
            if self.insolvency is not None:
                self.insolvency.check(tick)
            self.history.record(self, tick, result.trades)
            self.ledger.set_meta("tick", str(tick))
            if tick % INVARIANT_EVERY == 0:
                self.invariant_problems = self.ledger.check_invariants()
                for p in self.invariant_problems:
                    self.logs.add("master", f"Ledger-Prüfung: {p}", level="error", tick=tick)
            tick_data = self._tick_payload(tick)

        for ev in ended:
            self.logs.add("master", f"Ereignis beendet: {ev.title}", tick=tick)
            self.broker.publish(m.CH_EVENT, m.make_message(
                m.T_EVENT, "master", {"action": "ended", "event": ev.to_dict()}, tick))
        if self.central is not None:
            self.central.step(tick)               # Zentralfirmen: Tagesgebühren, Ereignis-Takt
        if self.insolvency is not None:
            self.insolvency.flush()
        self._notify_clearing(result, tick, frozen)
        self._notify_payroll(payroll, tick, frozen)
        self.bank.publish(bank_out, tick)
        self.broker.publish(m.CH_TICK, m.make_message(m.T_TICK, "master", tick_data, tick))
        self._publish_accounts(tick, frozen)
        return tick

    def _tick_payload(self, tick: int) -> dict[str, Any]:
        market = self.market.snapshot(with_history=False)
        return {
            "tick": tick,
            "sim_time": self.sim_time(tick),
            "minutes_per_tick": self.config.minutes_per_tick,
            "running": self.running,
            "phase": self.phase,
            "ticks_per_second": self.ticks_per_second,
            "minutes_per_world_hour": self.minutes_per_world_hour,
            "market": {g["id"]: {k: g[k] for k in ("last_price", "volume", "best_bid", "best_ask")}
                       for g in market},
            "events": [e.to_dict() for e in self.events.active(tick)],
            "demand_factors": self.events.demand_factors(tick, list(self.config.goods)),
            "mood": self.events.mood(tick),
            **self._regional_payload(tick),
        }

    def _regional_payload(self, tick: int) -> dict[str, Any]:
        """Regionale Ereignisse: Nachfrage und Stimmung je betroffener Stadt (leer, solange keines läuft)."""
        by_city = self.events.by_city(tick, list(self.config.goods))
        if not by_city:
            return {}
        return {"demand_by_city": {c: v["demand_factors"] for c, v in by_city.items()},
                "mood_by_city": {c: v["mood"] for c, v in by_city.items()}}

    def _notify_clearing(self, result: ClearingResult, tick: int, frozen: set[str] = frozenset()) -> None:
        if result.trades:
            self.broker.publish(m.CH_TRADES, m.make_message(
                m.T_TRADES, "master", {"trades": [t.to_dict() for t in result.trades]}, tick))
        for t in result.trades:
            for account, side, oid in ((t.buyer, "buy", t.buy_order), (t.seller, "sell", t.sell_order)):
                node = self.owners.get(account)
                if node and node not in frozen:
                    self.broker.publish(m.ch_reply(node), m.make_message(
                        m.T_FILL, "master", {**t.to_dict(), "account": account, "side": side, "order_id": oid},
                        tick))
        for order, reason in [(o, r) for o, r in result.dropped] + [(o, "expired") for o in result.expired]:
            node = self.owners.get(order.account)
            if node and node not in frozen:
                self.broker.publish(m.ch_reply(node), m.make_message(
                    m.T_ORDER_CLOSED, "master", {"order": order.to_dict(), "reason": reason}, tick))

    def _notify_payroll(self, payroll: dict[str, CityPayroll], tick: int, frozen: set[str] = frozenset()) -> None:
        for c in self.config.cities:
            pr = payroll.get(c.id)
            if pr is None or not self.labor.openings or c.node in frozen:
                continue
            self.broker.publish(m.ch_reply(c.node), m.make_message(m.T_PAYROLL, "master", {
                "city": c.id, "paid": {str(k): v for k, v in pr.paid.items()},
                "employed": {str(k): v for k, v in pr.employed.items()},
                "wages": {str(k): v for k, v in pr.wages.items()}, "tax": pr.tax, "gross": pr.gross}, tick))

    def _account_view(self, account: str, tick: int) -> dict[str, Any]:
        acc = self.ledger.account(account)
        view = {"name": acc["name"], "kind": acc["kind"], "balance": acc["balance"],
                "holdings": self.ledger.holdings(account),
                "open_orders": [o.to_dict() for o in self.market.open_orders(account)]}
        if self.production.is_registered(account):
            if self.labor.openings or self.production.has_workforce(account):
                view["labor"] = self.labor.firm_view(account)
            view.update({"labor_capacity": self.production.capacity(account),
                         "labor_facility": self.production.facility_capacity(account),
                         "labor_left": self.production.labor_left(account, tick),
                         "recipes": self.production.allowed(account)})
        return view

    def _publish_accounts(self, tick: int, frozen: set[str] = frozenset()) -> None:
        by_node: dict[str, list[str]] = {}
        for account, node in self.owners.items():
            by_node.setdefault(node, []).append(account)
        for node, accounts in by_node.items():
            if node in frozen:
                continue
            with self._lock:
                data = {"accounts": {a: self._account_view(a, tick) for a in accounts}}
            self.broker.publish(m.ch_reply(node), m.make_message(m.T_ACCOUNTS, "master", data, tick))

    # --- Takt-Schleife ---------------------------------------------------------
    def start_loop(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="welt-takt", daemon=True)
            self._thread.start()

    def stop_loop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        base = next_at = time.monotonic()      # base: geplante Zeit des letzten Ticks
        last_check = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if now - last_check >= 1.0:
                last_check = now
                try:
                    self.housekeeping()
                except Exception:
                    log.exception("Fehler im Wächter")
            if not self.running or self._barrier is not None:
                self._stop.wait(0.05)
                base = next_at = time.monotonic()
                continue
            next_at = min(next_at, base + 1.0 / self.ticks_per_second)   # Tempo live änderbar (Leitstelle)
            if now < next_at:
                self._stop.wait(min(next_at - now, 0.25))
                continue
            try:
                if self.checkpoint_due():
                    self.begin_checkpoint("auto", "Stichtag")
                    continue
                self.step()
            except Exception:
                log.exception("Fehler im Welttakt")
                self.logs.add("master", "Fehler im Welttakt – Welt angehalten (Details im Server-Log)",
                              level="error", tick=self.tick)
                self.pause()
            base = next_at
            next_at = base + 1.0 / self.ticks_per_second
            if next_at < time.monotonic():
                base = next_at = time.monotonic()

    # --- Anfragen der Knoten ---------------------------------------------------
    def _own(self, node: NodeInfo, account: Any) -> str:
        account = str(account)
        if self.owners.get(account) != node.id:
            raise PermissionError(f"Knoten {node.id} darf nicht über Konto {account} verfügen")
        return account

    # --- Gespräche mit Personen ------------------------------------------------
    ASK_TIMEOUT = 180.0
    MAX_PENDING_ASKS = 30

    def _chat(self, node: str, agent: str) -> deque:
        return self.chats.setdefault((node, agent), deque(maxlen=60))

    def ask(self, node_id: str, agent: str, question: str) -> str:
        """Frage einer Person im Browser an eine Person auf einem Knoten weiterleiten."""
        question = str(question).strip()
        agent = str(agent).strip()
        if not question or not agent:
            raise ValueError("Frage und Person fehlen")
        if len(question) > 500 or len(agent) > 100:
            raise ValueError("Frage oder Kennung zu lang")
        now = time.time()
        with self._lock:
            node = self.nodes.get(node_id)
            if node is None:
                raise KeyError(f"unbekannter Knoten: {node_id}")
            if not node.online(now):
                raise ConnectionError(f"Knoten {node_id} ist offline")
            for k in [k for k, (_n, _a, t) in self._pending_asks.items() if now - t > self.ASK_TIMEOUT]:
                _n, a, _t = self._pending_asks.pop(k)
                self._chat(_n, a).append({"role": "system", "text": "Keine Antwort erhalten.", "tick": self.tick})
            if len(self._pending_asks) >= self.MAX_PENDING_ASKS:
                raise ConnectionError("Zu viele offene Fragen, bitte kurz warten")
            ask_id = uuid.uuid4().hex[:12]
            self._pending_asks[ask_id] = (node_id, agent, now)
            self._chat(node_id, agent).append({"role": "user", "text": question, "tick": self.tick})
        self.broker.publish(m.ch_reply(node_id), m.make_message(
            m.T_ASK, "master", {"ask_id": ask_id, "agent": agent, "question": question}, self.tick))
        return ask_id

    def conversation(self, node_id: str, agent: str) -> dict[str, Any]:
        with self._lock:
            msgs = list(self.chats.get((node_id, agent), ()))
            pending = any(n == node_id and a == agent for n, a, _t in self._pending_asks.values())
        return {"node": node_id, "agent": agent, "messages": msgs, "pending": pending}

    def _on_answer(self, node: NodeInfo, data: dict[str, Any]) -> None:
        ask = self._pending_asks.pop(str(data.get("ask_id", "")), None)
        node_id, agent = (ask[0], ask[1]) if ask else (node.id, str(data.get("agent", "")))
        if node_id != node.id:      # ein Knoten darf nur auf Fragen an sich selbst antworten
            return
        self._chat(node_id, agent).append({
            "role": "agent", "text": str(data.get("text", ""))[:1000], "tick": self.tick,
            "source": str(data.get("source", "")), "activity": str(data.get("activity", ""))[:200]})

    # --- Anmeldung und Freigabe der Rechner -------------------------------------
    def slots(self) -> list[tuple[str, str]]:
        """Alle Plätze der Welt (Knoten, Rolle) in fester Reihenfolge: erst Firmen, dann Stadt-Knoten."""
        out: list[tuple[str, str]] = [(f.node, "firm") for f in self.config.firms]
        for c in self.config.cities:
            if (c.node, "city") not in out:
                out.append((c.node, "city"))
        return out

    def assignments(self) -> dict[str, str]:
        """Rechner -> Platz für alle freigegebenen Rechner (nur Plätze, die es in der Konfiguration gibt)."""
        valid = dict(self.slots())
        return {k: v for k, v in self.registry.assignments().items() if v in valid}

    def _entities(self, node: str) -> list[str]:
        return ([f.id for f in self.config.firms if f.node == node] +
                [c.id for c in self.config.cities if c.node == node])

    def _assignment_message(self, machine: str, node: str | None, error: str = "") -> dict[str, Any]:
        rec = self.registry.get(machine) or {}
        role = dict(self.slots()).get(node or "", "")
        if node:
            error = ""
        elif not error:
            error = "abgelehnt" if rec.get("rejected") else "wartet auf die Freigabe in der Leitstelle"
        data = {"ok": bool(node), "machine": machine, "node": node, "role": role,
                "entities": self._entities(node) if node else [], "error": error,
                "waiting": not node, "rejected": bool(rec.get("rejected")), "phase": self.phase,
                "mac": rec.get("mac", ""),
                "max_citizens": self.recommended_max_citizens(rec.get("hardware")),
                "minutes_per_world_hour": self.minutes_per_world_hour,
                "config": self.config.raw_text if node else "",
                "state": self.node_state(node) if node else None,
                "model": self.models.default() if node else None,
                "web_port": self.config.web_port}
        return m.make_message(m.T_ASSIGNMENT, "master", data, self.tick)

    def _handle_assign(self, machine: str, data: dict[str, Any]) -> None:
        """Ein Rechner meldet sich (neu, nach einem Neustart oder als Lebenszeichen)."""
        reply: dict[str, Any] | None
        with self._lock:
            is_new = self.registry.get(machine) is None
            rec = self.registry.touch(machine, str(data.get("hostname", "")), dict(data.get("hardware") or {}),
                                      str(data.get("mac", "")), time.time())
            name = rec["hostname"] or machine
            if is_new:
                self.logs.add("master", f"Neuer Rechner {name} ({rec['mac'] or machine}) wartet auf die "
                                        "Freigabe in der Leitstelle", tick=self.tick)
            valid = dict(self.slots())
            node = rec["node"] if rec["status"] == "approved" else None
            if node and node not in valid:
                self.registry.release(machine)
                node = None
            if rec["wipe_pending"]:
                reply = self._wipe_message()            # er war beim Beenden nicht erreichbar
            elif data.get("beat") and node and data.get("node") == node:
                reply = None                            # Lebenszeichen, nichts hat sich geändert
                # Auch die Rolle lebt: eingefrorene Knoten bekommen keine Konten und senden daher von sich
                # aus nichts. Ohne das taute z. B. ein Knoten nach langer Lobby nie wieder auf.
                info = self.nodes.get(node)
                if info is not None:
                    info.last_seen = time.time()
            else:
                reply = self._assignment_message(machine, node)
                if node:
                    info = self.nodes.setdefault(node, NodeInfo(node, role=valid[node]))
                    info.state_synced = True            # der Stand steckt in der Zuteilung
        if reply is not None:
            self.broker.publish(m.ch_reply(machine), reply)

    def approve(self, machine: str, node: str | None = None) -> str:
        """Leitstelle: Rechner freigeben. Ohne Platz: der nächste freie. Gibt den Platz zurück."""
        with self._lock:
            if self.registry.get(machine) is None:
                raise KeyError(f"unbekannter Rechner: {machine}")
            if node is None:
                taken = set(self.assignments().values())
                free = [n for n, _ in self.slots() if n not in taken]
                if not free:
                    raise ValueError("alle Plätze der Welt sind vergeben")
                node = free[0]
        self.assign(machine, node)
        return node

    def reject(self, machine: str) -> None:
        """Leitstelle: Rechner ablehnen. Er bekommt keine Rolle und wartet weiter (oder verliert seine)."""
        with self._lock:
            if self.registry.get(machine) is None:
                raise KeyError(f"unbekannter Rechner: {machine}")
            self.registry.release(machine, rejected=True)
            self.logs.add("master", f"Rechner {machine} abgelehnt", tick=self.tick)
            reply = self._assignment_message(machine, None)
        self.broker.publish(m.ch_reply(machine), reply)

    def assign(self, machine: str, node: str | None) -> None:
        """Leitstelle: einem Rechner einen Platz zuweisen (Platz wird dem bisherigen Rechner entzogen)
        oder die Zuteilung aufheben (node=None, der Rechner wartet dann wieder auf Freigabe)."""
        with self._lock:
            valid = dict(self.slots())
            if node is not None and node not in valid:
                raise KeyError(f"unbekannter Platz: {node}")
            if self.registry.get(machine) is None:
                raise KeyError(f"unbekannter Rechner: {machine}")
            asg = self.assignments()
            evicted = [k for k, v in asg.items() if v == node and k != machine] if node else []
            for k in evicted:
                self.registry.release(k)
            if node:
                self.registry.approve(machine, node)
                info = self.nodes.setdefault(node, NodeInfo(node, role=valid[node]))
                info.state_synced = True
            else:
                self.registry.release(machine)
            replies = {k: self._assignment_message(k, node if k == machine else None,
                                                   "" if k == machine and node else "nicht mehr zugeteilt")
                       for k in [machine, *evicted]}
            self.logs.add("master", f"Zuteilung: {machine} -> {node or 'nichts'}", tick=self.tick)
        for k, reply in replies.items():
            self.broker.publish(m.ch_reply(k), reply)

    def machine_list(self, now: float) -> list[dict[str, Any]]:
        valid = dict(self.slots())
        out = []
        for rec in self.registry.all():
            node = rec["node"] if rec["status"] == "approved" and rec["node"] in valid else None
            n = self.nodes.get(node) if node else None
            alive = bool(rec["last_seen"] and time.time() - rec["last_seen"] < NODE_TIMEOUT) or bool(
                n and n.online(time.time()))
            if node is None:
                status = "waiting"
            elif not alive:
                status = "offline"
            elif n is not None and n.online(time.time()):
                status = "online"
            else:
                status = "approved"
            cp_ts = rec["checkpoint_ts"]
            out.append({"machine": rec["id"], "mac": rec["mac"], "hostname": rec["hostname"],
                        "hardware": rec["hardware"], "status": status, "node": node,
                        "max_citizens": self.recommended_max_citizens(rec["hardware"]),
                        "role": valid.get(node or "", ""), "online": alive,
                        "rejected": rec["rejected"],
                        "seen": round(now - rec["last_seen"], 1) if rec["last_seen"] else None,
                        "checkpoint_tick": rec["checkpoint_tick"],
                        "checkpoint_age": round(time.time() - cp_ts, 1) if cp_ts else None})
        return out

    def _on_message(self, channel: str, msg: dict[str, Any]) -> None:
        sender, typ, data = msg["sender"], msg["type"], msg.get("data") or {}
        if sender == "master":
            return
        if typ == m.T_ASSIGN:
            self._handle_assign(sender, data)
            return
        if typ == m.T_WIPED:
            self._on_wiped(sender, data)
            return
        with self._lock:
            node = self.nodes.setdefault(sender, NodeInfo(sender))
            node.last_seen = time.time()
            try:
                result = self.handle(node, typ, data)
            except EXPECTED_ERRORS as e:
                result = {"ok": False, "error": str(e)}
            except Exception:
                log.exception("Fehler bei Anfrage %s von %s", typ, sender)
                result = {"ok": False, "error": "interner Fehler im Master"}
            tick = self.tick
        if self.insolvency is not None:
            self.insolvency.flush()
        if result is not None:
            self.broker.publish(m.ch_reply(sender), m.make_message(
                m.T_RESULT, "master", {"request_type": typ, **result}, tick, reply_to=msg.get("id")))

    def handle(self, node: NodeInfo, typ: str, data: dict[str, Any]) -> dict[str, Any] | None:
        tick = self.tick
        if typ == m.T_HELLO:
            node.role = str(data.get("role", node.role))
            node.agents = [str(a) for a in data.get("agents", [])][:50]
            node.stateful = bool(data.get("stateful", False))
            self.logs.add(node.id, "angemeldet", tick=tick)
            if node.stateful and not node.state_synced:       # Master wurde neu gestartet / Savegame geladen
                self._push_state(node.id)
            return {"ok": True, "tick": tick, "sim_time": self.sim_time(),
                    "accounts": sorted(a for a, n in self.owners.items() if n == node.id),
                    "paused": node.paused}
        if typ == m.T_STATUS:
            node.status = dict(data)
            if "agents" in data:
                node.agents = [str(a) for a in data["agents"]][:50]
            return None
        if typ == m.T_LOG:
            self.logs.add(node.id, str(data.get("text", ""))[:2000], level=str(data.get("level", "info")),
                          agent=data.get("agent"), tick=tick)
            return None

        if typ == m.T_CONSOLE:
            call = str(data.get("call", ""))[:40]
            entry = node.console.setdefault(call, {"call": call, "ts": time.time()})
            for key in ("who", "state", "prompt", "text", "error"):
                if key in data:
                    entry[key] = str(data[key])[-6000:]
            entry["seconds"] = data.get("seconds")
            while len(node.console) > CONSOLE_KEEP:
                node.console.pop(next(iter(node.console)))
            return None

        if typ == m.T_STATE:
            self._on_state(node.id, data)
            return None

        if node.paused:
            return {"ok": False, "error": "Knoten ist angehalten"}

        if typ == m.T_ORDER:
            acc = self._own(node, data["account"])
            order = self.market.submit(acc, str(data["good"]), str(data["side"]), int(data["qty"]),
                                       int(data["limit"]), tick, ttl=int(data.get("ttl", 1)))
            return {"ok": True, "order": order.to_dict()}
        if typ == m.T_CANCEL:
            acc = self._own(node, data["account"])
            return {"ok": self.market.cancel(int(data["order_id"]), acc)}
        if typ == m.T_PRODUCE:
            acc = self._own(node, data["account"])
            outputs = self.production.produce(acc, str(data["recipe"]), int(data.get("runs", 1)), tick)
            return {"ok": True, "produced": outputs, "labor_left": self.production.labor_left(acc, tick)}
        if typ == m.T_CONSUME:
            acc = self._own(node, data["account"])
            self.ledger.consume(acc, str(data["good"]), int(data["qty"]),
                                memo=str(data.get("memo", ""))[:200], tick=tick)
            return {"ok": True}
        if typ == m.T_TRANSFER:
            src = self._own(node, data["from"])
            dst = str(data["to"])
            memo = str(data.get("memo", ""))[:200]
            purpose = str(data.get("purpose", ""))
            if purpose in ("steuer", "buergergeld") and self.central is not None and self.central.enabled:
                route = self.central.route_tax if purpose == "steuer" else self.central.route_benefit
                tx = route(src, dst, int(data["amount"]), tick, memo or purpose)   # Finanzamt / Harz-IV-Bank
            else:
                tx = self.ledger.transfer(src, dst, int(data["amount"]), kind="transfer", memo=memo, tick=tick)
            return {"ok": True, "transaction": tx}
        if typ == m.T_ANSWER:
            self._on_answer(node, data)
            return None
        if typ == m.T_JOBS:
            acc = self._own(node, data["account"])
            self.labor.post_jobs(acc, int(data["slots"]), int(data["wage"]), tick)
            return None
        if typ == m.T_APPLY:
            city = str(data["city"])
            if self.owners.get(city) != node.id:
                raise PermissionError(f"Knoten {node.id} darf nicht für {city} sprechen")
            self.labor.apply(city, list(data.get("people", [])), tick)
            return None
        if typ == m.T_QUIT:
            city = str(data["city"])
            if self.owners.get(city) != node.id:
                raise PermissionError(f"Knoten {node.id} darf nicht für {city} sprechen")
            self.labor.quit(city, [int(i) for i in data.get("ids", [])])
            return None
        if typ == m.T_GOSSIP:
            self._forward_gossip(node, data)
            return None
        if typ in (m.T_APPLY_CREDIT, m.T_SAVINGS):
            return self.bank.handle(node, typ, data, tick)
        if typ in (m.T_MOVE, m.T_WEALTH):
            return self._handle_life(node, typ, data, tick)
        if typ == m.T_IDEA:
            acc = self._own(node, data["account"])
            res = self.ideas.review(acc, data, tick)
            verdict = "angenommen" if res.accepted else "abgelehnt"
            self.logs.add(node.id, f"Idee „{str(data.get('title', ''))[:120]}“ {verdict}: {res.reason}",
                          agent=data.get("agent"), tick=tick)
            return {"ok": res.accepted, "accepted": res.accepted, "reason": res.reason,
                    "cost": res.cost, "effect": res.effect}
        if typ == m.T_PATENT:
            return self._handle_patent(node, data, tick)
        if typ == m.T_FOUND_FIRM:
            city = str(data["city"])
            if self.owners.get(city) != node.id:
                raise PermissionError(f"Knoten {node.id} darf nicht für {city} sprechen")
            if self.insolvency is None:
                return {"ok": False, "error": "Der Master kennt keine Insolvenz/Neugründung"}
            try:
                return self.insolvency.found_firm(city, data, tick)
            except InsolvencyError as e:
                return {"ok": False, "error": str(e)}
        return {"ok": False, "error": f"unbekannter Nachrichtentyp: {typ}"}

    def _forward_gossip(self, node: NodeInfo, data: dict[str, Any]) -> None:
        """Gerüchte einer Stadt an die anderen Städte weiterreichen (je Knoten eine Nachricht)."""
        src = str(data.get("from_city", ""))
        if self.owners.get(src) != node.id:
            raise PermissionError(f"Knoten {node.id} darf nicht für {src} sprechen")
        items = list(data.get("items", []))[:20]
        if not items:
            return
        for c in self.config.cities:
            if c.id != src and c.id in (data.get("to_city") or [c.id]):
                self.broker.publish(m.ch_reply(c.node), m.make_message(
                    m.T_GOSSIP, "master", {"to_city": c.id, "from_city": src, "items": items}, self.tick))
    def _handle_life(self, node: NodeInfo, typ: str, data: dict[str, Any], tick: int) -> dict[str, Any]:
        """Lebenslauf: Umzug zwischen Städten (Bürger-Übergabe) und Vermögensmeldung der Haushalte."""
        key = "from_city" if typ == m.T_MOVE else "city"
        city = next((c for c in self.config.cities if c.id == str(data.get(key, ""))), None)
        if city is None or self.owners.get(city.id) != node.id:
            raise PermissionError(f"Knoten {node.id} darf nicht für diese Stadt sprechen")
        if typ == m.T_WEALTH:
            self.ledger.sub_replace(city.households_account, list(data.get("rows", [])),
                                    int(data["parent_balance"]), tick)
            return {"ok": True}
        dest = next((c for c in self.config.cities if c.id == str(data.get("to_city", ""))), None)
        dnode = self.nodes.get(dest.node) if dest else None
        if dest is None or dest.id == city.id or dnode is None or not dnode.online(time.time()):
            return {"ok": False, "error": "Zielstadt hat keinen laufenden Stadt-PC"}
        amount = int(data.get("amount", 0))
        if amount < 0:
            raise ValueError("Betrag darf nicht negativ sein")
        if amount > 0:
            self.ledger.transfer(city.households_account, dest.households_account, amount,
                                 kind="migration", memo=f"Umzug nach {dest.name}", tick=tick)
        self.labor.quit(city.id, [int(p["id"]) for p in data.get("persons", [])])
        self.broker.publish(m.ch_reply(dest.node), m.make_message(
            m.T_MIGRANT, "master", {**data, "city": dest.id}, tick))
        self.logs.add(node.id, f"{len(data.get('persons', []))} Bürger ziehen von {city.name} nach {dest.name}",
                      tick=tick)
        return {"ok": True}

    def _handle_patent(self, node: NodeInfo, data: dict[str, Any], tick: int) -> dict[str, Any]:
        """Patentregister: file (anmelden), offer (Lizenz anbieten), license (Lizenz nehmen), status."""
        if self.patents is None:
            return {"ok": False, "error": "Der Master führt kein Patentregister"}
        acc = self._own(node, data["account"])
        action, product = str(data.get("action", "status")), str(data.get("product", ""))
        try:
            if action == "file":
                p = self.patents.file(acc, product, tick, int(data.get("fee", 0) or 0))
            elif action == "offer":
                p = self.patents.offer_license(acc, product, int(data["fee"]), tick)
            elif action == "license":
                p = self.patents.take_license(acc, product, tick)
            elif action == "status":
                cur = self.patents.get(product)
                return {"ok": True, "patent": cur.to_dict() if cur else None,
                        "blocked": self.patents.blocked(acc, product, tick)}
            else:
                return {"ok": False, "error": f"unbekannte Patent-Aktion: {action}"}
        except PatentError as e:
            return {"ok": False, "error": str(e)}
        self.logs.add(node.id, f"Patent {action}: {product}", tick=tick)
        return {"ok": True, "patent": p.to_dict()}

    # --- Steuerung vom Dashboard -----------------------------------------------
    def control_node(self, node_id: str, command: str, agent: str | None = None) -> None:
        if command not in ("pause", "resume", "reset"):
            raise ValueError(f"unbekannter Befehl: {command}")
        with self._lock:
            node = self.nodes.get(node_id)
            if node is None:
                raise KeyError(f"unbekannter Knoten: {node_id}")
            if agent is None and command in ("pause", "resume"):
                node.paused = command == "pause"
        self.broker.publish(m.ch_control(node_id), m.make_message(
            m.T_CONTROL, "master", {"command": command, "agent": agent}, self.tick))
        target = f"{node_id}/{agent}" if agent else node_id
        self.logs.add("master", f"Befehl '{command}' an {target}", tick=self.tick)

    def trigger_event(self, kind: str, params: dict[str, Any] | None = None,
                      duration: int | None = None) -> dict[str, Any]:
        with self._lock:
            ev = self.events.trigger(kind, self.tick, params, duration)
        self.broker.publish(m.CH_EVENT, m.make_message(
            m.T_EVENT, "master", {"action": "started", "event": ev.to_dict()}, self.tick))
        self.logs.add("master", f"Ereignis ausgelöst: {ev.title} (bis Tick {ev.end_tick})", tick=self.tick)
        return ev.to_dict()

    # --- Ansichten -------------------------------------------------------------
    def _firm_view(self, f, now: float) -> dict[str, Any]:
        node = self.nodes.get(f.node)
        ins = self.insolvency.view(f.id) if self.insolvency is not None else {}
        return {"id": f.id, "node": f.node, "workers": f.workers,
                **ins, **self._account_view(f.id, self.tick), "name": ins.get("legal_name") or f.name,
                "online": bool(node and node.online(now)), "paused": bool(node and node.paused),
                "frozen": f.node in self.frozen_nodes(now),
                "agents": node.agents if node else [], "status": node.status if node else {}}

    def _city_view(self, c, now: float) -> dict[str, Any]:
        node = self.nodes.get(c.node)
        hh = c.households_account
        return {"id": c.id, "name": c.name, "node": c.node, "citizens": c.citizens,
                "treasury": self.ledger.balance(c.id),
                "households": {"account": hh, "balance": self.ledger.balance(hh),
                               "holdings": self.ledger.holdings(hh)},
                "online": bool(node and node.online(now)), "paused": bool(node and node.paused),
                "frozen": c.node in self.frozen_nodes(now),
                "status": self._city_status(node, c.id)}

    @staticmethod
    def _city_status(node: NodeInfo | None, city_id: str) -> dict[str, Any]:
        """Ein Stadt-Knoten kann mehrere Städte betreuen und meldet sie unter status.cities.<id>."""
        status = node.status if node else {}
        mine = (status.get("cities") or {}).get(city_id)
        return {**{k: v for k, v in status.items() if k != "cities"}, **mine} if mine else status

    def console(self, node_id: str) -> list[dict[str, Any]]:
        with self._lock:
            node = self.nodes.get(node_id)
            return [dict(e) for e in node.console.values()] if node else []

    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            frozen = self.frozen_nodes(now)
            system = [{"id": a["id"], "name": a["name"], "balance": a["balance"]}
                      for a in self.ledger.accounts("system")]
            circulation = sum(a["balance"] for a in self.ledger.accounts() if a["kind"] != "system")
            return {
                "name": self.config.name,
                "currency": self.config.currency,
                "tick": self.tick,
                "sim_time": self.sim_time(),
                "running": self.running,
                "phase": self.phase,
                "ticks_per_second": self.ticks_per_second,
                "minutes_per_world_hour": self.minutes_per_world_hour,
                "think": {"minutes_per_world_hour": self.minutes_per_world_hour, "model": self.config.model,
                          "budget_per_hour": self.config.think_budget_per_hour,
                          "max_citizens": {r["id"]: self.recommended_max_citizens(r["hardware"])
                                           for r in self.registry.all()}},
                "minutes_per_tick": self.config.minutes_per_tick,
                "firms": [self._firm_view(f, now) for f in self.config.firms],
                "cities": [self._city_view(c, now) for c in self.config.cities],
                "labor": self.labor.summary(),
                "bank": self.bank.summary(),
                "machines": self.machine_list(now),
                "free_slots": [n for n, _ in self.slots() if n not in self.assignments().values()],
                "checkpoint": {"last_tick": self.last_checkpoint["tick"], "last_time": self.last_checkpoint["time"],
                               "interval_minutes": self.config.checkpoint_minutes,
                               "pending": self._barrier.pending if self._barrier else []},
                "warnings": self.warnings.list(),
                "saves": self.saves.list(),
                "money": {"system": system, "circulation": circulation,
                          "total": self.ledger.total_money(), "problems": self.invariant_problems},
                "market": self.market.snapshot(),
                "events": {
                    "active": [e.to_dict() for e in self.events.active(self.tick)],
                    "recent": [e.to_dict() for e in list(self.events.history)[-10:]][::-1],
                    "types": [{"id": t.id, "title": t.title, "description": t.description,
                               "duration": t.duration} for t in self.config.event_types.values()],
                    "demand_factors": self.events.demand_factors(self.tick, list(self.config.goods)),
                },
                "nodes": [n.to_dict(now, n.id in frozen) for n in self.nodes.values()],
                "ideas": list(self.ideas.recent)[-20:][::-1],
                **self._catalog_snapshot(),
            }

    def _catalog_snapshot(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.catalog is not None:
            out["catalog"] = {**self.catalog.summary(),
                              "competition": self.catalog.competition(self.production, self.market.prices())}
        if self.patents is not None:
            out["patents"] = self.patents.summary()
        if self.insolvency is not None:
            out["insolvency"] = self.insolvency.summary()
        return out

    def view(self, kind: str, entity_id: str) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            base = {"name": self.config.name, "currency": self.config.currency, "tick": self.tick,
                    "sim_time": self.sim_time(), "running": self.running,
                    "events": [e.to_dict() for e in self.events.active(self.tick)],
                    "prices": self.market.prices(),
                    "goods": {g.id: {"name": g.name, "unit": g.unit} for g in self.config.goods.values()}}
            if kind == "firm":
                f = next((f for f in self.config.firms if f.id == entity_id), None)
                if f is None:
                    raise KeyError(entity_id)
                entity, node_id = self._firm_view(f, now), f.node
            elif kind == "city":
                c = next((c for c in self.config.cities if c.id == entity_id), None)
                if c is None:
                    raise KeyError(entity_id)
                entity, node_id = self._city_view(c, now), c.node
            else:
                raise KeyError(kind)
        extra: dict[str, Any] = {"history": self.history.series(entity_id),
                                 "minutes_per_tick": self.config.minutes_per_tick,
                                 "market": self.market.snapshot(with_history=False)}
        if kind == "firm":
            extra["products"] = self.history.products(self, entity_id)
        return {**base, **extra, "kind": kind, "entity": entity,
                "logs": self.logs.since(0, node=node_id, limit=30)}
