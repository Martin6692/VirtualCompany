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

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from virtualcompany.common import messages as m
from virtualcompany.common.config import Config
from virtualcompany.master.broker import Broker
from virtualcompany.master.events import EventManager
from virtualcompany.master.ideas import IdeaReviewer
from virtualcompany.master.ledger import SYSTEM_BANK, SYSTEM_STATE, Ledger, LedgerError
from virtualcompany.master.logs import LogBuffer
from virtualcompany.master.market import ClearingResult, Market, OrderRejected
from virtualcompany.master.production import Production, ProductionError

log = logging.getLogger(__name__)

NODE_TIMEOUT = 30.0          # Sekunden ohne Nachricht -> offline
INVARIANT_EVERY = 24         # Ticks zwischen zwei Ledger-Prüfungen
MIN_TPS, MAX_TPS = 0.05, 50.0

EXPECTED_ERRORS = (LedgerError, OrderRejected, ProductionError, PermissionError,
                   ValueError, KeyError, TypeError)


@dataclass
class NodeInfo:
    id: str
    role: str = "?"
    last_seen: float = 0.0
    paused: bool = False
    agents: list[str] = field(default_factory=list)
    status: dict[str, Any] = field(default_factory=dict)

    def online(self, now: float) -> bool:
        return now - self.last_seen < NODE_TIMEOUT

    def to_dict(self, now: float) -> dict[str, Any]:
        return {"id": self.id, "role": self.role, "online": self.online(now), "paused": self.paused,
                "last_seen": round(now - self.last_seen, 1) if self.last_seen else None,
                "agents": self.agents, "status": self.status}


