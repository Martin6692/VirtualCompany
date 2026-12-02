"""Stadt-Engine: regelbasierte Bürger mit Bedürfnissen, Geld und Arbeit.

Keine KI pro Bürger. Jeder Bürger hat
- Bedürfnisse (Pegel 0 = satt … 100 = dringend), die mit der Zeit steigen,
- eine Geldbörse und einen kleinen Vorrat,
- Eigenschaften (Sparsamkeit, Appetit, Geschick), die ihn von anderen unterscheiden,
- einen Arbeitsstatus.

Pro Tick: Bedürfnisse steigen, Vorräte werden verbraucht, wer hungrig/durstig …
ist und Geld hat, bietet am Markt. Nachfrage-Faktoren des Masters (Krise, Boom)
verändern, wie schnell Bürger kaufen.

Diese Datei kennt weder Redis noch den Master; sie ist reine Logik und deshalb
einfach zu testen. Die Verbindung zum Master steht in virtualcompany/city/node.py.

Geld: Die Geldbörsen der Bürger sind eine Unterbuchhaltung des Haushaltskontos
im Ledger. Der Knoten gleicht sie bei jeder Kontenmeldung ab.
"""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from virtualcompany.city.mind import CityMind
from virtualcompany.city.life import LifeModel
from virtualcompany.common.config import CityConfig, Config
from virtualcompany.common.persona import (FIRST_NAMES, LAST_NAMES, Persona, hobby_of, home_of, occupation_of,
                                           pick_last_name)

SLEEP_FROM, SLEEP_TO = 23, 6      # Stunden, in denen niemand einkauft
MAX_UNITS_PER_TICK = 6            # so viel kauft ein Bürger pro Bedürfnis und Tick höchstens
EMA_TICKS = 24.0                  # Glättung des Lohneinkommens für die Beschäftigung
START_EMPLOYMENT = 0.85           # Annahme beim ersten Start
SHIFT_FACTOR = 3.0                # ein Arbeitsplatz arbeitet 8 von 24 Stunden: 3 Beschäftigte je Arbeitseinheit
VERBS = {"hunger": "essen", "energie": "nutzen", "freizeit": "genießen", "kleidung": "anziehen", "genuss": "genießen",
         "imbiss": "essen", "waerme": "heizen", "information": "lesen", "hausrat": "benutzen"}
PRICE_TIERS = 4                   # so viele Preisstufen pro Gut und Tick


@dataclass
class Citizen:
    id: int
    name: str
    skill: float                  # Geschick: bestimmt Lohnanteil
    thrift: float                 # Sparsamkeit 0.6 (verschwenderisch) … 1.4 (sparsam)
    appetite: float               # Bedürfnisse steigen schneller/langsamer
    job_rank: float               # Reihenfolge, in der Bürger Arbeit bekommen
    cash: int = 0
    needs: dict[str, float] = field(default_factory=dict)
    stock: dict[str, int] = field(default_factory=dict)
    employed: bool = False
    income: int = 0               # Summe aller Einnahmen (Cent)
    spent: int = 0                # Summe aller Ausgaben (Cent)
    desperate_ticks: int = 0      # Ticks mit einem Pegel >= 95
    wage: int = 0                 # aktueller Lohn je Tick (Cent), 0 = ohne Arbeit
    employer: str = ""           # Firma, bei der er arbeitet
    doing: str = ""              # letzte besondere Tätigkeit (essen, einkaufen ...)
    doing_tick: int = -99

    def mood(self, weights: dict[str, float]) -> float:
        """Zufriedenheit 0 (am Boden) … 100 (alles gestillt)."""
        total = sum(weights.values()) or 1.0
        return 100.0 - sum(self.needs.get(n, 0.0) * w for n, w in weights.items()) / total


@dataclass
class Demand:
    citizen: Citizen
    good: str
    qty: int
    limit: int
    urgency: float
    filled: int = 0

    @property
    def remaining(self) -> int:
        return self.qty - self.filled


@dataclass
class Batch:
    """Eine Kauforder am Markt, hinter der mehrere Bürger stehen."""
    good: str
    limit: int
    demands: list[Demand]
    order_id: int | None = None

    @property
    def qty(self) -> int:
        return sum(d.qty for d in self.demands)

    @property
    def remaining(self) -> int:
        return sum(d.remaining for d in self.demands)


