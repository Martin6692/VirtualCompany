"""Stadt-Knoten: verbindet die Stadt-Engine mit dem Master.

Ein Knoten kann mehrere Städte betreuen (alle Städte mit demselben node-Namen
in welt.toml, normalerweise der Stadt-PC mit drei Städten).

Ablauf bei jeder Kontenmeldung des Masters:
1. Börsen der Bürger mit dem Haushaltskonto abgleichen. Neues Geld auf dem Konto
   sind Löhne der Firmen: Steuer an die Stadtkasse, Rest an die Beschäftigten.
2. Arbeitslosengeld aus der Stadtkasse auszahlen.
3. Bürger verbrauchen Vorräte (consume).
4. Bürger mit Bedarf bieten am Markt (order).
"""

from __future__ import annotations

import logging
from typing import Any

from virtualcompany.city.engine import Batch, CityEngine
from virtualcompany.common import messages as m
from virtualcompany.common.config import CityConfig, Config
from virtualcompany.master.broker import Broker
from virtualcompany.nodes.base import NodeBase, eur

log = logging.getLogger(__name__)
BATCH_KEEP_TICKS = 4
FOUND_CHANCE = 0.25       # Chance je Stadt und Prüfung (alle 24 Ticks), dass ein Bürger eine Firma gründen will
FOUND_MIN_SAVINGS = 0.2   # Anteil des Startkapitals, den der Gründer mindestens selbst mitbringt


class CityState:
    """Eine Stadt samt Buchhaltung zum Master."""

    def __init__(self, city: CityConfig, engine: CityEngine):
        self.city = city
        self.engine = engine
        self.batches: dict[int, tuple[int, Batch]] = {}   # Order-ID -> (Tick, Batch)
        self.last_status: dict[str, Any] = {}
        self.labor_active = False      # der Master führt Arbeitsverträge für diese Stadt


