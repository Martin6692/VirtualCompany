"""Firmen-Knoten: ein Chef-Agent und seine Mitarbeiter, verbunden mit dem Master.

Jede Kontenmeldung des Masters ist ein Arbeitszyklus:
1. Preise anpassen (verkauft sich alles -> teurer, Ladenhüter -> billiger).
2. Produktion und Einkauf planen (Planer), Mitarbeiter führen aus.
3. Verkaufsorders einstellen, Löhne an die Haushalte der Städte zahlen.
4. Einmal pro Tag: Rückblick des Chefs (Regeln oder lokales Sprachmodell), Ideen an
   den Master, Notizen ins Gedächtnis.
"""

from __future__ import annotations

import logging
from collections import deque
from typing import Any

from virtualcompany.common import messages as m
from virtualcompany.common.config import Config, FirmConfig
from virtualcompany.common.persona import Persona
from virtualcompany.common.thinkrunner import Job
from virtualcompany.firm.agents import Worker, make_workers
from virtualcompany.firm.memory import FirmMemory
from virtualcompany.firm.planner import Planner, SalesTracker
from virtualcompany.firm.strategy import FirmContext, Review, RuleStrategist
from virtualcompany.master.broker import Broker
from virtualcompany.nodes.base import NodeBase, eur

log = logging.getLogger(__name__)

REVIEW_EVERY = 24
CREDIT_COOLDOWN = 48          # Ticks zwischen zwei Kreditanträgen
CREDIT_MIN = 1000             # kleinere Lücken (Cent) sind keinen Antrag wert
EMA = 1 / 24
PRICE_UP, PRICE_DOWN = 1.03, 0.96
PRICE_FLOOR_STOCKED = 0.85    # bei vollem Lager darf der Preis bis zu diesem Anteil der Stückkosten fallen (Preiskampf-Bremse)


