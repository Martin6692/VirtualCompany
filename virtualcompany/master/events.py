"""Ereignisse, die der Master auslöst (Krise, Aufschwung, Staatsauftrag ...).

Wirkungen (params.effect):
- demand:      Nachfrage-Faktor für ein Gut oder alle Güter. Die Städte lesen
               die Faktoren aus der Tick-Nachricht und passen ihr Kaufverhalten an.
- state_order: Der Staat stellt sofort eine Kauforder (Geld aus dem Staatskonto,
               eine der definierten Geldquellen).
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from virtualcompany.common.config import EventType
from virtualcompany.master.market import BUY, Market


@dataclass
class Event:
    id: int
    kind: str
    title: str
    description: str
    params: dict[str, Any]
    start_tick: int
    end_tick: int
    notes: list[str] = field(default_factory=list)

    def active(self, tick: int) -> bool:
        return self.start_tick <= tick < self.end_tick

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "title": self.title, "description": self.description,
                "params": self.params, "start_tick": self.start_tick, "end_tick": self.end_tick,
                "notes": self.notes}


class EventManager:
    def __init__(self, types: dict[str, EventType], market: Market, state_account: str):
        self.types = types
        self.market = market
        self.state_account = state_account
        self._active: list[Event] = []
        self.history: deque[Event] = deque(maxlen=100)
        self._next_id = 1
        self._lock = threading.RLock()

    def reset(self) -> None:
        """Laufende Ereignisse vergessen (nach dem Laden eines Savegames)."""
        with self._lock:
            self._active = []

    def trigger(self, kind: str, tick: int, params: dict[str, Any] | None = None,
                duration: int | None = None) -> Event:
        et = self.types.get(kind)
        if et is None:
            raise ValueError(f"unbekannter Ereignistyp: {kind}")
        merged = {**et.params, **(params or {})}
        dur = int(duration if duration is not None else et.duration)
        if dur <= 0:
            raise ValueError("duration muss > 0 sein")
        with self._lock:
            ev = Event(self._next_id, kind, et.title, et.description, merged, tick, tick + dur)
            self._next_id += 1
            if merged.get("effect") == "state_order":
                order = self.market.submit(self.state_account, str(merged["good"]), BUY,
                                           int(merged["qty"]), int(merged["limit"]), tick, ttl=dur)
                ev.notes.append(f"Staatsorder #{order.id}: {order.qty} {order.good} zu max. {order.limit}")
            self._active.append(ev)
            self.history.append(ev)
            return ev

    def active(self, tick: int) -> list[Event]:
        with self._lock:
            return [e for e in self._active if e.active(tick)]

    def expire(self, tick: int) -> list[Event]:
        """Abgelaufene Ereignisse entfernen und zurückgeben."""
        with self._lock:
            ended = [e for e in self._active if tick >= e.end_tick]
            self._active = [e for e in self._active if tick < e.end_tick]
            return ended

    def register_type(self, et: EventType) -> None:
        """Weiteren Ereignistyp bekannt machen (ohne bestehende zu überschreiben)."""
        self.types.setdefault(et.id, et)

    def mood(self, tick: int) -> int:
        """Stimmung: Summe der `mood`-Werte aller aktiven Ereignisse (0 = neutral)."""
        return int(sum(float(e.params.get("mood", 0)) for e in self.active(tick)))

    def demand_factors(self, tick: int, goods: list[str]) -> dict[str, float]:
        factors = {g: 1.0 for g in goods}
        for ev in self.active(tick):
            if ev.params.get("effect") != "demand":
                continue
            target = ev.params.get("good")
            f = float(ev.params.get("factor", 1.0))
            for g in factors:
                if target in (None, g):
                    factors[g] *= f
        return {g: round(f, 4) for g, f in factors.items()}