class World:
    def __init__(self, config: Config, ledger: Ledger, broker: Broker, market: Market,
                 production: Production, ideas: IdeaReviewer, events: EventManager, logs: LogBuffer):
        self.config = config
        self.ledger = ledger
        self.broker = broker
        self.market = market
        self.production = production
        self.ideas = ideas
        self.events = events
        self.logs = logs

        self.tick = int(ledger.get_meta("tick", "0") or 0)
        self.running = False
        self.ticks_per_second = config.ticks_per_second
        self.invariant_problems: list[str] = []

        self.owners: dict[str, str] = {}       # Konto -> Knoten
        self.nodes: dict[str, NodeInfo] = {}
        for f in config.firms:
            self.owners[f.id] = f.node
            self.nodes[f.node] = NodeInfo(f.node, role="firm")
        for c in config.cities:
            self.owners[c.id] = c.node
            self.owners[c.households_account] = c.node
            self.nodes.setdefault(c.node, NodeInfo(c.node, role="city"))

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- Einrichtung -----------------------------------------------------------
    def setup(self) -> None:
        """Konten anlegen (nur beim ersten Start mit Startkapital) und Inbox abonnieren."""
        with self._lock:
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
            self.invariant_problems = led.check_invariants()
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

    def start(self) -> None:
        self.running = True
        self.logs.add("master", "Welt läuft", tick=self.tick)

    def pause(self) -> None:
        self.running = False
        self.logs.add("master", "Welt pausiert", tick=self.tick)

    def set_speed(self, ticks_per_second: float) -> float:
        tps = max(MIN_TPS, min(MAX_TPS, float(ticks_per_second)))
        self.ticks_per_second = tps
        return tps

    def step(self) -> int:
        with self._lock:
            self.tick += 1
            tick = self.tick
            result = self.market.clear(tick)
            ended = self.events.expire(tick)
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
        self._notify_clearing(result, tick)
        self.broker.publish(m.CH_TICK, m.make_message(m.T_TICK, "master", tick_data, tick))
        self._publish_accounts(tick)
        return tick

    def _tick_payload(self, tick: int) -> dict[str, Any]:
        market = self.market.snapshot(with_history=False)
        return {
            "tick": tick,
            "sim_time": self.sim_time(tick),
            "minutes_per_tick": self.config.minutes_per_tick,
            "running": self.running,
            "ticks_per_second": self.ticks_per_second,
            "market": {g["id"]: {k: g[k] for k in ("last_price", "volume", "best_bid", "best_ask")}
                       for g in market},
            "events": [e.to_dict() for e in self.events.active(tick)],
            "demand_factors": self.events.demand_factors(tick, list(self.config.goods)),
        }

    def _notify_clearing(self, result: ClearingResult, tick: int) -> None:
        if result.trades:
            self.broker.publish(m.CH_TRADES, m.make_message(
                m.T_TRADES, "master", {"trades": [t.to_dict() for t in result.trades]}, tick))
        for t in result.trades:
            for account, side, oid in ((t.buyer, "buy", t.buy_order), (t.seller, "sell", t.sell_order)):
                node = self.owners.get(account)
                if node:
                    self.broker.publish(m.ch_reply(node), m.make_message(
                        m.T_FILL, "master", {**t.to_dict(), "account": account, "side": side, "order_id": oid},
                        tick))
        for order, reason in [(o, r) for o, r in result.dropped] + [(o, "expired") for o in result.expired]:
            node = self.owners.get(order.account)
            if node:
                self.broker.publish(m.ch_reply(node), m.make_message(
                    m.T_ORDER_CLOSED, "master", {"order": order.to_dict(), "reason": reason}, tick))

    def _account_view(self, account: str, tick: int) -> dict[str, Any]:
        acc = self.ledger.account(account)
        view = {"name": acc["name"], "kind": acc["kind"], "balance": acc["balance"],
                "holdings": self.ledger.holdings(account),
                "open_orders": [o.to_dict() for o in self.market.open_orders(account)]}
        if self.production.is_registered(account):
            view.update({"labor_capacity": self.production.capacity(account),
                         "labor_left": self.production.labor_left(account, tick),
                         "recipes": self.production.allowed(account)})
        return view

    def _publish_accounts(self, tick: int) -> None:
        by_node: dict[str, list[str]] = {}
        for account, node in self.owners.items():
            by_node.setdefault(node, []).append(account)
        for node, accounts in by_node.items():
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
        next_at = time.monotonic()
        while not self._stop.is_set():
            if not self.running:
                self._stop.wait(0.1)
                next_at = time.monotonic()
                continue
            try:
                self.step()
            except Exception:
                log.exception("Fehler im Welttakt")
                self.logs.add("master", "Fehler im Welttakt – Welt angehalten (Details im Server-Log)",
                              level="error", tick=self.tick)
                self.running = False
            next_at += 1.0 / self.ticks_per_second
            delay = next_at - time.monotonic()
            if delay < 0:
                next_at = time.monotonic()
                delay = 0
            self._stop.wait(delay)

    # --- Anfragen der Knoten ---------------------------------------------------
    def _own(self, node: NodeInfo, account: Any) -> str:
        account = str(account)
        if self.owners.get(account) != node.id:
            raise PermissionError(f"Knoten {node.id} darf nicht über Konto {account} verfügen")
        return account

    def _on_message(self, channel: str, msg: dict[str, Any]) -> None:
        sender, typ, data = msg["sender"], msg["type"], msg.get("data") or {}
        if sender == "master":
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
        if result is not None:
            self.broker.publish(m.ch_reply(sender), m.make_message(
                m.T_RESULT, "master", {"request_type": typ, **result}, tick, reply_to=msg.get("id")))

    def handle(self, node: NodeInfo, typ: str, data: dict[str, Any]) -> dict[str, Any] | None:
        tick = self.tick
        if typ == m.T_HELLO:
            node.role = str(data.get("role", node.role))
            node.agents = [str(a) for a in data.get("agents", [])][:50]
            self.logs.add(node.id, "angemeldet", tick=tick)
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
            tx = self.ledger.transfer(src, dst, int(data["amount"]), kind="transfer",
                                      memo=str(data.get("memo", ""))[:200], tick=tick)
            return {"ok": True, "transaction": tx}
        if typ == m.T_IDEA:
            acc = self._own(node, data["account"])
            res = self.ideas.review(acc, data, tick)
            verdict = "angenommen" if res.accepted else "abgelehnt"
            self.logs.add(node.id, f"Idee „{str(data.get('title', ''))[:120]}“ {verdict}: {res.reason}",
                          agent=data.get("agent"), tick=tick)
            return {"ok": res.accepted, "accepted": res.accepted, "reason": res.reason,
                    "cost": res.cost, "effect": res.effect}
        return {"ok": False, "error": f"unbekannter Nachrichtentyp: {typ}"}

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
        return {"id": f.id, "name": f.name, "node": f.node, "workers": f.workers,
                **self._account_view(f.id, self.tick),
                "online": bool(node and node.online(now)), "paused": bool(node and node.paused),
                "agents": node.agents if node else [], "status": node.status if node else {}}

    def _city_view(self, c, now: float) -> dict[str, Any]:
        node = self.nodes.get(c.node)
        hh = c.households_account
        return {"id": c.id, "name": c.name, "node": c.node, "citizens": c.citizens,
                "treasury": self.ledger.balance(c.id),
                "households": {"account": hh, "balance": self.ledger.balance(hh),
                               "holdings": self.ledger.holdings(hh)},
                "online": bool(node and node.online(now)), "paused": bool(node and node.paused),
                "status": self._city_status(node, c.id)}

    @staticmethod
    def _city_status(node: NodeInfo | None, city_id: str) -> dict[str, Any]:
        """Ein Stadt-Knoten kann mehrere Städte betreuen und meldet sie unter status.cities.<id>."""
        status = node.status if node else {}
        mine = (status.get("cities") or {}).get(city_id)
        return {**{k: v for k, v in status.items() if k != "cities"}, **mine} if mine else status

    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            system = [{"id": a["id"], "name": a["name"], "balance": a["balance"]}
                      for a in self.ledger.accounts("system")]
            circulation = sum(a["balance"] for a in self.ledger.accounts() if a["kind"] != "system")
            return {
                "name": self.config.name,
                "currency": self.config.currency,
                "tick": self.tick,
                "sim_time": self.sim_time(),
                "running": self.running,
                "ticks_per_second": self.ticks_per_second,
                "firms": [self._firm_view(f, now) for f in self.config.firms],
                "cities": [self._city_view(c, now) for c in self.config.cities],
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
                "nodes": [n.to_dict(now) for n in self.nodes.values()],
                "ideas": list(self.ideas.recent)[-20:][::-1],
            }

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
        return {**base, "kind": kind, "entity": entity, "logs": self.logs.since(0, node=node_id, limit=30)}
