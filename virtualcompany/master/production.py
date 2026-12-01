"""Produktion: Güter entstehen nur über Rezepte, geprüft vom Master.

Jede Firma hat
- eine Arbeitskapazität pro Tick (labor_per_tick, durch Investitionen erhöhbar),
- eine Liste freigeschalteter Rezepte (durch Ideen erweiterbar).

Der Zustand wird im Ledger (meta) gespeichert und übersteht Neustarts.
"""

from __future__ import annotations

import json
import threading

from virtualcompany.common.config import Recipe
from virtualcompany.master.ledger import InsufficientGoods, Ledger


class ProductionError(Exception):
    """Produktion abgelehnt (Begründung im Text)."""


class Production:
    def __init__(self, ledger: Ledger, recipes: dict[str, Recipe]):
        self.ledger = ledger
        self.recipes = recipes
        self._capacity: dict[str, int] = {}
        self._allowed: dict[str, set[str]] = {}
        self._used: dict[str, tuple[int, int]] = {}  # Konto -> (tick, verbrauchte Arbeit)
        self._lock = threading.RLock()

    def _meta_key(self, account: str) -> str:
        return f"production:{account}"

    def _save(self, account: str) -> None:
        self.ledger.set_meta(self._meta_key(account), json.dumps({
            "capacity": self._capacity[account],
            "recipes": sorted(self._allowed[account]),
        }))

    def register(self, account: str, labor_per_tick: int, recipes: tuple[str, ...] | list[str]) -> None:
        """Firma anmelden. Gespeicherter Zustand hat Vorrang vor der Konfiguration."""
        with self._lock:
            raw = self.ledger.get_meta(self._meta_key(account))
            if raw:
                data = json.loads(raw)
                self._capacity[account] = int(data["capacity"])
                self._allowed[account] = {r for r in data["recipes"] if r in self.recipes}
            else:
                self._capacity[account] = int(labor_per_tick)
                self._allowed[account] = {r for r in recipes if r in self.recipes}
                self._save(account)

    def is_registered(self, account: str) -> bool:
        return account in self._capacity

    def capacity(self, account: str) -> int:
        return self._capacity.get(account, 0)

    def allowed(self, account: str) -> list[str]:
        return sorted(self._allowed.get(account, set()))

    def labor_left(self, account: str, tick: int) -> int:
        used_tick, used = self._used.get(account, (tick, 0))
        if used_tick != tick:
            used = 0
        return max(0, self.capacity(account) - used)

    def add_capacity(self, account: str, labor: int) -> None:
        with self._lock:
            self._capacity[account] = self.capacity(account) + int(labor)
            self._save(account)

    def unlock(self, account: str, recipe_id: str) -> None:
        with self._lock:
            if recipe_id not in self.recipes:
                raise ProductionError(f"unbekanntes Rezept: {recipe_id}")
            self._allowed.setdefault(account, set()).add(recipe_id)
            self._save(account)

    def produce(self, account: str, recipe_id: str, runs: int, tick: int) -> dict[str, int]:
        if not self.is_registered(account):
            raise ProductionError(f"Konto {account} darf nicht produzieren")
        recipe = self.recipes.get(recipe_id)
        if recipe is None:
            raise ProductionError(f"unbekanntes Rezept: {recipe_id}")
        if recipe_id not in self._allowed.get(account, set()):
            raise ProductionError(f"Rezept {recipe_id} ist für {account} nicht freigeschaltet")
        if isinstance(runs, bool) or not isinstance(runs, int) or runs <= 0:
            raise ProductionError("runs muss eine ganze Zahl > 0 sein")
        with self._lock:
            need = recipe.labor * runs
            left = self.labor_left(account, tick)
            if need > left:
                raise ProductionError(f"nicht genug Arbeitskraft (braucht {need}, frei {left})")
            inputs = {g: q * runs for g, q in recipe.inputs.items()}
            outputs = {recipe.product: recipe.output * runs}
            try:
                self.ledger.produce(account, inputs, outputs, memo=f"{runs}x {recipe.name}", tick=tick)
            except InsufficientGoods as e:
                raise ProductionError(str(e)) from e
            used_tick, used = self._used.get(account, (tick, 0))
            self._used[account] = (tick, (used if used_tick == tick else 0) + need)
            return outputs
