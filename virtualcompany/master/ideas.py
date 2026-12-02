"""Prüfung von Ideen der Chef-Agenten auf Umsetzbarkeit.

Ein Chef darf viel vorschlagen, aber nur geprüfte Ideen wirken auf die Welt.
Die Kosten berechnet immer der Master, nicht die Firma.

Bekannte Arten (Feld "kind"):
- new_product: ein Rezept aus dem Katalog freischalten   {recipe} oder {material} (Katalog-ID);
               optional patent=true (Produkt patentieren, nur wenn es sonst keine Firma herstellt)
- new_material: ein neues Material beim Master beantragen {name, category, unit, inputs, output, labor,
               price (Wunsch), patent (optional)}; der Master prüft, legt den Preis fest und trägt es ein
- investment:  Arbeitskapazität dauerhaft erhöhen         {labor}
- marketing, strategy, note: werden protokolliert, keine direkte Wirkung
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from virtualcompany.common.config import Recipe
from virtualcompany.master.catalog import Catalog, CatalogError
from virtualcompany.master.ledger import Ledger
from virtualcompany.master.patents import PatentError, PatentRegister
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
        self.catalog: Catalog | None = None          # Master-Materialkatalog (bootstrap setzt ihn)
        self.patents: PatentRegister | None = None   # Patentregister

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

        if kind == "new_material":
            return self._new_material(account, idea, title, tick)

        if kind == "new_product":
            material = str(idea.get("material", "") or "")
            if material and self.catalog is not None:
                try:
                    if self.catalog.get(material) is None:
                        return IdeaResult(False, f"Material '{material}' steht nicht im Katalog. "
                                                 "Mit kind=new_material beantragen.")
                    rid = self.catalog.recipe_id(material)
                    cost = self.catalog.unlock_cost(material) if rid not in self.recipes else \
                        self.recipes[rid].unlock_cost
                except CatalogError as e:
                    return IdeaResult(False, str(e))
            else:
                rid = str(idea.get("recipe", ""))
                recipe = self.recipes.get(rid)
                if recipe is None:
                    return IdeaResult(False, f"Rezept '{rid}' gibt es nicht. Neue Produkte müssen im Katalog stehen.")
                cost = recipe.unlock_cost
            if rid in self.production.allowed(account):
                return IdeaResult(False, f"Rezept '{rid}' ist schon freigeschaltet")
            product = self.recipes[rid].product if rid in self.recipes else material
            if self.patents and (why := self.patents.blocked(account, product, tick)):
                return IdeaResult(False, why)
            patent = bool(idea.get("patent"))
            if patent and self.patents:
                try:
                    self.patents.check_filing(account, product, tick)
                except PatentError as e:
                    return IdeaResult(False, str(e))
            total = cost + (self.patents.fee if patent and self.patents else 0)
            balance = self.ledger.balance(account)
            if balance < total:
                return IdeaResult(False, f"zu teuer: kostet {total}, Kontostand {balance}", total)
            if material and self.catalog is not None:
                rid = self.catalog.activate(material)      # Gut und Rezept in die Welt eintragen
            recipe = self.recipes[rid]
            if cost > 0:
                self.ledger.transfer(account, self.sink_account, cost, kind="idea", memo=title, tick=tick)
            self.production.unlock(account, rid)
            effect: dict[str, Any] = {"recipe": rid}
            if patent and self.patents:
                p = self.patents.file(account, product, tick, int(idea.get("license_fee", 0) or 0))
                effect["patent"] = p.to_dict()
            return IdeaResult(True, f"Rezept '{recipe.name}' freigeschaltet", total, effect)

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

        return IdeaResult(False, f"unbekannte Art '{kind}'. Erlaubt: new_product, new_material, investment, "
                                 + ", ".join(NOTE_KINDS))

    def _new_material(self, account: str, idea: dict[str, Any], title: str, tick: int) -> IdeaResult:
        if self.catalog is None:
            return IdeaResult(False, "Der Master führt keinen Materialkatalog")
        try:
            material = self.catalog.review_proposal(idea, proposer=account)
        except CatalogError as e:
            return IdeaResult(False, str(e))
        fee = self.catalog.fee_for(material)
        patent = bool(idea.get("patent")) and self.patents is not None
        total = fee + (self.patents.fee if patent else 0)
        balance = self.ledger.balance(account)
        if balance < total:
            return IdeaResult(False, f"zu teuer: kostet {total}, Kontostand {balance}", total)
        self.ledger.transfer(account, self.sink_account, fee, kind="idea", memo=title, tick=tick)
        self.catalog.add(material)
        rid = self.catalog.activate(material.id)
        self.production.unlock(account, rid)
        effect: dict[str, Any] = {"material": material.id, "recipe": rid, "price": material.price,
                                  "category": material.category}
        if patent:
            try:
                effect["patent"] = self.patents.file(account, material.id, tick,
                                                     int(idea.get("license_fee", 0) or 0)).to_dict()
            except PatentError as e:     # Material ist aufgenommen; nur das Patent scheitert
                effect["patent_error"] = str(e)
        return IdeaResult(True, f"Material '{material.name}' in den Katalog aufgenommen, Preis vom Master: "
                                f"{material.price}", total, effect)
