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

from virtualcompany.city import life
from virtualcompany.city.engine import Batch, CityEngine
from virtualcompany.city.outcomes import apply_outcomes
from virtualcompany.city.social import SocialEngine
from virtualcompany.common import messages as m
from virtualcompany.common.config import CityConfig, Config
from virtualcompany.master.broker import Broker
from virtualcompany.nodes.base import NodeBase, eur

log = logging.getLogger(__name__)
BATCH_KEEP_TICKS = 4
FOUND_CHANCE = 0.25       # Chance je Stadt und Prüfung (alle 24 Ticks), dass ein Bürger eine Firma gründen will
FOUND_MIN_SAVINGS = 0.1   # Anteil des Startkapitals, den der Gründer mindestens selbst mitbringt
FOUND_SAMPLE = 20         # so viele zufällige Bürger werden angeschaut; der mit dem meisten Bargeld gründet


class CityState:
    """Eine Stadt samt Buchhaltung zum Master."""

    def __init__(self, city: CityConfig, engine: CityEngine):
        self.city = city
        self.engine = engine
        self.batches: dict[int, tuple[int, Batch]] = {}   # Order-ID -> (Tick, Batch)
        self.last_status: dict[str, Any] = {}
        self.labor_active = False      # der Master führt Arbeitsverträge für diese Stadt
        self.social = SocialEngine(city.id, city.name, llm=None, tags=city.tags)
        self.firm_ctx: dict[str, Any] = {}   # Firmen laut Lohnabrechnung: Name, Durchschnittslohn
        self.prefer: dict[int, tuple[str, int]] = {}   # Bürger -> (empfohlene Firma, gültig bis Tick), nach Jobwechsel


