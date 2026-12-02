"""Produktions- und Preisplanung einer Firma (rein rechnerisch, ohne Netzwerk).

Der Planer beantwortet: Was soll diese Firma jetzt herstellen, was muss sie
einkaufen, und was kostet ein Stück? Er rechnet rückwärts von den Endprodukten:
Wie viel Lager brauche ich für die erwartete Nachfrage, welche Rezepte und
Zwischenprodukte dafür, was davon habe ich schon, was fehlt, was kann ich
selbst herstellen und was muss ich am Markt kaufen?
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass, field

from virtualcompany.common.config import Config, Recipe

HORIZON_TICKS = 24        # so viele Ticks Nachfrage sollen auf Lager sein
STOCK_FACTOR = 1.2
RATE_WINDOW = 48
MIN_MARGIN = -0.15        # Rezepte mit schlechterem Ergebnis werden nicht gebaut


@dataclass
class Plan:
    production: list[tuple[str, int]] = field(default_factory=list)   # (Rezept, Durchläufe) in Reihenfolge
    buy: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    labor_planned: int = 0


class SalesTracker:
    """Verkäufe der letzten Ticks pro Gut."""

    def __init__(self) -> None:
        self._sales: dict[str, deque[tuple[int, int]]] = defaultdict(deque)
        self.last_tick_sold: dict[str, int] = defaultdict(int)
        self._cur_tick = -1

    def record(self, good: str, qty: int, tick: int) -> None:
        q = self._sales[good]
        q.append((tick, qty))
        while q and tick - q[0][0] > RATE_WINDOW:
            q.popleft()

    def rate(self, good: str, now: int) -> float:
        """Verkaufte Menge pro Tick im Mittel der letzten RATE_WINDOW Ticks."""
        q = self._sales.get(good)
        if not q:
            return 0.0
        total = sum(n for t, n in q if now - t <= RATE_WINDOW)
        span = max(1, min(RATE_WINDOW, now))
        return total / span

    def sold_in(self, good: str, tick: int) -> int:
        return sum(n for t, n in self._sales.get(good, ()) if t == tick)

    def to_state(self) -> dict:
        return {"sales": {g: [list(x) for x in q] for g, q in self._sales.items()},
                "last_tick_sold": dict(self.last_tick_sold), "cur_tick": self._cur_tick}

    def load_state(self, state: dict) -> None:
        self._sales = defaultdict(deque, {g: deque((int(t), int(n)) for t, n in q)
                                          for g, q in state.get("sales", {}).items()})
        self.last_tick_sold = defaultdict(int, {g: int(v) for g, v in state.get("last_tick_sold", {}).items()})
        self._cur_tick = int(state.get("cur_tick", -1))


class Planner:
    def __init__(self, config: Config):
        self.config = config
        self.recipes = config.recipes

    # --- Rezepte ---------------------------------------------------------------
    def producers(self, allowed: list[str], prices: dict[str, int], wage: int) -> dict[str, Recipe]:
        """Pro Produkt das günstigste erlaubte Rezept."""
        best: dict[str, Recipe] = {}
        for rid in allowed:
            r = self.recipes.get(rid)
            if r is None:
                continue
            cur = best.get(r.product)
            if cur is None or self.run_cost(r, prices, wage) / r.output < self.run_cost(cur, prices, wage) / cur.output:
                best[r.product] = r
        return best

    def run_cost(self, r: Recipe, prices: dict[str, int], wage: int) -> float:
        inputs = sum(prices.get(g, self.config.goods[g].base_price) * q for g, q in r.inputs.items())
        return inputs + r.labor * wage

    def unit_cost(self, good: str, allowed: list[str], prices: dict[str, int], wage: int) -> float:
        r = self.producers(allowed, prices, wage).get(good)
        if r is None:
            return float(prices.get(good, self.config.goods[good].base_price))
        return self.run_cost(r, prices, wage) / r.output

    def margin(self, r: Recipe, prices: dict[str, int], wage: int) -> float:
        revenue = prices.get(r.product, self.config.goods[r.product].base_price) * r.output
        return (revenue - self.run_cost(r, prices, wage)) / max(1, revenue)

    def value_added_per_labor(self, allowed: list[str], prices: dict[str, int]) -> float:
        """Was eine Arbeitseinheit höchstens einbringt (Erlös minus Zutaten): Obergrenze für Löhne."""
        best = 0.0
        for rid in allowed:
            r = self.recipes.get(rid)
            if r is None or r.labor <= 0:
                continue
            revenue = prices.get(r.product, self.config.goods[r.product].base_price) * r.output
            inputs = sum(prices.get(g, self.config.goods[g].base_price) * q for g, q in r.inputs.items())
            best = max(best, (revenue - inputs) / r.labor)
        return best

    def final_goods(self, allowed: list[str]) -> list[str]:
        """Endprodukte: werden von keinem eigenen Rezept als Zutat gebraucht (oder stillen ein Bedürfnis)."""
        used = {g for rid in allowed if rid in self.recipes for g in self.recipes[rid].inputs}
        out = []
        for rid in allowed:
            r = self.recipes.get(rid)
            if r and r.product not in out and (r.product not in used or self.config.goods[r.product].need):
                out.append(r.product)
        return out

    # --- Plan ------------------------------------------------------------------
    def plan(self, holdings: dict[str, int], labor_left: int, allowed: list[str], prices: dict[str, int],
             sales: SalesTracker, tick: int, wage: int) -> Plan:
        plan = Plan()
        prod = self.producers(allowed, prices, wage)
        finals = self.final_goods(allowed)

        deficits: dict[str, int] = {}
        for g in finals:
            r = prod[g]
            if self.margin(r, prices, wage) < MIN_MARGIN:
                plan.notes.append(f"{self.config.goods[g].name}: lohnt sich bei den aktuellen Preisen nicht")
                continue
            target = max(r.output, math.ceil(sales.rate(g, tick) * HORIZON_TICKS * STOCK_FACTOR))
            miss = target - holdings.get(g, 0)
            if miss > 0:
                deficits[g] = miss

        stock = dict(holdings)
        labor = labor_left
        # Einkauf: was für die offenen Defizite fehlt und nicht selbst herstellbar ist
        for g, miss in deficits.items():
            r = prod[g]
            runs_cap = max(1, math.ceil(max(labor_left, 1) / max(1, r.labor)))
            sim = dict(stock)
            _, buys = self._chain(prod, g, min(miss, r.output * runs_cap), sim)
            for good, q in buys.items():
                plan.buy[good] = plan.buy.get(good, 0) + q

        # Produktion: Durchlauf für Durchlauf das größte Defizit abarbeiten.
        # Passt eine ganze Kette nicht in die Arbeit dieses Ticks, werden die ersten Stufen
        # trotzdem gebaut (Zwischenprodukte), der Rest folgt im nächsten Tick.
        for _ in range(200):
            open_ = {g: d for g, d in deficits.items() if d > 0}
            if not open_ or labor <= 0:
                break
            g = max(open_, key=lambda x: open_[x] * prices.get(x, self.config.goods[x].base_price))
            r = prod[g]
            sim = dict(stock)
            steps: list[tuple[str, int]] = []
            need, buys = self._chain(prod, g, r.output, sim, steps)
            name = self.config.goods[g].name
            if buys:
                missing = ", ".join(self.config.goods[x].name for x in buys)
                plan.notes.append(f"{name}: wartet auf Zutaten ({missing})")
                deficits[g] = 0
                continue
            if need <= labor:
                stock, labor = sim, labor - need
                plan.labor_planned += need
                for step in steps:
                    self._add_step(plan, *step)
                deficits[g] -= r.output
                continue
            done = 0
            for rid, runs in steps:
                rec = self.recipes[rid]
                if rec.labor * runs > labor:
                    break
                self._apply(stock, rec, runs)
                labor -= rec.labor * runs
                plan.labor_planned += rec.labor * runs
                self._add_step(plan, rid, runs)
                done += 1
            if not done:
                plan.notes.append(f"{name}: nicht genug Arbeit für den nächsten Schritt")
            deficits[g] = 0
        return plan

    @staticmethod
    def _apply(stock: dict[str, int], r: Recipe, runs: int) -> None:
        for g, q in r.inputs.items():
            stock[g] = max(0, stock.get(g, 0) - q * runs)
        stock[r.product] = stock.get(r.product, 0) + r.output * runs

    @staticmethod
    def _add_step(plan: Plan, rid: str, runs: int) -> None:
        if plan.production and plan.production[-1][0] == rid:
            plan.production[-1] = (rid, plan.production[-1][1] + runs)
        else:
            plan.production.append((rid, runs))

    def _chain(self, prod: dict[str, Recipe], good: str, qty: int, stock: dict[str, int],
               steps: list[tuple[str, int]] | None = None, depth: int = 0) -> tuple[int, dict[str, int]]:
        """Arbeit und Einkaufsbedarf, um `qty` von `good` herzustellen. Verändert `stock` (Simulation)."""
        steps = steps if steps is not None else []
        buys: dict[str, int] = defaultdict(int)
        r = prod.get(good)
        if r is None or depth > 8:
            buys[good] += qty
            return 0, dict(buys)
        runs = math.ceil(qty / r.output)
        labor = r.labor * runs
        for item, q in r.inputs.items():
            have = stock.get(item, 0)
            use = min(have, runs * q)
            stock[item] = have - use
            short = runs * q - use
            if short > 0:
                if item in prod:
                    sub_labor, sub_buys = self._chain(prod, item, short, stock, steps, depth + 1)
                    labor += sub_labor
                    for k, v in sub_buys.items():
                        buys[k] += v
                    stock[item] = max(0, stock.get(item, 0) - short)
                else:
                    buys[item] += short
        steps.append((r.id, runs))
        stock[r.product] = stock.get(r.product, 0) + r.output * runs
        return labor, dict(buys)

    # --- Reserve für den Eigenbedarf -------------------------------------------
    def reserve(self, good: str, allowed: list[str], capacity: int) -> int:
        """So viel von einem Zwischenprodukt bleibt für die eigene Produktion im Lager."""
        keep = 0
        for rid in allowed:
            r = self.recipes.get(rid)
            if r and good in r.inputs:
                runs = max(1, capacity // max(1, r.labor))
                keep = max(keep, r.inputs[good] * runs)
        return keep