class CityEngine:
    def __init__(self, city: CityConfig, config: Config, seed: int | None = None):
        self.city = city
        self.config = config
        self.rng = random.Random(city.id if seed is None else seed)
        self.needs = config.needs
        # Bedürfnis -> Güter, die es stillen
        self.need_goods: dict[str, list[str]] = {}
        for g in config.goods.values():
            if g.need in self.needs:
                self.need_goods.setdefault(g.need, []).append(g.id)
        self.weights = {n: self.needs[n].weight for n in self.need_goods}

        self.citizens: list[Citizen] = [self._make_citizen(i) for i in range(city.citizens)]
        self._index: dict[int, Citizen] = {c.id: c for c in self.citizens}
        self.life = LifeModel(self, random.Random(f"{city.id}:{seed}:life"))      # Alter, Haushalte, Familie
        self.life.bootstrap(config.start_time)
        ranks = sorted(self.citizens, key=lambda c: c.job_rank)
        self._by_rank = ranks
        self.initialized = False
        workers = sum(1 for c in self.citizens if self.life.is_worker(c.id))     # nur Erwachsene im Arbeitsalter
        self.income_ema = START_EMPLOYMENT * workers * config.reference_wage / SHIFT_FACTOR
        self.jobs = 0
        self._apply_jobs(round(START_EMPLOYMENT * workers))
        self.clock = 0                    # Zähler der Ticks dieser Engine
        self.consumed_today: dict[str, int] = {}
        self.bought_today: dict[str, int] = {}
        self.spent_today = 0
        self._noted: dict[int, int] = {}
        self.minds = CityMind(self)       # Bürger-Geist (city/mind.py): Gedächtnis, Gefühle, Beziehungen

    # --- Stand sichern und laden (Stichtag, Savegame) --------------------------
    STATE_VERSION = 1

    def to_state(self) -> dict[str, Any]:
        """Der ganze Zustand der Stadt als JSON-fähiges Wörterbuch: jeder Bürger mit Geldbörse, Vorrat,
        Bedürfnissen, Arbeitgeber und Eigenschaften, dazu Tageszähler und Zufallszustand."""
        version, internal, gauss = self.rng.getstate()
        return {
            "version": self.STATE_VERSION,
            "citizens": [asdict(c) for c in self.citizens],
            "initialized": self.initialized, "income_ema": self.income_ema, "jobs": self.jobs,
            "clock": self.clock, "consumed_today": dict(self.consumed_today),
            "bought_today": dict(self.bought_today), "spent_today": self.spent_today,
            "noted": {str(k): v for k, v in self._noted.items()},
            "rng": [version, list(internal), gauss],
            "minds": self.minds.to_state(),
            "life": self.life.to_state(),
        }

    def load_state(self, state: dict[str, Any]) -> None:
        """Zustand aus to_state() übernehmen (ersetzt die Bürger durch die gespeicherten)."""
        if int(state.get("version", 0)) != self.STATE_VERSION:
            raise ValueError(f"unbekannte Version des Stadtstands: {state.get('version')!r}")
        known = {f for f in Citizen.__dataclass_fields__}
        self.citizens = [Citizen(**{k: v for k, v in d.items() if k in known}) for d in state["citizens"]]
        for c in self.citizens:
            c.needs = {n: float(c.needs.get(n, 0.0)) for n in self.needs}
        self._by_rank = sorted(self.citizens, key=lambda c: c.job_rank)
        self._index = {c.id: c for c in self.citizens}
        self.initialized = bool(state["initialized"])
        self.income_ema = float(state["income_ema"])
        self.jobs = int(state["jobs"])
        self.clock = int(state["clock"])
        self.consumed_today = {k: int(v) for k, v in state.get("consumed_today", {}).items()}
        self.bought_today = {k: int(v) for k, v in state.get("bought_today", {}).items()}
        self.spent_today = int(state.get("spent_today", 0))
        self._noted = {int(k): int(v) for k, v in state.get("noted", {}).items()}
        version, internal, gauss = state["rng"]
        self.rng.setstate((version, tuple(internal), gauss))
        if state.get("life"):
            self.life.from_state(state["life"])
        if state.get("minds"):
            self.minds.from_state(state["minds"])

    @classmethod
    def from_state(cls, city: CityConfig, config: Config, state: dict[str, Any]) -> "CityEngine":
        """Eine Stadt mit genau den gespeicherten Bürgern (gleiches Geld, gleiche Vorräte) statt neuer."""
        engine = cls.__new__(cls)
        engine.city, engine.config = city, config
        engine.rng = random.Random(0)
        engine.needs = config.needs
        engine.need_goods = {}
        for g in config.goods.values():
            if g.need in engine.needs:
                engine.need_goods.setdefault(g.need, []).append(g.id)
        engine.weights = {n: engine.needs[n].weight for n in engine.need_goods}
        engine.citizens, engine._by_rank = [], []
        engine.consumed_today, engine.bought_today, engine.spent_today, engine._noted = {}, {}, 0, {}
        engine._index = {}
        engine.life = LifeModel(engine, random.Random(f"{city.id}:life"))
        engine.minds = CityMind(engine)
        engine.load_state(state)
        return engine

    # --- Aufbau ----------------------------------------------------------------
    def _make_citizen(self, i: int) -> Citizen:
        r = self.rng
        c = Citizen(
            id=i + 1, name=f"{r.choice(FIRST_NAMES)} {pick_last_name(r, self.city.tags)}",
            skill=round(r.uniform(0.8, 1.4), 2), thrift=round(r.uniform(0.6, 1.4), 2),
            appetite=round(r.uniform(0.8, 1.2), 2), job_rank=r.random())
        c.needs = {n: round(r.uniform(0, 40), 1) for n in self.needs}
        return c

    def init_wealth(self, total: int) -> None:
        """Ersparnisse zufällig, aber nicht extrem ungleich auf die Bürger verteilen."""
        if self.initialized or not self.citizens:
            return
        weights = [self.rng.lognormvariate(0, 0.5) for _ in self.citizens]
        s = sum(weights)
        for c, w in zip(self.citizens, weights):
            c.cash = int(total * w / s)
        self._fix_rounding(total)
        self.initialized = True

    def _fix_rounding(self, total: int) -> None:
        rest = total - self.wallet_sum()
        if rest and self.citizens:
            self.citizens[0].cash += rest

    # --- Zeit ------------------------------------------------------------------
    @staticmethod
    def asleep(sim_time: datetime) -> bool:
        return sim_time.hour >= SLEEP_FROM or sim_time.hour < SLEEP_TO

    def tick_needs(self, sim_time: datetime) -> None:
        self.clock += 1
        h = self.config.minutes_per_tick / 60.0
        sleeping = self.asleep(sim_time)
        for c in self.citizens:
            for n, spec in self.needs.items():
                f = 0.5 if sleeping and n in ("hunger", "freizeit") else 1.0
                c.needs[n] = min(100.0, c.needs[n] + spec.rise_per_hour * h * c.appetite * f)
            if max(c.needs.values(), default=0) >= 95:
                c.desperate_ticks += 1
            else:
                c.desperate_ticks = 0
        self.minds.on_tick(sim_time)

    # --- Verbrauch -------------------------------------------------------------
    def consume(self) -> dict[str, int]:
        """Bürger verbrauchen, was sie haben, wenn das Bedürfnis den Auslöser erreicht."""
        used: dict[str, int] = {}
        for c in self.citizens:
            for n, goods in self.need_goods.items():
                spec = self.needs[n]
                level = c.needs[n]
                if level < spec.trigger * 0.8:
                    continue
                for g in goods:
                    have = c.stock.get(g, 0)
                    if have <= 0:
                        continue
                    units = min(have, max(1, int(level // spec.relief_per_unit)))
                    c.stock[g] = have - units
                    c.doing, c.doing_tick = f"{self.config.goods[g].name} {VERBS.get(n, 'nutzen')}", self.clock
                    level = max(0.0, level - units * spec.relief_per_unit)
                    used[g] = used.get(g, 0) + units
                    if level < spec.trigger * 0.5:
                        break
                c.needs[n] = level
        for g, q in used.items():
            self.consumed_today[g] = self.consumed_today.get(g, 0) + q
        return used

    # --- Einkauf planen --------------------------------------------------------
    def plan(self, prices: dict[str, int], factors: dict[str, float], sim_time: datetime,
             free_cash: int) -> list[Batch]:
        if self.asleep(sim_time) or free_cash <= 0:
            return []
        demands: list[Demand] = []
        for c in self.citizens:
            reserved = 0
            for n, goods in self.need_goods.items():
                spec = self.needs[n]
                good = max(goods, key=lambda g: spec.relief_per_unit / max(1, prices.get(g, self._base(g))))
                f = max(0.2, float(factors.get(good, 1.0)))
                level = c.needs[n]
                if level < spec.trigger / f:
                    continue
                have = sum(c.stock.get(g, 0) for g in goods) * spec.relief_per_unit
                deficit = level - have
                if deficit <= 0:
                    continue
                ref = max(1, prices.get(good, self._base(good)))
                urgency = level / 100.0
                frac = 1.0 if level >= 85 else min(1.0, 0.35 * c.thrift * f)
                limit = max(1, int(ref * (1.0 + 0.05 + 0.45 * urgency)))
                budget = int((c.cash - reserved) * frac)
                qty = min(MAX_UNITS_PER_TICK, math.ceil(deficit / spec.relief_per_unit), budget // limit)
                if qty <= 0:
                    continue
                reserved += qty * limit
                c.doing, c.doing_tick = f"{self.config.goods[good].name} kaufen gehen", self.clock
                demands.append(Demand(c, good, qty, limit, urgency))

        # Reicht das Haushaltskonto nicht für alle Gebote, fallen die weniger dringenden weg.
        total = sum(d.qty * d.limit for d in demands)
        if total > free_cash:
            demands.sort(key=lambda d: -d.urgency)
            kept, used = [], 0
            for d in demands:
                cost = d.qty * d.limit
                if used + cost <= free_cash:
                    kept.append(d)
                    used += cost
            demands = kept
        return self._batches(demands)

    def _base(self, good: str) -> int:
        return self.config.goods[good].base_price

    @staticmethod
    def _batches(demands: list[Demand]) -> list[Batch]:
        by_good: dict[str, list[Demand]] = {}
        for d in demands:
            by_good.setdefault(d.good, []).append(d)
        batches: list[Batch] = []
        for good, items in by_good.items():
            items.sort(key=lambda d: (-d.urgency, d.citizen.id))
            size = max(1, math.ceil(len(items) / PRICE_TIERS))
            for i in range(0, len(items), size):
                chunk = items[i:i + size]
                # Das niedrigste Limit der Gruppe: so zahlt niemand mehr als sein eigenes Limit.
                batches.append(Batch(good, min(d.limit for d in chunk), chunk))
        return batches

    # --- Abrechnung ------------------------------------------------------------
    def apply_fill(self, batch: Batch, qty: int, price: int) -> int:
        """Ein Teil der Order wurde ausgeführt. Gibt die tatsächlich verteilte Menge zurück."""
        left = qty
        for d in batch.demands:
            if left <= 0:
                break
            q = min(d.remaining, left)
            if q <= 0:
                continue
            self._receive(d.citizen, d.good, q, price)
            d.filled += q
            left -= q
        return qty - left

    def apply_unattributed_fill(self, good: str, qty: int, price: int) -> None:
        """Ware ohne bekannte Bestellung (z. B. nach einem Neustart): an die Bedürftigsten."""
        spec = self.needs.get(self.config.goods[good].need or "")
        key = (lambda c: -c.needs.get(spec.id, 0)) if spec else (lambda c: c.id)
        for c in sorted(self.citizens, key=key):
            if qty <= 0:
                break
            self._receive(c, good, 1, price)
            qty -= 1

    def _receive(self, c: Citizen, good: str, qty: int, price: int) -> None:
        cost = min(c.cash, qty * price)
        c.cash -= cost
        c.spent += cost
        c.stock[good] = c.stock.get(good, 0) + qty
        c.doing, c.doing_tick = f"{qty}× {self.config.goods[good].name} einkaufen", self.clock
        self.spent_today += cost
        self.bought_today[good] = self.bought_today.get(good, 0) + qty

    def wallet_sum(self) -> int:
        """Taschengeld aller Bürger plus Haushaltskonten (zusammen die Unterbuchhaltung des Haushaltskontos)."""
        return sum(c.cash for c in self.citizens) + self.life.household_total()

    def scale_wallets(self, actual: int) -> None:
        """Die Börsen passen nicht zum Konto: alle anteilig angleichen (Haushaltskonten zuerst unverändert)."""
        hh = self.life.household_total()
        if actual < hh:                                  # selten: auch die Haushaltskonten kürzen
            for h in self.life.households.values():
                h.balance = int(h.balance * actual / hh) if hh else 0
            hh = self.life.household_total()
        pockets = sum(c.cash for c in self.citizens)
        target = actual - hh
        if pockets <= 0:
            for c in self.citizens:
                c.cash = target // max(1, len(self.citizens))
        else:
            for c in self.citizens:
                c.cash = int(c.cash * target / pockets)
        self._fix_rounding(actual)

    def reconcile_goods(self, holdings: dict[str, int]) -> None:
        """Die Vorräte der Bürger dürfen nie größer sein als das Lager des Haushaltskontos."""
        for g in {g for c in self.citizens for g in c.stock}:
            held = holdings.get(g, 0)
            total = sum(c.stock.get(g, 0) for c in self.citizens)
            if total > held:
                over = total - held
                for c in sorted(self.citizens, key=lambda c: -c.stock.get(g, 0)):
                    take = min(over, c.stock.get(g, 0))
                    c.stock[g] = c.stock.get(g, 0) - take
                    over -= take
                    if over <= 0:
                        break

    # --- Arbeit und Einkommen --------------------------------------------------
    def _apply_jobs(self, n: int) -> None:
        workers = [c for c in self._by_rank if self.life.is_worker(c.id)]      # Kinder und Rentner arbeiten nicht
        n = max(0, min(len(workers), n))
        self.jobs = n
        for c in self._by_rank:
            c.employed = False
        for c in workers[:n]:
            c.employed = True

    # --- Arbeitsmarkt (Master) -------------------------------------------------
    def set_employment(self, employed: dict[int, str], wages: dict[int, int]) -> None:
        """Der Master hat die Arbeitsverträge bestimmt: Beschäftigung folgt ihnen."""
        for c in self.citizens:
            firm = employed.get(c.id)
            c.employed = firm is not None
            c.employer = firm or ""
            c.wage = wages.get(c.id, 0) if firm else 0
        self.jobs = len(employed)

    def credit_payroll(self, paid: dict[int, int]) -> int:
        """Netto-Löhne, die der Master bereits aufs Haushaltskonto überwiesen hat."""
        by_id = {c.id: c for c in self.citizens}
        total = 0
        for cid, net in paid.items():
            c = by_id.get(cid)
            if c is not None and net > 0:
                c.cash += net
                c.income += net
                total += net
        return total

    def min_wage(self, c: Citizen) -> int:
        """Ab welchem Lohn ein Arbeitsloser eine Stelle annimmt (je Tick, Cent)."""
        benefit = self.config.reference_wage * self.config.unemployment_benefit / SHIFT_FACTOR
        poor = c.cash < benefit * 24
        return max(1, int(benefit * (1.0 + 0.3 * c.thrift) * (0.5 if poor else 1.0)))

    def applicants(self) -> list[dict[str, Any]]:
        return [{"id": c.id, "min_wage": self.min_wage(c), "skill": c.skill} for c in self.unemployed()]

    def quit_some(self, share: float = 0.03) -> list[int]:
        """Einige Beschäftigte kündigen (Jobwechsel), damit der Arbeitsmarkt in Bewegung bleibt."""
        workers = self.employed()
        k = int(len(workers) * share + self.rng.random())
        ids = [c.id for c in self.rng.sample(workers, min(k, len(workers)))] if workers else []
        for c in self.citizens:
            if c.id in ids:
                c.employed, c.employer, c.wage = False, "", 0
        return ids

    def gift(self, amount: int) -> None:
        """Unerklärtes Geld auf dem Haushaltskonto gleichmäßig verteilen."""
        self._credit(self.citizens, amount, weighted=False)

    def employed(self) -> list[Citizen]:
        return [c for c in self.citizens if c.employed]

    def unemployed(self) -> list[Citizen]:
        return [c for c in self.citizens if not c.employed and self.life.is_worker(c.id)]

    def distribute_wages(self, gross: int) -> tuple[int, int]:
        """Lohneingang auf die Beschäftigten verteilen. Gibt (Steuer, Netto) zurück."""
        self.income_ema += (gross - self.income_ema) / EMA_TICKS
        wage = max(1, self.config.reference_wage)
        self._apply_jobs(math.ceil(self.income_ema / wage * SHIFT_FACTOR - 0.25))
        tax = int(gross * self.config.income_tax)
        net = gross - tax
        workers = self.employed()
        if not workers:
            workers = list(self.citizens)  # Lohn ohne bekannte Beschäftigte: an alle
        self._credit(workers, net, weighted=True)
        return tax, net

    def _credit(self, people: list[Citizen], amount: int, weighted: bool) -> None:
        if amount <= 0 or not people:
            return
        weights = [c.skill if weighted else 1.0 for c in people]
        s = sum(weights)
        given = 0
        for c, w in zip(people, weights):
            share = int(amount * w / s)
            c.cash += share
            c.income += share
            given += share
        people[0].cash += amount - given
        people[0].income += amount - given

    def pay_benefits(self, treasury: int) -> int:
        """Arbeitslosengeld und Rente (und Kindergeld, `[life] child_benefit`) aus der Stadtkasse. Gibt die
        ausgezahlte Summe zurück."""
        idle = self.unemployed() + self.life.retirees()           # Rente wie Arbeitslosengeld
        share = self.life.cfg.child_benefit if self.life.enabled else 0.0
        kids = [c for c in self.citizens if self.life.stage(c.id) in ("kind", "schule")] if share > 0 else []
        each = int(self.config.reference_wage * self.config.unemployment_benefit / SHIFT_FACTOR)
        kid_each = int(each * share)
        want = each * len(idle) + kid_each * len(kids)
        total = min(want, max(0, treasury))
        if total <= 0:
            return 0
        kid_total = total * kid_each * len(kids) // want
        self._credit(idle, total - kid_total, weighted=False)
        self._credit(kids, kid_total, weighted=False)
        return total

    def surplus_payout(self, treasury: int, reserve: int) -> int:
        """Ist die Stadtkasse über ihrer Reserve, gibt sie einen Teil des Überschusses zurück."""
        extra = int((treasury - reserve) * 0.01)
        if extra <= 0:
            return 0
        self._credit(self.citizens, extra, weighted=False)
        return extra

    # --- Auswertung ------------------------------------------------------------
    def churn(self, share: float = 0.06) -> None:
        """Stellenwechsel: jeden Tag verlieren/finden einige Bürger Arbeit, damit niemand dauerhaft draußen bleibt."""
        k = max(1, int(len(self.citizens) * share))
        for c in self.rng.sample(self.citizens, min(k, len(self.citizens))):
            c.job_rank = self.rng.random()
        self._by_rank = sorted(self.citizens, key=lambda c: c.job_rank)
        self._apply_jobs(self.jobs)

    def life_day(self, sim_time: datetime) -> list[int]:
        """Einmal je Weltag: Lebenslauf (Alter, Tod, Familie, Umzug). Gibt Bürger zurück, die ihre Stelle verlieren."""
        return self.life.daily(sim_time)

    def release(self, c: Citizen) -> None:
        """Bürger verliert seine Stelle (Rente, Tod, Umzug)."""
        c.employed, c.employer, c.wage = False, "", 0

    def add_citizen(self, cid: int, name: str, skill: float = 1.0, thrift: float = 1.0, appetite: float | None = None,
                    cash: int = 0, needs: dict[str, float] | None = None) -> Citizen:
        """Neuer Bürger (Geburt, Zuzug). Sein Geld kommt von außen und ist schon auf dem Haushaltskonto."""
        r = self.rng
        c = Citizen(id=cid, name=name, skill=skill, thrift=thrift,
                    appetite=appetite if appetite is not None else round(r.uniform(0.8, 1.2), 2),
                    job_rank=r.random(), cash=cash)
        c.needs = dict(needs) if needs else {n: round(r.uniform(0, 20), 1) for n in self.needs}
        self.citizens.append(c)
        self._index[cid] = c
        self._by_rank = sorted(self.citizens, key=lambda x: x.job_rank)
        return c

    def remove_citizen(self, cid: int) -> None:
        c = self._index.pop(cid, None)
        if c is not None:
            self.citizens.remove(c)
            self._by_rank = [x for x in self._by_rank if x.id != cid]
            self._noted.pop(cid, None)
            self.minds.minds.pop(cid, None)                       # Kopf und offene Entscheidungen mit ihm
            self.minds.pending = [r for r in self.minds.pending if r.citizen != cid]

    def day_reset(self, labor_market: bool = False) -> None:
        self.minds.on_day()
        if not labor_market:
            self.churn()
        self.consumed_today = {}
        self.bought_today = {}
        self.spent_today = 0

    def stats(self) -> dict[str, Any]:
        n = max(1, len(self.citizens))
        mood = sum(c.mood(self.weights) for c in self.citizens) / n
        need_avg = {k: round(sum(c.needs.get(k, 0) for c in self.citizens) / n, 1) for k in self.need_goods}
        cash = sorted(c.cash for c in self.citizens)
        return {
            "citizens": len(self.citizens),
            "employed": len(self.employed()),
            "unemployment": round(1 - len(self.employed()) / n, 3),
            "mood": round(mood, 1),
            "needs": need_avg,
            "cash_total": sum(cash),
            "cash_avg": sum(cash) // n,
            "cash_median": cash[len(cash) // 2] if cash else 0,
            "desperate": sum(1 for c in self.citizens if c.desperate_ticks >= 1),
            "bought_today": dict(self.bought_today),
            "consumed_today": dict(self.consumed_today),
            "spent_today": self.spent_today,
            "life": self.life.stats(),
        }

    def notables(self, tick: int) -> list[str]:
        """Besondere Momente für das Log (und später für ein Sprachmodell als Erzähler)."""
        out: list[str] = []
        for c in self.citizens:
            if c.desperate_ticks in (24, 72) and self._noted.get(c.id) != c.desperate_ticks:
                self._noted[c.id] = c.desperate_ticks
                days = c.desperate_ticks // 24
                out.append(f"{c.name} ({'ohne Arbeit' if not c.employed else 'in Arbeit'}) leidet seit "
                           f"{days} Tag{'en' if days > 1 else ''} große Not")
        return out[:3]

    def sample(self, k: int = 8) -> list[dict[str, Any]]:
        """Einige Bürger für die Anzeige (die mit der größten Not zuerst)."""
        worst = sorted(self.citizens, key=lambda c: c.mood(self.weights))[:k]
        return [{"id": c.id, "name": c.name, "employed": c.employed, "cash": c.cash,
                 "mood": round(c.mood(self.weights)), "needs": {n: round(v) for n, v in c.needs.items()}}
                for c in worst]


    @classmethod
    def restore(cls, city: CityConfig, config: Config, state: dict[str, Any]) -> "CityEngine":
        return cls.from_state(city, config, state)

    # --- Gespräche ---------------------------------------------------------------
    def by_id(self, cid: int) -> Citizen | None:
        return self._index.get(cid)

    def firm_name(self, firm_id: str) -> str:
        return next((f.name for f in self.config.firms if f.id == firm_id), firm_id)

    def activity(self, c: Citizen, sim_time: datetime) -> str:
        """Was der Bürger gerade tut."""
        if self.clock - c.doing_tick <= 1 and c.doing:
            return c.doing
        hour = sim_time.hour
        if self.asleep(sim_time):
            return "schlafen"
        if c.employed and sim_time.weekday() < 5 and 8 <= hour < 17:
            return f"arbeiten bei {self.firm_name(c.employer)}" if c.employer else "arbeiten"
        if not c.employed:
            return "Arbeit suchen" if 8 <= hour < 16 else "ausruhen"
        return "Feierabend genießen" if hour >= 17 else "für den Tag fertigmachen"

    @staticmethod
    def _level(v: float) -> str:
        return "satt" if v < 25 else "ein bisschen" if v < 50 else "ziemlich" if v < 80 else "sehr"

    def occupation(self, c: Citizen) -> str:
        """Berufsbezeichnung nach dem, was die Firma des Bürgers herstellt."""
        firm = next((f for f in self.config.firms if f.id == c.employer), None)
        products = [self.config.recipes[r].product for r in (firm.recipes if firm else ()) if r in self.config.recipes]
        return occupation_of(self.city.id, c.id, products)

    def persona(self, c: Citizen, sim_time: datetime, city_name: str) -> Persona:
        eur = lambda cents: f"{cents / 100:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")
        mood = c.mood(self.weights)
        activity = self.activity(c, sim_time)
        job = (f"Ich arbeite bei {self.firm_name(c.employer)} und verdiene {eur(c.wage * 24 // 3)} am Tag."
               if c.employed and c.employer else "Ich habe gerade keine Arbeit und suche eine Stelle.")
        beruf = self.occupation(c) if c.employed and c.employer else ""
        if beruf:
            job = f"Ich arbeite als {beruf}. " + job
        strasse, viertel = home_of(self.city.id, c.id, self.city.tags)
        hobby = hobby_of(self.city.id, c.id)
        needs = {n: self._level(v) for n, v in c.needs.items()}
        facts = [f"Ich heiße {c.name} und wohne in {city_name}, {strasse} im Viertel {viertel}.", job,
                 f"In meiner Freizeit mache ich gern: {hobby}.",
                 f"Mein Geld: {eur(c.cash)}." + (" Ich gehe sparsam damit um." if c.thrift > 1.15 else
                                                  " Ich gebe gern Geld aus." if c.thrift < 0.85 else ""),
                 "Meine Stimmung: " + ("gut" if mood >= 70 else "so lala" if mood >= 45 else "schlecht") + ".",
                 "Hunger: " + needs.get("hunger", "?") + "; Energiebedarf: " + needs.get("energie", "?") +
                 "; Lust auf Freizeit: " + needs.get("freizeit", "?") + "; Kleidung: " + needs.get("kleidung", "?") + ".",
                 "Vorräte zu Hause: " + (", ".join(f"{q}× {self.config.goods[g].name}" for g, q in c.stock.items() if q > 0)
                                         or "nichts")]
        topics = {
            "tun": f"Gerade bin ich dabei: {activity}.",
            "geld": f"Ich habe {eur(c.cash)}. " + job,
            "arbeit": job,
            "essen": f"Mein Hunger ist {needs.get('hunger', '?')}. " + (f"Ich habe noch {c.stock.get('brot', 0)} Brot zu Hause."
                                                                         if 'brot' in c.stock else ""),
            "stimmung": "Mir geht es " + ("gut." if mood >= 70 else "so lala." if mood >= 45 else "nicht gut."),
            "wohnen": f"Ich wohne in {city_name}, {strasse}, im Viertel {viertel}.",
            "hobby": f"Am Feierabend und am Wochenende macht mir {hobby} am meisten Spaß.",
            "preis": "Ich achte auf die Preise, " + ("denn ich muss sparen." if c.thrift > 1.15 else "aber ich gönne mir gern etwas."),
        }
        extra_facts, extra_topics = self.minds.persona_extras(c)
        facts += extra_facts
        topics = {**extra_topics, **topics}
        return Persona(f"b.{self.city.id}.{c.id}", c.name, f"Bürger von {city_name}", activity, facts, topics)

    def cast(self, sim_time: datetime, city_name: str, n: int = 10) -> list[dict[str, Any]]:
        """Die ersten Bewohner für die Anzeige, mit ihrer aktuellen Tätigkeit."""
        out = []
        for c in self.citizens[:n]:
            card = self.persona(c, sim_time, city_name).card()
            card["mood"] = round(c.mood(self.weights))
            out.append(card)
        return out
