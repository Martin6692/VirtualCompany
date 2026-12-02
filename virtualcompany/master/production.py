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
        self._workforce: dict[str, int] = {}          # Konto -> Arbeitseinheiten aus der Belegschaft (Arbeitsmarkt)
        self._pool: dict[str, tuple[int, int]] = {}  # Konto -> (tick, verfügbare Arbeit inkl. Vorrat)
        self._lock = threading.RLock()
        self.patent_guard = None   # Hook: (Konto, Produkt, Tick) -> Begründung oder None (Patentregister)

    def _meta_key(self, account: str) -> str:
        return f"production:{account}"

    def _save(self, account: str) -> None:
        self.ledger.set_meta(self._meta_key(account), json.dumps({
            "capacity": self._capacity[account],
            "recipes": sorted(self._allowed[account]),
        }))

    def register(self, account: str, labor_per_tick: int, recipes: tuple[str, ...] | list[str],
                 force: bool = False) -> None:
        """Firma anmelden. Gespeicherter Zustand hat Vorrang vor der Konfiguration
        (``force``: Neugründung in einem freien Platz überschreibt ihn)."""
        with self._lock:
            raw = None if force else self.ledger.get_meta(self._meta_key(account))
            if raw:
                data = json.loads(raw)
                if data.get("released"):       # Firma ist insolvent, der Platz ist frei
                    return
                self._capacity[account] = int(data["capacity"])
                self._allowed[account] = {r for r in data["recipes"] if r in self.recipes}
            else:
                self._capacity[account] = int(labor_per_tick)
                self._allowed[account] = {r for r in recipes if r in self.recipes}
                self._save(account)

    def reset_runtime(self) -> None:
        """Flüchtige Werte vergessen (nach dem Laden eines Savegames); Anlagen und Rezepte stehen in der Datenbank."""
        with self._lock:
            self._pool.clear()
            self._workforce.clear()

    def is_registered(self, account: str) -> bool:
        return account in self._capacity

    def release(self, account: str) -> None:
        """Insolvenz: Firma abmelden (Anlagen, Rezepte, Belegschaft). Der Platz bleibt bis zur Neugründung frei."""
        with self._lock:
            for d in (self._capacity, self._allowed, self._workforce, self._pool):
                d.pop(account, None)
            self.ledger.set_meta(self._meta_key(account), json.dumps({"released": True}))

    def producers(self, product: str) -> list[str]:
        """Alle Firmen, die ein Rezept für dieses Produkt freigeschaltet haben (Wettbewerb)."""
        return sorted(a for a, ids in self._allowed.items()
                      if any(r in self.recipes and self.recipes[r].product == product for r in ids))

    def facility_capacity(self, account: str) -> int:
        """Größe der Anlagen: so viel Arbeit pro Tick wäre mit voller Belegschaft möglich."""
        return self._capacity.get(account, 0)

    def set_workforce(self, account: str, units: int) -> None:
        """Mit Arbeitsmarkt begrenzt die Belegschaft die Arbeit pro Tick."""
        self._workforce[account] = max(0, int(units))

    def has_workforce(self, account: str) -> bool:
        return account in self._workforce

    def capacity(self, account: str) -> int:
        """Tatsächlich verfügbare Arbeit pro Tick (Anlagen, begrenzt durch die Belegschaft)."""
        cap = self._capacity.get(account, 0)
        wf = self._workforce.get(account)
        return cap if wf is None else min(cap, wf)

    def allowed(self, account: str) -> list[str]:
        return sorted(self._allowed.get(account, set()))

    def _pool_limit(self, account: str) -> int:
        """So viel Arbeit darf sich ansammeln: genug für den größten Durchlauf, mindestens zwei Ticks."""
        biggest = max((self.recipes[r].labor for r in self._allowed.get(account, ()) if r in self.recipes),
                      default=0)
        return max(2 * self.capacity(account), biggest)

    def labor_left(self, account: str, tick: int) -> int:
        """Freie Arbeit in diesem Tick. Nicht genutzte Arbeit bleibt (begrenzt) für spätere Ticks erhalten,
        damit auch ein Durchlauf, der mehr Arbeit braucht als ein Tick liefert, nach ein paar Ticks läuft."""
        with self._lock:
            cap = self.capacity(account)
            last = self._pool.get(account)
            if last is None:
                self._pool[account] = (tick, cap)
                return cap
            last_tick, avail = last
            if tick != last_tick:
                avail = min(self._pool_limit(account), avail + cap * (tick - last_tick))
                self._pool[account] = (tick, avail)
            return max(0, avail)

    def add_capacity(self, account: str, labor: int) -> None:
        with self._lock:
            self._capacity[account] = self._capacity.get(account, 0) + int(labor)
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
        if self.patent_guard and (why := self.patent_guard(account, recipe.product, tick)):
            raise ProductionError(why)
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
            self._pool[account] = (tick, left - need)
            return outputs
