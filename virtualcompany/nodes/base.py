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
from datetime import datetime
from typing import Any, Callable

from virtualcompany.common import messages as m
from virtualcompany.common.config import Config
from virtualcompany.master.broker import Broker

log = logging.getLogger(__name__)

ResultCallback = Callable[[dict[str, Any]], None]
MAX_PENDING = 2000


def eur(cents: int) -> str:
    """1234567 -> '12.345,67 €'"""
    return f"{cents / 100:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


class NodeBase:
    role = "?"

    def __init__(self, broker: Broker, node_id: str, config: Config):
        self.broker = broker
        self.node = node_id
        self.config = config
        self.tick = 0
        self.sim_time: datetime = config.start_time
        self.prices: dict[str, int] = {}
        self.market: dict[str, dict[str, Any]] = {}
        self.demand: dict[str, float] = {}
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
        self.send(m.T_HELLO, {"role": self.role, "agents": self.agent_names()})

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
            self.events = d.get("events", [])
            self.on_tick(d)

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

    # --- Hooks für Unterklassen ------------------------------------------------
    def on_tick(self, data: dict[str, Any]) -> None: ...
    def on_accounts(self, accounts: dict[str, dict[str, Any]]) -> None: ...
    def on_fill(self, fill: dict[str, Any]) -> None: ...
    def on_order_closed(self, order: dict[str, Any], reason: str) -> None: ...
    def on_reset(self) -> None: ...
    def on_agent_control(self, agent: str, command: str | None) -> None: ...
    def stop(self) -> None: ...