class CityNode(NodeBase):
    role = "city"

    def __init__(self, broker: Broker, node_id: str, config: Config, seed: int | None = None, llm=None):
        super().__init__(broker, node_id, config, llm=llm)
        self.cities = {c.id: CityState(c, CityEngine(c, config, seed)) for c in config.cities
                       if c.node == node_id}
        if not self.cities:
            raise ValueError(f"In der Konfiguration gibt es keine Stadt für den Knoten '{node_id}'")
        self.vacancies: list[dict[str, Any]] = []     # freie Firmenplätze (Insolvenz), vom Master gemeldet
        self.min_capital = 0
        self._found_next = 0                           # frühester Tick der nächsten Gründungsüberlegung

    # --- Zeit ------------------------------------------------------------------
    def on_tick(self, data: dict[str, Any]) -> None:
        if self.paused:
            return
        for st in self.cities.values():
            st.engine.tick_needs(self.sim_time)
            for oid in [o for o, (t, _) in st.batches.items() if self.tick - t > BATCH_KEEP_TICKS]:
                del st.batches[oid]
        self._maybe_found()

    # --- Neugründung nach Insolvenz --------------------------------------------
    def on_vacancy(self, data: dict[str, Any]) -> None:
        self.vacancies = list(data.get("slots", []))
        self.min_capital = int(data.get("min_capital", 0))

    def _maybe_found(self) -> None:
        """Ein Bürger mit Idee (ein Gut, das am Markt fehlt) und Kredit-Bereitschaft gründet im freien Platz.
        Er bringt Ersparnisse mit; den Rest bittet er als Kredit an (ohne Bank gibt es keinen: dann zählt
        nur, was er selbst hat)."""
        if not self.vacancies or self.tick < self._found_next or self.min_capital <= 0:
            return
        self._found_next = self.tick + 24
        for st in self.cities.values():
            e = st.engine
            if e.rng.random() > FOUND_CHANCE or not e.citizens:
                continue
            founder = max(e.rng.sample(e.citizens, min(8, len(e.citizens))), key=lambda c: c.cash)
            savings = int(founder.cash * 0.9)
            if savings < self.min_capital * FOUND_MIN_SAVINGS:
                continue
            wanted = [g for g in self.config.goods.values() if g.need]
            missing = [g for g in wanted if not (self.market.get(g.id) or {}).get("best_ask")] or wanted
            if not missing:
                continue
            good = e.rng.choice(missing)
            founder.cash -= savings
            loan = max(0, self.min_capital - savings)
            surname = founder.name.split()[-1]

            def done(res: dict[str, Any], c=founder, amount=savings, who=founder.name, what=good.name) -> None:
                if res.get("ok"):
                    self.vacancies = [v for v in self.vacancies if v.get("firm") != res.get("firm")]
                    self.log(f"{who} gründet eine Firma ({what}), Platz {res.get('firm')}")
                else:
                    c.cash += amount            # Gründung abgelehnt: Ersparnisse zurück
            self.send(m.T_FOUND_FIRM, {"city": st.city.id, "citizen": founder.id, "name": f"{surname} {good.name}",
                                       "product": good.id, "savings": savings, "loan": loan}, on_result=done)
            return

    def on_reset(self) -> None:
        for cid, st in list(self.cities.items()):
            self.cities[cid] = CityState(st.city, CityEngine(st.city, self.config))
        self.log("Stadt zurückgesetzt")

    # --- Gespräche ---------------------------------------------------------------
    def persona(self, agent: str):
        """Kennung eines Bürgers: b.<stadt>.<nummer>"""
        parts = agent.split(".")
        if len(parts) != 3 or parts[0] != "b" or not parts[2].isdigit():
            return None
        st = self.cities.get(parts[1])
        c = st.engine.by_id(int(parts[2])) if st else None
        return st.engine.persona(c, self.sim_time, st.city.name) if c else None

    # --- Lohnabrechnung des Masters --------------------------------------------
    def on_payroll(self, data: dict[str, Any]) -> None:
        st = self.cities.get(data.get("city", ""))
        if st is None or self.paused:
            return
        st.labor_active = True
        e = st.engine
        e.set_employment({int(k): v for k, v in data["employed"].items()},
                         {int(k): v for k, v in data.get("wages", {}).items()})
        e.credit_payroll({int(k): v for k, v in data["paid"].items()})

    # --- Kontenmeldung: die eigentliche Arbeit ---------------------------------
    def on_accounts(self, accounts: dict[str, dict[str, Any]]) -> None:
        status: dict[str, Any] = {"cities": {}, "tasks": [], "citizens": 0}
        for st in self.cities.values():
            hh = accounts.get(st.city.households_account)
            treasury = accounts.get(st.city.id)
            if hh is None or treasury is None:
                continue
            self._run_city(st, hh, treasury)
            mine = self._report(st, hh)
            status["cities"][st.city.id] = mine
            status["citizens"] += mine["citizens"]
            status["tasks"] += [f"{st.city.name}: {mine['tasks'][0]}, {mine['tasks'][1]}"]
        if status["cities"]:
            self.send(m.T_STATUS, status)

    def _run_city(self, st: CityState, hh: dict[str, Any], treasury: dict[str, Any]) -> None:
        e, city = st.engine, st.city
        hh_acc = city.households_account
        e.init_wealth(hh["balance"])
        e.reconcile_goods(hh["holdings"])

        # 1. Geld abgleichen. Mit Arbeitsmarkt kommen Löhne einzeln vom Master (payroll) und die
        #    Steuer behält der Master ein; übrig bleibt nur Unerklärtes. Ohne Arbeitsmarkt (Demo-Firma)
        #    gilt jeder Geldeingang als Lohn, der anteilig verteilt und besteuert wird.
        delta = hh["balance"] - e.wallet_sum()
        tax = 0
        if st.labor_active:
            if delta > 0:
                e.gift(delta)
            elif delta < 0:
                e.scale_wallets(hh["balance"])
        elif delta >= 0:
            tax, _net = e.distribute_wages(delta)
            if tax > 0:
                self._take(e, tax)
                self.send(m.T_TRANSFER, {"from": hh_acc, "to": city.id, "amount": tax, "memo": "Lohnsteuer"})
        else:
            e.scale_wallets(hh["balance"])

        # 2. Arbeitslosengeld und Überschuss der Stadtkasse
        cash = treasury["balance"]
        benefit = e.pay_benefits(cash)
        if benefit > 0:
            self.send(m.T_TRANSFER, {"from": city.id, "to": hh_acc, "amount": benefit,
                                     "memo": "Arbeitslosengeld"})
        payout = e.surplus_payout(cash - benefit, city.treasury)
        if payout > 0:
            self.send(m.T_TRANSFER, {"from": city.id, "to": hh_acc, "amount": payout,
                                     "memo": "Rückzahlung Überschuss"})

        # 2b. Arbeitslose bewerben sich
        people = e.applicants()
        if people:
            self.send(m.T_APPLY, {"city": city.id, "people": people})

        # 3. Verbrauch
        for good, qty in e.consume().items():
            self.send(m.T_CONSUME, {"account": hh_acc, "good": good, "qty": qty, "memo": "Verbrauch"})

        # 4. Einkauf
        reserved = sum(o["remaining"] * o["limit"] for o in hh.get("open_orders", []))
        free = hh["balance"] - tax - reserved
        for batch in e.plan(self.prices, self.demand, self.sim_time, free):
            self.send(m.T_ORDER, {"account": hh_acc, "good": batch.good, "side": "buy", "qty": batch.qty,
                                  "limit": batch.limit, "ttl": 1},
                      on_result=self._order_result(st, batch))


    @staticmethod
    def _take(e: CityEngine, amount: int) -> None:
        """Steuer aus den Börsen der Beschäftigten nehmen (sie wurde vorher brutto gutgeschrieben)."""
        e.scale_wallets(e.wallet_sum() - amount)

    def _order_result(self, st: CityState, batch: Batch):
        def done(res: dict[str, Any]) -> None:
            if res.get("ok") and "order" in res:
                batch.order_id = int(res["order"]["id"])
                st.batches[batch.order_id] = (self.tick, batch)
        return done

    # --- Marktrückmeldungen ----------------------------------------------------
    def on_fill(self, fill: dict[str, Any]) -> None:
        for st in self.cities.values():
            if fill["account"] != st.city.households_account or fill["side"] != "buy":
                continue
            entry = st.batches.get(int(fill["order_id"]))
            if entry is not None:
                st.engine.apply_fill(entry[1], int(fill["qty"]), int(fill["price"]))
            else:
                st.engine.apply_unattributed_fill(fill["good"], int(fill["qty"]), int(fill["price"]))

    def on_order_closed(self, order: dict[str, Any], reason: str) -> None:
        for st in self.cities.values():
            if order["account"] == st.city.households_account:
                st.batches.pop(int(order["id"]), None)

    # --- Meldungen an den Master -----------------------------------------------
    def _report(self, st: CityState, hh: dict[str, Any]) -> dict[str, Any]:
        e, city = st.engine, st.city
        stats = e.stats()
        hours = self.config.minutes_per_tick / 60
        if self.tick and int(self.tick * hours) % 24 == 0 and st.last_status.get("_day") != self.tick:
            self.log(f"{city.name}: {stats['employed']}/{stats['citizens']} in Arbeit, Stimmung "
                     f"{stats['mood']:.0f}/100, Haushaltskasse {eur(hh['balance'])}, "
                     f"{sum(stats['consumed_today'].values())} Einheiten verbraucht")
            quitters = e.quit_some() if st.labor_active else []
            if quitters:
                self.send(m.T_QUIT, {"city": city.id, "ids": quitters})
            e.day_reset(labor_market=st.labor_active)
            st.last_status["_day"] = self.tick
        for text in e.notables(self.tick):
            self.log(text, level="warn")
        needs = ", ".join(f"{n} {v:.0f}" for n, v in stats["needs"].items())
        return {
            "tasks": [f"{stats['employed']} von {stats['citizens']} in Arbeit",
                      f"Stimmung {stats['mood']:.0f} von 100",
                      f"Bedürfnisse Ø: {needs}",
                      f"Ø Geld {eur(stats['cash_avg'])}"],
            "citizens": stats["citizens"], "stats": stats, "sample": e.sample(5), "city": city.id,
            "people": e.cast(self.sim_time, city.name),
        }