class CityNode(NodeBase):
    role = "city"

    def __init__(self, broker: Broker, node_id: str, config: Config, seed: int | None = None, llm=None,
                 state: dict[str, Any] | None = None, bench: dict[str, Any] | None = None,
                 background_thinking: bool = True):
        super().__init__(broker, node_id, config, llm=llm, bench=bench, background_thinking=background_thinking)
        self.seed = seed
        self.cities = {c.id: CityState(c, CityEngine(c, config, seed)) for c in config.cities
                       if c.node == node_id}
        for st in self.cities.values():
            self._wire(st)
        if not self.cities:
            raise ValueError(f"In der Konfiguration gibt es keine Stadt für den Knoten '{node_id}'")
        self.vacancies: list[dict[str, Any]] = []     # freie Firmenplätze (Insolvenz), vom Master gemeldet
        self.min_capital = 0
        self._found_next = 0                           # frühester Tick der nächsten Gründungsüberlegung
        if state:
            self.load_state(state)

    def _wire(self, st: CityState) -> None:
        """Bürger-Geist und Gespräche der Stadt an Modell und Denk-Planer des Knotens hängen."""
        st.social.llm = self.llm
        st.social.thinker = self.thinker
        mind = st.engine.minds
        mind.llm, mind.thinker = self.llm, self.thinker
        mind.think_per_hour = float(self.thinker.budget_per_hour)

    # --- Stand (Stichtag, Savegame) ----------------------------------------------
    def to_state(self) -> dict[str, Any]:
        return {"version": 1, "cities": {
            cid: {"engine": st.engine.to_state(), "labor_active": st.labor_active,
                  "day": st.last_status.get("_day"), "social": st.social.to_state()}
            for cid, st in self.cities.items()}}

    def load_state(self, state: dict[str, Any]) -> None:
        """Gleiche Bürger mit gleichem Geld statt Neuerzeugung. Städte ohne Stand fangen neu an."""
        saved = (state or {}).get("cities", {})
        for cid, st in self.cities.items():
            s = saved.get(cid)
            st.batches.clear()
            st.last_status = {}
            if s:
                st.engine = CityEngine.from_state(st.city, self.config, s["engine"])
                st.labor_active = bool(s.get("labor_active", False))
                if s.get("social"):
                    st.social.from_state(s["social"])
                if s.get("day") is not None:
                    st.last_status["_day"] = s["day"]
            else:
                st.engine = CityEngine(st.city, self.config, self.seed)
                st.labor_active = False
            st.prefer.clear()
            self._wire(st)

    # --- Zeit ------------------------------------------------------------------
    def on_tick(self, data: dict[str, Any]) -> None:
        if self.paused:
            return
        for st in self.cities.values():
            st.engine.minds.think_per_hour = float(self.thinker.budget_per_hour)
            st.engine.tick_needs(self.sim_time)
            self._social_step(st)
            for oid in [o for o, (t, _) in st.batches.items() if self.tick - t > BATCH_KEEP_TICKS]:
                del st.batches[oid]
        self._maybe_found()

    def on_thought(self) -> None:
        """Nach dem Denk-Planer: Entscheidungen der Bürger ausführen (Umzug, Kredit, Kind, Gründung, Jobwechsel)."""
        for st in self.cities.values():
            apply_outcomes(self, st)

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
            founder = max(e.rng.sample(e.citizens, min(FOUND_SAMPLE, len(e.citizens))), key=lambda c: c.cash)
            if self.found_firm_for(st, founder):
                return

    def found_firm_for(self, st: CityState, founder) -> bool:
        """Ein Bürger gründet in einem freien Platz (Ersparnisse plus Kredit). False, wenn kein Platz frei ist,
        er zu wenig Geld hat oder nichts am Markt fehlt; sonst ist die Anfrage an den Master raus."""
        if not self.vacancies or self.min_capital <= 0:
            return False
        e = st.engine
        savings = int(founder.cash * 0.9)
        if savings < self.min_capital * FOUND_MIN_SAVINGS:
            return False
        wanted = [g for g in self.config.goods.values() if g.need]
        missing = [g for g in wanted if not (self.market.get(g.id) or {}).get("best_ask")] or wanted
        if not missing:
            return False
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
        return True

    # --- Gespräche untereinander (city/social.py) ----------------------------------
    def _social_ctx(self, st: CityState) -> dict[str, Any]:
        prices = {g.id: {"name": g.name, "last": self.prices[g.id], "ref": g.base_price}
                  for g in self.config.goods.values() if self.prices.get(g.id) and g.base_price}
        return {"firms": st.firm_ctx, "prices": prices}

    def _social_step(self, st: CityState) -> None:
        try:
            st.social.step(self.tick, self.sim_time, st.engine.citizens, self._social_ctx(st))
            items = st.social.take_outbox()
            if items:
                self.send(m.T_GOSSIP, {"from_city": st.city.id, "items": items})
        except Exception:                      # Geplauder darf die Stadt nie anhalten
            log.exception("Gespräche in %s fehlgeschlagen", st.city.id)

    def on_gossip(self, data: dict[str, Any]) -> None:
        st = self.cities.get(str(data.get("to_city", "")))
        if st is not None and not self.paused:
            st.social.receive_gossip(list(data.get("items", [])), st.engine.citizens, self.tick, self.sim_time)

    def social_state(self) -> dict[str, Any]:
        return {cid: st.social.to_state() for cid, st in self.cities.items()}

    def restore_social(self, state: dict[str, Any]) -> None:
        for cid, d in state.items():
            if cid in self.cities:
                self.cities[cid].social.from_state(d)

    def on_reset(self) -> None:
        for cid, st in list(self.cities.items()):
            self.cities[cid] = CityState(st.city, CityEngine(st.city, self.config))
            self._wire(self.cities[cid])
        self.log("Stadt zurückgesetzt")

    # --- Gespräche ---------------------------------------------------------------
    def persona(self, agent: str):
        """Kennung eines Bürgers: b.<stadt>.<nummer>"""
        parts = agent.split(".")
        if len(parts) != 3 or parts[0] != "b" or not parts[2].isdigit():
            return None
        st = self.cities.get(parts[1])
        c = st.engine.by_id(int(parts[2])) if st else None
        if not c:
            return None
        p = st.engine.persona(c, self.sim_time, st.city.name)
        p.facts += st.social.talk_facts(c.id)
        p.topics["gespraech"] = st.social.talk_summary(c.id)
        return p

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
        wages: dict[str, list[int]] = {}
        for cid, firm in data["employed"].items():
            wages.setdefault(firm, []).append(int(data.get("wages", {}).get(cid, 0)))
        st.firm_ctx = {f: {"name": e.firm_name(f), "boss": f"der Chef von {e.firm_name(f)}",
                           "wage": sum(w) / len(w) if w else 0, "hiring": True} for f, w in wages.items()}

    # --- Zentralbank: Bürgerkredite --------------------------------------------
    def request_credit(self, city_id: str, cid: int, amount: int, term_days: int = 14, purpose: str = "") -> None:
        """Ein Bürger beantragt einen Kredit. Bei Zusage landet das Geld in seiner Börse
        (das Haushaltskonto hat der Master schon aufgefüllt)."""
        st = self.cities.get(city_id)
        c = st.engine.by_id(cid) if st else None
        if c is None:
            return

        def done(res: dict[str, Any]) -> None:
            if res.get("approved"):
                c.cash += int(res["amount"])
        self.send(m.T_APPLY_CREDIT, {"kind": "buerger", "city": city_id, "cid": cid, "amount": int(amount),
                                     "term_days": term_days, "purpose": purpose, "wealth": c.cash}, on_result=done)

    def on_credit_result(self, data: dict[str, Any]) -> None:
        """Raten werden vom Master vom Haushaltskonto eingezogen; hier folgt die Börse des Bürgers."""
        if data.get("kind") != "buerger":
            return
        st = self.cities.get(str(data.get("city", "")))
        c = st.engine.by_id(int(data.get("cid", -1))) if st else None
        if c is not None and data.get("event") in ("installment", "paid_off"):
            c.cash = max(0, c.cash - int(data.get("amount", 0)))

    def on_migrants(self, data: dict[str, Any]) -> None:
        life.on_migrants(self, data)          # Zuzug: Bürger-Übergabe vom Master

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
        life.node_step(self, st)             # Erbe ohne Erben, Vermögensmeldung an den Master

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
                self.send(m.T_TRANSFER, {"from": hh_acc, "to": city.id, "amount": tax, "memo": "Lohnsteuer",
                                                "purpose": "steuer"})
        else:
            e.scale_wallets(hh["balance"])

        # 2. Arbeitslosengeld und Überschuss der Stadtkasse
        cash = treasury["balance"]
        benefit = e.pay_benefits(cash)
        if benefit > 0:
            self.send(m.T_TRANSFER, {"from": city.id, "to": hh_acc, "amount": benefit,
                                     "memo": "Arbeitslosengeld", "purpose": "buergergeld"})
        payout = e.surplus_payout(cash - benefit, city.treasury)
        if payout > 0:
            self.send(m.T_TRANSFER, {"from": city.id, "to": hh_acc, "amount": payout,
                                     "memo": "Rückzahlung Überschuss"})

        # 2b. Arbeitslose bewerben sich
        people = e.applicants()
        by_id = {c.id: c for c in e.citizens}
        for pr in people:                      # Jobtipps aus Gesprächen: gezielt und etwas genügsamer bewerben
            hint = st.social.application_hint(by_id[pr["id"]])
            if hint:
                pr["prefer"] = hint["prefer"]
                pr["min_wage"] = max(1, int(pr["min_wage"] * hint["wage_factor"]))
        for pr in people:                      # nach einem Jobwechsel: bevorzugt die empfohlene Firma
            pref = st.prefer.get(pr["id"])
            if pref and self.tick <= pref[1]:
                pr.setdefault("prefer", pref[0])
        for cid in [i for i, (_f, until) in st.prefer.items() if self.tick > until or
                    (by_id.get(i) is not None and by_id[i].employed)]:
            del st.prefer[cid]
        if people:
            self.send(m.T_APPLY, {"city": city.id, "people": people})

        # 3. Verbrauch
        for good, qty in e.consume().items():
            self.send(m.T_CONSUME, {"account": hh_acc, "good": good, "qty": qty, "memo": "Verbrauch"})

        # 4. Einkauf
        reserved = sum(o["remaining"] * o["limit"] for o in hh.get("open_orders", []))
        free = hh["balance"] - tax - reserved
        for batch in e.plan(self.prices, self.demand_by_city.get(city.id, self.demand), self.sim_time, free):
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
            if st.labor_active:
                swayed = st.social.job_changers(e.employed(), self._social_ctx(st))
                for c in e.citizens:
                    if c.id in swayed:
                        c.employed, c.employer, c.wage = False, "", 0
                quitters += [i for i in swayed if i not in quitters]
            quitters += [i for i in e.minds.quitters() if i not in quitters]   # eigene Entscheidung (Bürger-Geist)
            if quitters:
                self.send(m.T_QUIT, {"city": city.id, "ids": quitters})
            life.node_day(self, st, e.life_day(self.sim_time))     # Lebenslauf: Alter, Tod, Familie, Umzug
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
            "people": e.cast(self.sim_time, city.name, self.config.status_people), "social": dict(st.social.stats),
        }
