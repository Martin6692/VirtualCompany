"""Schlanker Verlaufspuffer für die Kiosk-Ansichten (Diagramme).

Pro Firma und Stadt werden die letzten Ticks im Speicher gehalten: Kontostand, Umsatz,
Absatz und Marktpreis je Produkt. Der Puffer ist nur zum Anzeigen da, nicht Teil des
Spielstands: nach einem Neustart füllt er sich neu.
"""

from __future__ import annotations

import threading
from collections import deque
from typing import Any

DEFAULT_LENGTH = 288      # 12 Weltage bei 1 Tick = 1 Stunde


class History:
    def __init__(self, length: int = DEFAULT_LENGTH):
        self.length = length
        self._points: dict[str, deque[dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def _buf(self, entity_id: str) -> deque[dict[str, Any]]:
        return self._points.setdefault(entity_id, deque(maxlen=self.length))

    def record(self, world: Any, tick: int, trades: list[Any]) -> None:
        """Einen Messpunkt je Firma und Stadt festhalten (nach dem Marktdurchlauf eines Ticks)."""
        prices = world.market.prices()
        sold: dict[str, dict[str, int]] = {}
        earned: dict[str, int] = {}
        for t in trades:
            by_good = sold.setdefault(t.seller, {})
            by_good[t.good] = by_good.get(t.good, 0) + t.qty
            earned[t.seller] = earned.get(t.seller, 0) + t.qty * t.price
        with self._lock:
            for f in world.config.firms:
                goods = self.products(world, f.id)
                self._buf(f.id).append({
                    "tick": tick, "balance": world.ledger.balance(f.id),
                    "revenue": earned.get(f.id, 0),
                    "sales": {g: sold.get(f.id, {}).get(g, 0) for g in goods},
                    "prices": {g: prices.get(g, 0) for g in goods}})
            for c in world.config.cities:
                self._buf(c.id).append({
                    "tick": tick, "balance": world.ledger.balance(c.households_account),
                    "treasury": world.ledger.balance(c.id)})

    @staticmethod
    def products(world: Any, firm_id: str) -> list[str]:
        """Güter, die eine Firma herstellen darf (wächst, wenn der Chef neue Rezepte freischaltet)."""
        recipes = world.production.allowed(firm_id) if world.production.is_registered(firm_id) else []
        out: list[str] = []
        for rid in recipes:
            r = world.config.recipes.get(rid)
            if r and r.product not in out:
                out.append(r.product)
        return out

    def series(self, entity_id: str) -> dict[str, Any]:
        """Spaltenweise Zeitreihen: {"ticks": [...], "balance": [...], "sales": {gut: [...]}, ...}."""
        with self._lock:
            pts = list(self._points.get(entity_id, ()))
        out: dict[str, Any] = {"ticks": [p["tick"] for p in pts]}
        for key in ("balance", "revenue", "treasury"):
            if any(key in p for p in pts):
                out[key] = [p.get(key, 0) for p in pts]
        for key in ("sales", "prices"):
            goods = sorted({g for p in pts for g in p.get(key, {})})
            if goods:
                out[key] = {g: [p.get(key, {}).get(g) for p in pts] for g in goods}
        return out
