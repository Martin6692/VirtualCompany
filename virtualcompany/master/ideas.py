"""Prüfung von Ideen der Chef-Agenten auf Umsetzbarkeit.

Ein Chef darf viel vorschlagen, aber nur geprüfte Ideen wirken auf die Welt.
Die Kosten berechnet immer der Master, nicht die Firma.

Bekannte Arten (Feld "kind"):
- new_product: ein Rezept aus dem Katalog freischalten   {recipe}
- investment:  Arbeitskapazität dauerhaft erhöhen         {labor}
- marketing, strategy, note: werden protokolliert, keine direkte Wirkung
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from virtualcompany.common.config import Recipe
from virtualcompany.master.ledger import Ledger
from virtualcompany.master.production import Production

NOTE_KINDS = ("marketing", "strategy", "note")
MAX_INVEST_LABOR = 20


@dataclass
class IdeaResult:
    accepted: bool
    reason: str
    cost: int = 0
    effect: dict[str, Any] = field(default_factory=dict)


class IdeaReviewer:
    def __init__(self, ledger: Ledger, production: Production, recipes: dict[str, Recipe],
                 investment_cost_per_labor: int, sink_account: str):
        self.ledger = ledger
        self.production = production
        self.recipes = recipes
        self.investment_cost_per_labor = investment_cost_per_labor
        self.sink_account = sink_account
        self.recent: deque[dict[str, Any]] = deque(maxlen=100)

    def review(self, account: str, idea: dict[str, Any], tick: int) -> IdeaResult:
        result = self._review(account, idea, tick)
        self.recent.append({
            "tick": tick, "account": account, "kind": idea.get("kind"),
            "title": str(idea.get("title", ""))[:200], "accepted": result.accepted,
            "reason": result.reason, "cost": result.cost,
        })
        return result

    def _pay(self, account: str, cost: int, title: str, tick: int) -> IdeaResult | None:
        balance = self.ledger.balance(account)
        if balance < cost:
            return IdeaResult(False, f"zu teuer: kostet {cost}, Kontostand {balance}", cost)
        self.ledger.transfer(account, self.sink_account, cost, kind="idea", memo=title, tick=tick)
        return None

    def _review(self, account: str, idea: dict[str, Any], tick: int) -> IdeaResult:
        kind = idea.get("kind")
        title = str(idea.get("title", "")).strip()[:200]
        if not title:
            return IdeaResult(False, "Titel fehlt")
        if not self.production.is_registered(account):
            return IdeaResult(False, f"{account} ist keine Firma")

        if kind == "new_product":
            rid = str(idea.get("recipe", ""))
            recipe = self.recipes.get(rid)
            if recipe is None:
                return IdeaResult(False, f"Rezept '{rid}' gibt es nicht. Neue Produkte müssen im Katalog stehen.")
            if rid in self.production.allowed(account):
                return IdeaResult(False, f"Rezept '{rid}' ist schon freigeschaltet")
            cost = recipe.unlock_cost
            if cost > 0 and (fail := self._pay(account, cost, title, tick)):
                return fail
            self.production.unlock(account, rid)
            return IdeaResult(True, f"Rezept '{recipe.name}' freigeschaltet", cost, {"recipe": rid})

        if kind == "investment":
            try:
                labor = int(idea.get("labor", 0))
            except (TypeError, ValueError):
                return IdeaResult(False, "labor muss eine Zahl sein")
            if not 1 <= labor <= MAX_INVEST_LABOR:
                return IdeaResult(False, f"labor muss zwischen 1 und {MAX_INVEST_LABOR} liegen")
            cost = labor * self.investment_cost_per_labor
            if fail := self._pay(account, cost, title, tick):
                return fail
            self.production.add_capacity(account, labor)
            return IdeaResult(True, f"Arbeitskapazität +{labor} pro Tick", cost, {"labor": labor})

        if kind in NOTE_KINDS:
            return IdeaResult(True, "notiert (keine direkte Wirkung)")

        return IdeaResult(False, f"unbekannte Art '{kind}'. Erlaubt: new_product, investment, "
                                 + ", ".join(NOTE_KINDS))