class FirmNode(NodeBase):
    role = "firm"

    def __init__(self, broker: Broker, firm: FirmConfig, config: Config, strategist=None,
                 memory: FirmMemory | None = None, async_reviews: bool = True, llm=None,
                 state: dict[str, Any] | None = None, bench: dict[str, Any] | None = None):
        super().__init__(broker, firm.node, config, llm=llm, bench=bench)
        self.firm = firm
        self.planner = Planner(config)
        self.strategist = strategist or RuleStrategist(config)
        # Der Chef denkt über den Denk-Planer (Budget, Hintergrund-Thread), wenn er ein Modell hat
        self.thinker.enable_llm(llm is not None or self.strategist.name != "regeln")
        self.memory = memory or FirmMemory(None)
        self.async_reviews = async_reviews
        self.workers: list[Worker] = make_workers(firm.workers)
        self.chef_paused = False
        self.wpl = config.workers_per_labor
        self.wage_worker = max(1, config.reference_wage // self.wpl)   # Lohn je Beschäftigtem und Tick
        self.wage = self.wage_worker * self.wpl                         # Kosten je Arbeitseinheit
        self.target_units: int | None = None                           # gewünschte Belegschaft in Arbeitseinheiten
        self.util_ema = 0.0
        self._last_wage_change = 0
        self._last_slot_change = 0

        self.sales = SalesTracker()
        self.prices_ask: dict[str, int] = {}
        self.offered: dict[str, int] = {}
        self.sell_through: dict[str, float] = {}
        self.utilization = 0.0
        self.revenue_day = 0
        self.history: deque[tuple[int, int, int]] = deque(maxlen=REVIEW_EVERY + 1)  # Tick, Konto, Ideenkosten
        self.idea_spend = 0
        self.last_acc: dict[str, Any] = {}
        self.last_review: Review | None = None
        self._next_review = REVIEW_EVERY
        self._review_result: Review | None = None
        self._review_pending = False             # ein Rückblick liegt beim Denk-Planer
        self.last_plan_notes: list[str] = []
        self.loans: dict[int, int] = {}          # Kredit-Nr. -> Restschuld (Cent), aus den Meldungen der Zentralbank
        self._next_credit = 0
        if state:
            self.load_state(state)

    # --- Stand (Stichtag, Savegame) ----------------------------------------------
    def to_state(self) -> dict[str, Any]:
        """Chef-Gedächtnis, Preise, Ziele, Planerzustand (Absatz, Löhne, Belegschaftsziel), Mitarbeiter."""
        r = self.last_review
        return {
            "version": 1,
            "memory": self.memory.to_state(),
            "prices_ask": dict(self.prices_ask), "offered": dict(self.offered),
            "sell_through": dict(self.sell_through), "sales": self.sales.to_state(),
            "wage_worker": self.wage_worker, "target_units": self.target_units, "util_ema": self.util_ema,
            "utilization": self.utilization, "revenue_day": self.revenue_day, "idea_spend": self.idea_spend,
            "last_wage_change": self._last_wage_change, "last_slot_change": self._last_slot_change,
            "next_review": self._next_review, "chef_paused": self.chef_paused,
            "history": [list(h) for h in self.history],
            "workers": [{"name": w.name, "role": w.role, "paused": w.paused, "current": w.current,
                         "done": w.done, "failed": w.failed} for w in self.workers],
            "last_review": ({"note": r.note, "goals": list(r.goals), "ideas": list(r.ideas),
                             "price_bias": dict(r.price_bias), "source": r.source} if r else None),
        }

    def load_state(self, state: dict[str, Any]) -> None:
        self.memory.load_state(state.get("memory", {}))
        self.prices_ask = {k: int(v) for k, v in state.get("prices_ask", {}).items()}
        self.offered = {k: int(v) for k, v in state.get("offered", {}).items()}
        self.sell_through = {k: float(v) for k, v in state.get("sell_through", {}).items()}
        self.sales = SalesTracker()
        self.sales.load_state(state.get("sales", {}))
        self.wage_worker = int(state.get("wage_worker", self.wage_worker))
        self.wage = self.wage_worker * self.wpl
        self.target_units = state.get("target_units")
        self.util_ema = float(state.get("util_ema", 0.0))
        self.utilization = float(state.get("utilization", 0.0))
        self.revenue_day = int(state.get("revenue_day", 0))
        self.idea_spend = int(state.get("idea_spend", 0))
        self._last_wage_change = int(state.get("last_wage_change", 0))
        self._last_slot_change = int(state.get("last_slot_change", 0))
        self._next_review = int(state.get("next_review", REVIEW_EVERY))
        self.chef_paused = bool(state.get("chef_paused", False))
        self.history = deque((tuple(h) for h in state.get("history", [])), maxlen=REVIEW_EVERY + 1)
        saved = {w["name"]: w for w in state.get("workers", [])}
        for w in self.workers:
            s = saved.get(w.name)
            if s:
                w.paused, w.current = bool(s["paused"]), str(s["current"])
                w.done, w.failed = int(s["done"]), int(s["failed"])
        lr = state.get("last_review")
        self.last_review = Review(ideas=list(lr["ideas"]), note=lr["note"], goals=list(lr["goals"]),
                                  price_bias=dict(lr["price_bias"]), source=lr["source"]) if lr else None

    # --- Start / Stop ----------------------------------------------------------
    def agent_names(self) -> list[str]:
        return ["chef"] + [w.label for w in self.workers]

    def stop(self) -> None:
        super().stop()
        self.memory.save()

    # --- Gespräche ---------------------------------------------------------------
    def _goods(self, holdings: dict[str, int]) -> str:
        return ", ".join(f"{q} {self.config.goods[g].name}" for g, q in holdings.items() if q > 0) or "nichts"

    def persona(self, agent: str) -> Persona | None:
        acc = self.last_acc or {}
        lab = acc.get("labor") or {}
        balance = eur(acc.get("balance", 0))
        if agent == "chef":
            goals = self.memory.goals
            prices = ", ".join(f"{self.config.goods[g].name} {eur(p)}" for g, p in sorted(self.prices_ask.items())) or "noch keine"
            facts = [f"Ich bin der Chef von {self.firm.name} und lenke die Firma.",
                     f"Kontostand: {balance}. Gewinn der letzten 24 Stunden: {eur(self._profit_day())}.",
                     f"Lager: {self._goods(acc.get('holdings', {}))}.",
                     f"Meine Verkaufspreise: {prices}.",
                     f"Beschäftigte: {lab.get('employees', 0)} von {lab.get('slots', 0)} Stellen, Lohn "
                     f"{eur(self.wage_worker)} je Stunde und Beschäftigtem.",
                     f"Auslastung: {self.util_ema:.0%}.",
                     "Meine Ziele: " + ("; ".join(goals) if goals else "Gewinn machen und die Firma stärken") + ".",
                     "Zuletzt gelernt: " + ("; ".join(self.memory.recent("lessons", 2)) or "noch nichts") + ".",
                     "Mein letzter Rückblick: " + (self.last_review.note if self.last_review else "noch keiner") + "."]
            activity = ("angehalten" if self.chef_paused else
                        (goals[0] if goals else "den nächsten Schritt planen"))
            topics = {"tun": f"Gerade bin ich dabei: {goals[0] if goals else 'Gewinn machen'}.",
                      "geld": f"Unser Kontostand ist {balance}, der Gewinn der letzten 24 Stunden {eur(self._profit_day())}.",
                      "arbeit": f"Bei uns arbeiten {lab.get('employees', 0)} Leute, wir zahlen {eur(self.wage_worker)} die Stunde.",
                      "preis": f"Unsere Preise: {prices}.",
                      "lager": f"Im Lager liegen {self._goods(acc.get('holdings', {}))}.",
                      "ziel": "Meine Ziele: " + ("; ".join(goals) if goals else "Gewinn machen") + ".",
                      "stimmung": f"Wir sind zu {self.util_ema:.0%} ausgelastet, Kontostand {balance}."}
            return Persona("chef", "Chef", f"Chef von {self.firm.name}", activity, facts, topics)
        for w in self.workers:
            if agent in (w.name, w.label):
                facts = [f"Ich bin {w.name} und arbeite in der Firma {self.firm.name} im Bereich {w.role}.",
                         f"Aktuelle Aufgabe: {w.current}.", f"Erledigte Aufträge: {w.done}, fehlgeschlagene: {w.failed}.",
                         f"Lager der Firma: {self._goods(acc.get('holdings', {}))}."]
                return Persona(w.name, w.name, f"Mitarbeiter ({w.role}) bei {self.firm.name}", w.current, facts,
                               {"tun": f"Gerade bin ich dabei: {w.current}.", "arbeit": f"Ich bin im Bereich {w.role}; {w.done} Aufträge erledigt.",
                                "lager": f"Im Lager liegen {self._goods(acc.get('holdings', {}))}."})
        return None

    def people(self) -> list[dict[str, Any]]:
        cards = []
        for a in ["chef"] + [w.name for w in self.workers]:
            p = self.persona(a)
            if p:
                cards.append(p.card())
        return cards

    # --- Steuerung -------------------------------------------------------------
    def on_agent_control(self, agent: str, command: str | None) -> None:
        if agent == "chef":
            if command in ("pause", "resume"):
                self.chef_paused = command == "pause"
            elif command == "reset":
                self.memory.clear()
                self.prices_ask.clear()
            return
        for w in self.workers:
            if agent in (w.name, w.label):
                if command in ("pause", "resume"):
                    w.paused = command == "pause"
                    w.current = "angehalten" if w.paused else "wartet auf Aufgaben"
                elif command == "reset":
                    w.reset()

    def on_reset(self) -> None:
        self.memory.clear()
        self.prices_ask.clear()
        self.sales = SalesTracker()
        for w in self.workers:
            w.reset()
        self.chef_paused = False
        self.log("Firma zurückgesetzt", agent="chef")

    # --- Insolvenz und Neugründung (Master) --------------------------------------
    def on_insolvent(self, data: dict[str, Any]) -> None:
        self.log(f"Insolvenzverfahren eröffnet: {data.get('reason', '')}. Der Platz wird frei.", agent="chef")

    def on_founded(self, data: dict[str, Any]) -> None:
        """Neuer Chef im frei gewordenen Platz: das Gedächtnis ist leer (reset), der Gründer steht als Notiz da."""
        self.memory.note(f"Firma „{data.get('name')}“ neu gegründet von {data.get('founder')} "
                         f"mit Kapital {data.get('capital')}", self.tick)
        self.log(f"Neue Firma „{data.get('name')}“ gegründet von {data.get('founder')}", agent="chef")

    # --- Rückmeldungen des Masters ---------------------------------------------
    def on_fill(self, fill: dict[str, Any]) -> None:
        if fill["account"] != self.firm.id:
            return
        if fill["side"] == "sell":
            self.sales.record(fill["good"], int(fill["qty"]), int(fill["tick"]))
            self.revenue_day += int(fill["qty"]) * int(fill["price"])

    # --- Arbeitszyklus ---------------------------------------------------------
    def on_accounts(self, accounts: dict[str, dict[str, Any]]) -> None:
        acc = accounts.get(self.firm.id)
        if acc is None:
            return
        self.last_acc = acc
        self.history.append((self.tick, acc["balance"], self.idea_spend))
        if not self.chef_paused:
            self._act(acc)
        self._report(acc)

    def _worker_ratio(self, role: str) -> float:
        group = [w for w in self.workers if w.role == role]
        return sum(1 for w in group if not w.paused) / len(group) if group else 0.0

    def _act(self, acc: dict[str, Any]) -> None:
        tick = self.tick
        holdings = dict(acc["holdings"])
        capacity = int(acc.get("labor_capacity", 0))
        allowed = list(acc.get("recipes", []))
        goods = self.config.goods

        self._update_prices(allowed, holdings)
        self._apply_review()
        if tick >= self._next_review:
            self._next_review = tick + REVIEW_EVERY
            self._start_review(self._context(acc))

        # Bestehende Orders zurückziehen, damit mit frischen Preisen neu geboten wird
        trade_ok = self._worker_ratio("handel") > 0 or not any(w.role == "handel" for w in self.workers)
        if trade_ok:
            for o in acc.get("open_orders", []):
                self.send(m.T_CANCEL, {"account": self.firm.id, "order_id": o["id"]})

        # Planen
        labor = int(int(acc.get("labor_left", 0)) * self._worker_ratio("produktion"))
        plan = self.planner.plan(holdings, labor, allowed, self.prices, self.sales, tick, self.wage)
        self.last_plan_notes = plan.notes
        self.utilization += ((plan.labor_planned / capacity if capacity else 0.0) - self.utilization) * EMA

        # Produktion durch die Produktions-Mitarbeiter
        expected = dict(holdings)
        for rid, runs in plan.production:
            worker = self._pick_worker("produktion")
            r = self.config.recipes[rid]
            if worker is None:
                break
            worker.current = f"{runs}× {r.name}"
            self.send(m.T_PRODUCE, {"account": self.firm.id, "recipe": rid, "runs": runs},
                      on_result=self._task_result(worker, r.name))
            for g, q in r.inputs.items():
                expected[g] = expected.get(g, 0) - q * runs
            expected[r.product] = expected.get(r.product, 0) + r.output * runs
        if not plan.production:
            for w in self.workers:
                if w.role == "produktion" and not w.paused:
                    w.current = plan.notes[0] if plan.notes else "kein Bedarf, Lager voll"

        reserved_buy = 0
        trader = self._pick_worker("handel") if trade_ok else None
        if trade_ok:
            reserved_buy = self._place_buys(acc, plan.buy, trader)
            self._place_sells(expected, allowed, capacity, trader)

        self._manage_labor(acc, capacity, plan, allowed)
        self._maybe_apply_credit(acc, reserved_buy)
        if tick % REVIEW_EVERY == 0:
            self._pay_profit_tax(acc, reserved_buy)
        if tick % REVIEW_EVERY == 0:
            self.memory.save()

    def _pick_worker(self, role: str) -> Worker | None:
        group = [w for w in self.workers if w.role == role and not w.paused]
        if not group and role == "handel":
            return None
        return min(group, key=lambda w: w.done) if group else None

    def _task_result(self, worker: Worker, what: str):
        def done(res: dict[str, Any]) -> None:
            if res.get("ok"):
                worker.done += 1
            else:
                worker.failed += 1
                self.log(f"{what} fehlgeschlagen: {res.get('error')}", agent=worker.label, level="warn")
        return done

    # --- Preise ----------------------------------------------------------------
    def _update_prices(self, allowed: list[str], holdings: dict[str, int]) -> None:
        for g in {self.config.recipes[r].product for r in allowed if r in self.config.recipes}:
            ref = self.prices.get(g, self.config.goods[g].base_price)
            cost = self.planner.unit_cost(g, allowed, self.prices, self.wage)
            offered = self.offered.get(g, 0)
            price = self.prices_ask.get(g, ref)
            if offered > 0:
                sold = self.sales.sold_in(g, self.tick)
                ratio = min(1.0, sold / offered)
                self.sell_through[g] = self.sell_through.get(g, ratio) * (1 - EMA * 2) + ratio * EMA * 2
                if ratio >= 0.95:
                    price = int(price * PRICE_UP) + 1
                elif ratio <= 0.3:
                    price = int(price * PRICE_DOWN)
            days_stock = holdings.get(g, 0) / max(0.1, self.sales.rate(g, self.tick) * 24)
            floor = cost * (1.02 if days_stock < 3 else PRICE_FLOOR_STOCKED)
            ceiling = self.config.goods[g].base_price * 6
            self.prices_ask[g] = int(max(1, floor, min(ceiling, price)))

    # --- Markt -----------------------------------------------------------------
    def _place_buys(self, acc: dict[str, Any], buy: dict[str, int], trader: Worker | None) -> int:
        reserve = self.wage * int(acc.get("labor_capacity", 0)) * 2
        budget = max(0, acc["balance"] - reserve)
        total = 0
        for g, qty in buy.items():
            ref = self.prices.get(g, self.config.goods[g].base_price)
            limit = max(1, int(ref * 1.15) + 1)
            qty = min(qty, budget // limit)
            if qty <= 0:
                continue
            budget -= qty * limit
            total += qty * limit
            if trader:
                trader.current = f"{qty} {self.config.goods[g].name} einkaufen (höchstens {eur(limit)})"
            self.send(m.T_ORDER, {"account": self.firm.id, "good": g, "side": "buy", "qty": qty,
                                  "limit": limit, "ttl": 1})
        return total

    def _place_sells(self, expected: dict[str, int], allowed: list[str], capacity: int,
                     trader: Worker | None) -> None:
        products = {self.config.recipes[r].product for r in allowed if r in self.config.recipes}
        finals = set(self.planner.final_goods(allowed))
        self.offered = {}
        lines = []
        for g in sorted(products):
            keep = 0 if g in finals else self.planner.reserve(g, allowed, capacity)
            qty = expected.get(g, 0) - keep
            if qty <= 0:
                continue
            price = self.prices_ask.get(g, self.prices.get(g, self.config.goods[g].base_price))
            self.offered[g] = qty
            self.send(m.T_ORDER, {"account": self.firm.id, "good": g, "side": "sell", "qty": qty,
                                  "limit": price, "ttl": 1})
            lines.append(f"{qty} {self.config.goods[g].name} verkaufen für {eur(price)}")
        if trader and lines:
            trader.current = "; ".join(lines)
        elif trader and trader.current.endswith(")") or "verkaufen" in trader.current:
            trader.current = "wartet auf Aufgaben"

    # --- Personal und Löhne ----------------------------------------------------
    def _manage_labor(self, acc: dict[str, Any], capacity: int, plan, allowed: list[str]) -> None:
        """Stellen ausschreiben: so viele Beschäftigte, wie die Auslastung rechtfertigt, zu einem
        Lohn, der Bewerber anzieht, aber die Wertschöpfung nicht übersteigt. Den Lohn zahlt der Master."""
        lab = acc.get("labor") or {}
        facility = int(acc.get("labor_facility", capacity))
        if self.target_units is None:
            self.target_units = facility
        self.target_units = max(1, min(self.target_units, facility))
        tick = self.tick
        self.util_ema += (min(2.0, plan.labor_planned / capacity if capacity else 1.0) - self.util_ema) / 6

        if tick - self._last_slot_change >= 6:
            short = any("nicht genug Arbeit" in n for n in plan.notes)
            if (self.util_ema > 0.88 or short or capacity == 0) and self.target_units < facility:
                self.target_units += 1
                self._last_slot_change = tick
            elif self.util_ema < 0.5 and capacity > 0 and self.target_units > 1:
                self.target_units -= 1
                self._last_slot_change = tick

        benefit = self.config.reference_wage * self.config.unemployment_benefit / self.wpl
        floor = max(1, int(benefit * 1.1))
        if tick - self._last_wage_change >= 6 and lab:
            if lab.get("employees", 0) < lab.get("slots", 0):
                self.wage_worker = int(self.wage_worker * 1.04) + 1       # Stellen bleiben leer: mehr bieten
            elif lab.get("applicants", 0) > 0:
                self.wage_worker = int(self.wage_worker * 0.99)           # genug Bewerber: Lohn langsam senken
            self._last_wage_change = tick
        ceiling = int(self.planner.value_added_per_labor(allowed, self.prices) / self.wpl * 0.9)
        self.wage_worker = max(floor, min(self.wage_worker, max(floor, ceiling)))
        self.wage = self.wage_worker * self.wpl
        self.send(m.T_JOBS, {"account": self.firm.id, "slots": self.target_units * self.wpl,
                             "wage": self.wage_worker})

    # --- Kredit der Zentralbank --------------------------------------------------
    @property
    def loan_debt(self) -> int:
        return sum(self.loans.values())

    def _maybe_apply_credit(self, acc: dict[str, Any], reserved_buy: int) -> None:
        """Fehlt die Liquidität für zwei Tageslöhne plus geplante Einkäufe, beantragt der Chef einen Kredit
        (höchstens alle CREDIT_COOLDOWN Ticks). Die Zentralbank entscheidet nach Bonität."""
        if self.tick < self._next_credit:
            return
        employees = int((acc.get("labor") or {}).get("employees", 0))
        need = employees * self.wage_worker * REVIEW_EVERY * 2 + reserved_buy
        short = need - int(acc["balance"])
        if short < CREDIT_MIN:
            return
        self._next_credit = self.tick + CREDIT_COOLDOWN
        amount = int(short * 1.5)
        self.send(m.T_APPLY_CREDIT, {"kind": "firma", "account": self.firm.id, "amount": amount, "term_days": 14,
                                     "purpose": "Liquidität (Löhne und Einkäufe)"}, on_result=self._credit_answer)
        self.log(f"Liquidität fehlt ({eur(short)}), beantrage Kredit über {eur(amount)}", agent="chef")

    def _credit_answer(self, res: dict[str, Any]) -> None:
        if res.get("approved"):
            loan = res["loan"]
            self.loans[int(loan["id"])] = int(loan["outstanding"])
            self.idea_spend -= int(res["amount"])       # Kreditgeld ist kein Gewinn (siehe _profit_day)
            self.memory.lesson(f"Kredit #{loan['id']} über {eur(res['amount'])} zu {res['rate']:.2%} bekommen",
                               self.tick)
            self.log(f"Kredit genehmigt: {eur(res['amount'])} zu {res['rate']:.2%}, Rate {eur(res['installment'])} "
                     f"täglich", agent="chef")
        else:
            self.memory.lesson(f"Kredit abgelehnt: {res.get('reason', res.get('error', '?'))}", self.tick)
            self.log(f"Kredit abgelehnt: {res.get('reason', res.get('error', '?'))}", agent="chef")

    def on_credit_result(self, data: dict[str, Any]) -> None:
        ev, lid = data.get("event"), int(data.get("loan", 0))
        if ev in ("installment", "paid_off"):
            self.idea_spend += int(data.get("principal", 0))   # Tilgung ist kein Verlust
            if ev == "paid_off":
                self.loans.pop(lid, None)
            else:
                self.loans[lid] = int(data.get("outstanding", 0))
        elif ev == "reminder":
            self.log(f"Mahnung {data.get('level')} der Zentralbank zu Kredit #{lid}", agent="chef", level="warning")
        elif ev == "insolvency":
            self.loans.pop(lid, None)
            self.log(f"Insolvenzmeldung der Zentralbank zu Kredit #{lid}", agent="chef", level="error")

    def _pay_profit_tax(self, acc: dict[str, Any], reserved_buy: int) -> None:
        """Täglich ein Anteil des Überschusses über dem Startkapital an die Stadtkassen."""
        cities = self.config.cities
        excess = acc["balance"] - reserved_buy - self.loan_debt - max(self.firm.start_capital, 1)
        tax = int(excess * self.config.profit_tax)
        if not cities or tax <= 0:
            return
        total_citizens = sum(c.citizens for c in cities) or 1
        paid = 0
        for i, c in enumerate(cities):
            share = tax - paid if i == len(cities) - 1 else int(tax * c.citizens / total_citizens)
            if share > 0:
                self.send(m.T_TRANSFER, {"from": self.firm.id, "to": c.id, "amount": share, "memo": "Gewinnsteuer",
                                              "purpose": "steuer"})
                paid += share
        self.log(f"Gewinnsteuer {eur(tax)} an die Städte gezahlt", agent="chef")

    # --- Rückblick und Ideen ---------------------------------------------------
    def _profit_day(self) -> int:
        if len(self.history) < 2:
            return 0
        t0, b0, i0 = self.history[0]
        t1, b1, i1 = self.history[-1]
        return (b1 - b0) + (i1 - i0)

    def _context(self, acc: dict[str, Any]) -> FirmContext:
        allowed = list(acc.get("recipes", []))
        products = {self.config.recipes[r].product for r in allowed if r in self.config.recipes}
        return FirmContext(
            tick=self.tick, firm_id=self.firm.id, firm_name=self.firm.name, balance=acc["balance"],
            holdings=dict(acc["holdings"]), capacity=int(acc.get("labor_facility", acc.get("labor_capacity", 0))),
            utilization=self.utilization, allowed=allowed, prices=dict(self.prices), market=dict(self.market),
            sales_rate={g: self.sales.rate(g, self.tick) for g in products},
            sell_through={g: self.sell_through.get(g, 0.5) for g in products},
            profit_day=self._profit_day(), wage=self.wage, goals=self.memory.goals,
            lessons=self.memory.recent("lessons"), events=[e["title"] for e in self.events],
            applicants=int((acc.get("labor") or {}).get("applicants", 0)),
            employees=int((acc.get("labor") or {}).get("employees", 0)),
            slots=int((acc.get("labor") or {}).get("slots", 0)), debt=self.loan_debt)

    def _start_review(self, ctx: FirmContext) -> None:
        """Rückblick des Chefs. Mit Modell über den Denk-Planer (Hintergrund-Thread, Budget; ohne Budget oder bei
        Fehler gilt die Regel-Strategie), ohne Modell oder mit async_reviews=False sofort."""
        if self._review_pending:
            return
        if self.async_reviews and self.strategist.name != "regeln":
            fallback = getattr(self.strategist, "fallback", None) or RuleStrategist(self.config)
            self._review_pending = True
            self.thinker.submit("rueckblick", self.firm.id, Job(
                run=lambda: self.strategist.review(ctx), fallback=lambda: fallback.review(ctx),
                apply=self._on_review))
        else:
            self._review_result = self.strategist.review(ctx)

    def _on_review(self, review: Review, _source: str) -> None:
        self._review_pending = False
        self._review_result = review

    def _apply_review(self) -> None:
        review, self._review_result = self._review_result, None
        if review is None:
            return
        self.last_review = review
        self.memory.note(review.note, self.tick)
        self.memory.set_goals(review.goals)
        self.log(f"Rückblick ({review.source}): {review.note}", agent="chef")
        # Preisgefühl einmalig als Anstoß übernehmen
        for g, f in review.price_bias.items():
            if g in self.prices_ask:
                self.prices_ask[g] = max(1, int(self.prices_ask[g] * f))
        self.memory.set_price_bias(review.price_bias)
        for idea in review.ideas:
            if idea.get("credit") and idea.get("kind") == "investment":
                self._finance_investment(idea)
                continue
            self._send_idea(idea)

    def _send_idea(self, idea: dict[str, Any]) -> None:
        payload = {k: v for k, v in idea.items() if k not in ("reason", "credit")}
        self.send(m.T_IDEA, {"account": self.firm.id, "agent": "chef", **payload},
                  on_result=self._idea_result(idea))

    def _finance_investment(self, idea: dict[str, Any]) -> None:
        """Investition auf Kredit: erst die Zentralbank fragen, bei Zusage die Idee (Kapazität) beim Master einreichen."""
        if self.tick < self._next_credit:
            return
        self._next_credit = self.tick + CREDIT_COOLDOWN
        cost = int(idea.get("labor", 1)) * self.config.investment_cost_per_labor

        def answer(res: dict[str, Any]) -> None:
            self._credit_answer(res)
            if res.get("approved") and int(res.get("amount", 0)) >= cost:
                self._send_idea(idea)
            elif res.get("approved"):
                self.log("Kredit für die Investition fiel zu klein aus, Kapazität bleibt", agent="chef")
        self.send(m.T_APPLY_CREDIT, {"kind": "firma", "account": self.firm.id, "amount": cost, "term_days": 45,
                                     "purpose": f"Investition: {idea.get('title', 'Kapazität')}"}, on_result=answer)
        self.log(f"Investition auf Kredit: {eur(cost)} beantragt ({idea.get('reason', '')})", agent="chef")

    def _idea_result(self, idea: dict[str, Any]):
        def done(res: dict[str, Any]) -> None:
            if res.get("accepted"):
                self.idea_spend += int(res.get("cost", 0))
                self.memory.lesson(f"Idee '{idea.get('title')}' umgesetzt: {res.get('reason')}", self.tick)
            else:
                self.memory.lesson(f"Idee '{idea.get('title')}' abgelehnt: {res.get('reason')}", self.tick)
        return done

    # --- Meldung an die Leitstelle ---------------------------------------------
    def _report(self, acc: dict[str, Any]) -> None:
        if self.tick % REVIEW_EVERY == 0:
            self.log(f"Tagesbilanz: Umsatz {eur(self.revenue_day)}, Gewinn {eur(self._profit_day())}, "
                     f"Kontostand {eur(acc['balance'])}", agent="chef")
            self.revenue_day = 0
        tasks = [f"Chef: {'angehalten' if self.chef_paused else (self.memory.goals or ['plant'])[0]}"]
        tasks += [f"{w.label}: {w.current}" for w in self.workers]
        if self.offered or self.prices_ask:
            tasks.append("Preise: " + ", ".join(
                f"{self.config.goods[g].name} {eur(p)}" for g, p in sorted(self.prices_ask.items())))
        self.send(m.T_STATUS, {
            "tasks": tasks, "agents": self.agent_names(), "brain": self.strategist.name, "people": self.people(),
            "goals": self.memory.goals, "utilization": round(self.utilization, 2),
            "labor": {"employees": (acc.get("labor") or {}).get("employees", 0),
                      "slots": (acc.get("labor") or {}).get("slots", 0), "wage_per_tick": self.wage_worker},
            "profit_day": self._profit_day(), "prices": dict(self.prices_ask),
            "sell_through": {g: round(v, 2) for g, v in self.sell_through.items()},
            "ideas": [{"title": i.get("title"), "kind": i.get("kind")} for i in (self.last_review.ideas
                                                                                if self.last_review else [])],
        })
