"""Gemeinsame Basis für alle Knoten (Firmen, Stadt-PC).

Kümmert sich um das Nachrichtenhandwerk: anmelden, Ticks und Kontostände
empfangen, Antworten den Anfragen zuordnen, Steuerbefehle (pause/resume/reset).
Die fachliche Logik steckt in den Unterklassen (virtualcompany.city, virtualcompany.firm).

Alle Handler laufen unter einem Sperrobjekt, weil Redis Nachrichten aus einem
eigenen Thread liefert.
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable

from virtualcompany.common import messages as m
from virtualcompany.common.config import Config
from virtualcompany.common.persona import Chatter, Persona, answer
from virtualcompany.common.thinkrunner import Thinker
from virtualcompany.master.broker import Broker

log = logging.getLogger(__name__)

ResultCallback = Callable[[dict[str, Any]], None]
MAX_PENDING = 2000


def eur(cents: int) -> str:
    """1234567 -> '12.345,67 €'"""
    return f"{cents / 100:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


class NodeBase:
    role = "?"

    def __init__(self, broker: Broker, node_id: str, config: Config, llm: Chatter | None = None,
                 bench: dict[str, Any] | None = None, background_thinking: bool = True):
        self.llm = llm
        if llm is not None and hasattr(llm, "observer"):
            llm.observer = self._console           # Live-Mitschrift für die Anzeige am Client
        # Denk-Planer (common/thinkbudget.py, docs/07): Modellaufrufe im Hintergrund-Thread, nie im Tick.
        # Budget aus config.think_budget_per_hour oder der Messung dieses PCs (bench: tokens_per_s).
        self.thinker = Thinker(llm_available=llm is not None, background=background_thinking,
                               tokens_per_s=(bench or {}).get("tokens_per_s"),
                               minutes_per_world_hour=config.minutes_per_world_hour,
                               fixed_budget=config.think_budget_per_hour)
        self.answer_async = True          # Antworten im Hintergrund (Tests schalten das ab)
        self._answers: ThreadPoolExecutor | None = None
        self._history: dict[str, deque[tuple[str, str]]] = defaultdict(lambda: deque(maxlen=6))
        self.broker = broker
        self.node = node_id
        self.config = config
        self.tick = 0
        self.sim_time: datetime = config.start_time
        self.prices: dict[str, int] = {}
        self.market: dict[str, dict[str, Any]] = {}
        self.demand: dict[str, float] = {}
        self.demand_by_city: dict[str, dict[str, float]] = {}   # regionale Ereignisse: Nachfrage je Stadt
        self.events: list[dict[str, Any]] = []
        self.paused = False
        self.lock = threading.RLock()
        self._pending: dict[str, ResultCallback] = {}
        self._started = False

    # --- Start -----------------------------------------------------------------
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self.broker.subscribe(m.CH_TICK, self._dispatch_tick)
        self.broker.subscribe(m.ch_control(self.node), self._dispatch_control)
        self.broker.subscribe(m.ch_reply(self.node), self._dispatch_reply)
        self.send(m.T_HELLO, {"role": self.role, "agents": self.agent_names(), "stateful": True})

    def agent_names(self) -> list[str]:
        return []

    # --- Senden ----------------------------------------------------------------
    def send(self, typ: str, data: dict[str, Any], on_result: ResultCallback | None = None) -> str:
        msg = m.make_message(typ, self.node, data, self.tick)
        if on_result is not None:
            # vor dem Senden eintragen: mit dem Speicher-Bus kommt die Antwort sofort
            if len(self._pending) >= MAX_PENDING:
                self._pending.pop(next(iter(self._pending)))
            self._pending[msg["id"]] = on_result
        self.broker.publish(m.CH_INBOX, msg)
        return msg["id"]

    def log(self, text: str, agent: str | None = None, level: str = "info") -> None:
        self.send(m.T_LOG, {"text": text, "agent": agent, "level": level})

    def _console(self, event: dict[str, Any]) -> None:
        self.send(m.T_CONSOLE, event)

    # --- Empfangen -------------------------------------------------------------
    def _dispatch_tick(self, _ch: str, msg: dict[str, Any]) -> None:
        with self.lock:
            d = msg["data"]
            self.tick = int(d["tick"])
            try:
                self.sim_time = datetime.fromisoformat(d["sim_time"])
            except (KeyError, ValueError):
                pass
            self.market = d.get("market", {})
            self.prices = {g: v["last_price"] for g, v in self.market.items()}
            self.demand = d.get("demand_factors", {})
            self.demand_by_city = d.get("demand_by_city", {})
            self.events = d.get("events", [])
            self.thinker.set_speed(d.get("minutes_per_world_hour", self.thinker.minutes_per_world_hour))
            self.thinker.begin_hour(self.tick * max(1, self.config.minutes_per_tick) // 60)
            self.on_tick(d)
            if not self.paused:
                self.think_step()

    def _dispatch_control(self, _ch: str, msg: dict[str, Any]) -> None:
        with self.lock:
            cmd = msg["data"].get("command")
            agent = msg["data"].get("agent")
            if agent:
                self.on_agent_control(str(agent), cmd)
            elif cmd == "pause":
                self.paused = True
            elif cmd == "resume":
                self.paused = False
            elif cmd == "reset":
                self.on_reset()
            self.log(f"Befehl erhalten: {cmd}" + (f" für {agent}" if agent else ""))

    def _dispatch_reply(self, _ch: str, msg: dict[str, Any]) -> None:
        with self.lock:
            typ, data = msg["type"], msg["data"]
            if typ == m.T_RESULT:
                cb = self._pending.pop(msg.get("reply_to") or "", None)
                if cb is not None:
                    cb(data)
            elif typ == m.T_ACCOUNTS:
                if not self.paused:
                    self.on_accounts(data["accounts"])
            elif typ == m.T_FILL:
                self.on_fill(data)
            elif typ == m.T_ORDER_CLOSED:
                self.on_order_closed(data["order"], data["reason"])
            elif typ == m.T_PAYROLL:
                self.on_payroll(data)
            elif typ == m.T_CREDIT_RESULT:
                self.on_credit_result(data)
            elif typ == m.T_ASK:
                self.on_ask(data)
            elif typ == m.T_GOSSIP:
                self.on_gossip(data)
            elif typ == m.T_MIGRANT:
                self.on_migrants(data)
            elif typ == m.T_CATALOG:
                self.on_catalog(data)
            elif typ == m.T_VACANCY:
                self.on_vacancy(data)
            elif typ == m.T_FOUNDED:
                self.on_founded(data)
            elif typ == m.T_INSOLVENT:
                self.on_insolvent(data)

            elif typ == m.T_CHECKPOINT:
                self.on_checkpoint(data)
            elif typ == m.T_RESTORE:
                self.on_restore(data)

    def think_step(self) -> None:
        """Denk-Planer bedienen: fertige Modellantworten und Regel-Rückfälle übernehmen."""
        try:
            self.thinker.step()
            self.on_thought()
        except Exception:
            log.exception("Denk-Planer fehlgeschlagen")

    # --- Stichtag: Stand zum Master und vom Master ----------------------------
    def to_state(self) -> dict[str, Any]:
        """Der ganze Zustand dieses Knotens als JSON-fähiges Wörterbuch (Unterklassen überschreiben)."""
        return {}

    def load_state(self, state: dict[str, Any]) -> None:
        """Einen mit to_state() gesicherten Zustand übernehmen (Unterklassen überschreiben)."""

    def on_checkpoint(self, data: dict[str, Any]) -> None:
        """Der Master nennt einen Stichtag: genau diesen Stand zurückschicken. Die Nachricht kommt auf
        demselben Kanal wie die Kontenmeldung des Ticks und damit nach allem, was dazu gehört."""
        self.send(m.T_STATE, {"checkpoint": data.get("checkpoint"), "tick": data.get("tick"),
                              "node_tick": self.tick, "state": self.to_state()})

    def on_restore(self, data: dict[str, Any]) -> None:
        """Der Master gibt einen Stand vor (Savegame geladen, Master neu gestartet)."""
        state = data.get("state")
        if state:
            self.load_state(state)
            self.log(f"Stand vom Master geladen (Tick {data.get('tick')})")
        else:
            self.on_reset()

    # --- Gespräche mit Personen ------------------------------------------------
    def persona(self, agent: str) -> Persona | None:
        """Unterklassen liefern zu einer Kennung den aktuellen Zustand einer Person."""
        return None

    def on_ask(self, data: dict[str, Any]) -> None:
        agent, ask_id = str(data.get("agent", "")), str(data.get("ask_id", ""))
        question = str(data.get("question", ""))
        p = self.persona(agent)
        if p is None:
            self.send(m.T_ANSWER, {"ask_id": ask_id, "agent": agent, "ok": False, "source": "system",
                                   "text": f"Hier gibt es niemanden mit der Kennung '{agent}'."})
            return
        history = list(self._history[agent])
        clock = self.sim_time.strftime("%A, %H:%M Uhr")
        if not self.answer_async:
            self._reply(p, question, history, clock, ask_id)
            return
        if self._answers is None:
            self._answers = ThreadPoolExecutor(max_workers=2, thread_name_prefix=f"gespraech-{self.node}")
        self._answers.submit(self._reply, p, question, history, clock, ask_id)

    def _reply(self, p: Persona, question: str, history: list, clock: str, ask_id: str) -> None:
        text, source = answer(p, question, history, clock, self.llm)
        with self.lock:
            self._history[p.agent].append((question, text))
            self.send(m.T_ANSWER, {"ask_id": ask_id, "agent": p.agent, "ok": True, "source": source,
                                   "text": text, "activity": p.activity})

    def on_catalog(self, data: dict[str, Any]) -> None:
        """Neue Güter und Rezepte aus dem Katalog des Masters in die eigene Konfiguration übernehmen."""
        from virtualcompany.common.config import Good, Recipe
        for g in data.get("goods", []):
            self.config.goods.setdefault(g["id"], Good(g["id"], g["name"], g["unit"], int(g["base_price"]),
                                                       g.get("need")))
        for r in data.get("recipes", []):
            self.config.recipes.setdefault(r["id"], Recipe(r["id"], r["name"], r["product"], int(r["output"]),
                                                           int(r["labor"]), dict(r["inputs"]),
                                                           int(r.get("unlock_cost", 0))))

    # --- Hooks für Unterklassen ------------------------------------------------
    def on_vacancy(self, data: dict[str, Any]) -> None: ...
    def on_founded(self, data: dict[str, Any]) -> None: ...
    def on_insolvent(self, data: dict[str, Any]) -> None: ...
    def on_tick(self, data: dict[str, Any]) -> None: ...
    def on_thought(self) -> None: ...
    def on_accounts(self, accounts: dict[str, dict[str, Any]]) -> None: ...
    def on_fill(self, fill: dict[str, Any]) -> None: ...
    def on_order_closed(self, order: dict[str, Any], reason: str) -> None: ...
    def on_payroll(self, data: dict[str, Any]) -> None: ...
    def on_gossip(self, data: dict[str, Any]) -> None: ...
    def on_credit_result(self, data: dict[str, Any]) -> None: ...
    def on_migrants(self, data: dict[str, Any]) -> None: ...
    def on_reset(self) -> None: ...
    def on_agent_control(self, agent: str, command: str | None) -> None: ...
    def stop(self) -> None:
        self.thinker.stop()
