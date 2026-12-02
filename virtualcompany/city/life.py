"""Lebenslauf und Haushalte einer Stadt.

Jeder Bürger der Stadt-Engine ist zugleich eine Person mit Geschlecht, Geburtstag, Eltern,
Partner und Haushalt. Einmal am Weltag (CityEngine.life_day) passiert:

1. Altern: Kindheit, Schule, Arbeitsalter, Rente. Wer in Rente geht, verliert seine Stelle.
2. Krankheit und Tod (Alterssterblichkeit nach Gompertz, Krankheit, Säuglingssterblichkeit).
   Beim Tod wird das Taschengeld vererbt (Partner, Kinder, Eltern, Geschwister, Haushalt).
3. Partnerschaft und Trennung (Haushalte werden zusammengelegt oder geteilt).
4. Geburten, Auszug der jungen Erwachsenen.
5. Geld im Haushalt: Erwachsene legen einen Teil ihres Taschengelds ins Haushaltskonto,
   das Haushaltskonto füllt zu knappes Taschengeld (Kinder, Rentner, Arbeitslose) auf.
6. Umzug eines Haushalts in eine andere Stadt (der Master prüft, ob es dort einen PC gibt).

Geld: Der Haushaltskonto-Stand und das Taschengeld (Citizen.cash) sind zusammen die Unterbuchhaltung
des Ledger-Kontos `<stadt>:haushalte`. Jede Buchung hier verschiebt nur Geld zwischen diesen
Konten (oder zur Stadtkasse über `escheat`), also bleibt die Summe aller Konten 0.

Diese Datei kennt weder Redis noch den Master. Die Verbindung steht in `node_day`/`node_step`/
`on_migrants` am Ende der Datei, die der Stadt-Knoten aufruft.
"""

from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from virtualcompany.common import messages as m

if TYPE_CHECKING:
    from virtualcompany.city.engine import Citizen, CityEngine

DAYS = 365
MAX_CATCHUP_DAYS = 400
MAX_PARTNER_GAP = 10          # größter Altersunterschied eines Paares
MAX_PARTNER_AGE = 80

KIND, SCHULE, ARBEIT, RENTE = "kind", "schule", "arbeit", "rente"


def daily_p(annual: float) -> float:
    """Jahres-Wahrscheinlichkeit -> Tages-Wahrscheinlichkeit."""
    if annual <= 0:
        return 0.0
    if annual >= 1:
        return 1.0
    return 1.0 - (1.0 - annual) ** (1.0 / DAYS)


@dataclass
class Person:
    id: int                       # gleich der Bürger-ID in der Stadt-Engine
    sex: str                      # "m" | "w"
    birth: int                    # Tag der Geburt als Ordinalzahl (date.toordinal)
    household: int
    partner: int | None = None
    parents: tuple[int, ...] = ()
    sick_days: int = 0

    def to_state(self) -> dict[str, Any]:
        return {"id": self.id, "sex": self.sex, "birth": self.birth, "household": self.household,
                "partner": self.partner, "parents": list(self.parents), "sick_days": self.sick_days}

    @classmethod
    def from_state(cls, d: dict[str, Any]) -> "Person":
        return cls(int(d["id"]), str(d["sex"]), int(d["birth"]), int(d["household"]),
                   None if d.get("partner") is None else int(d["partner"]),
                   tuple(int(x) for x in d.get("parents", ())), int(d.get("sick_days", 0)))


@dataclass
class Household:
    id: int
    name: str
    balance: int = 0              # Haushaltskonto (Cent)
    members: list[int] = field(default_factory=list)
    no_move_until: int = 0        # Ordinalzahl: vorher kein Umzug (nach abgelehntem Umzug)

    def to_state(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "balance": self.balance, "members": list(self.members),
                "no_move_until": self.no_move_until}

    @classmethod
    def from_state(cls, d: dict[str, Any]) -> "Household":
        return cls(int(d["id"]), str(d["name"]), int(d.get("balance", 0)),
                   [int(x) for x in d.get("members", ())], int(d.get("no_move_until", 0)))


class LifeModel:
    def __init__(self, engine: "CityEngine", rng: random.Random | None = None):
        self.engine = engine
        self.cfg = engine.config.life
        self.rng = rng or random.Random(f"{engine.city.id}:life")
        self.persons: dict[int, Person] = {}
        self.households: dict[int, Household] = {}
        self.next_household = 1
        self.next_person = 1
        self.today = 0                         # Ordinalzahl des letzten bearbeiteten Weltags
        self.escheat = 0                       # Erbe ohne Erben/Erbschaftssteuer, geht an die Stadtkasse
        self.events: deque[str] = deque(maxlen=200)
        self.graveyard: deque[dict[str, Any]] = deque(maxlen=50)
        self.outbox: list[dict[str, Any]] = []  # Umzüge, die der Knoten dem Master meldet
        self.counters: dict[str, int] = {"births": 0, "deaths": 0, "couples_formed": 0, "separations": 0,
                                         "moves_out": 0, "moves_in": 0, "illnesses": 0}
        self.deaths_by_cause: dict[str, int] = {}

    # --- Auskunft ----------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self.cfg.enabled

    def age(self, p: Person | int) -> int:
        p = p if isinstance(p, Person) else self.persons[p]
        return max(0, (self.today - p.birth) // DAYS)

    def stage(self, cid: int) -> str:
        p = self.persons.get(cid)
        if p is None or not self.enabled:
            return ARBEIT
        a = self.age(p)
        return KIND if a < self.cfg.school_age else SCHULE if a < self.cfg.work_age \
            else ARBEIT if a < self.cfg.retirement_age else RENTE

    def is_worker(self, cid: int) -> bool:
        return self.stage(cid) == ARBEIT

    def retirees(self) -> list["Citizen"]:
        return [c for c in self.engine.citizens if self.stage(c.id) == RENTE]

    def household_total(self) -> int:
        return sum(h.balance for h in self.households.values())

    def household_of(self, cid: int) -> Household | None:
        p = self.persons.get(cid)
        return self.households.get(p.household) if p else None

    def family_wealth(self, household_id: int) -> int:
        h = self.households[household_id]
        return h.balance + sum(self.engine.by_id(i).cash for i in h.members if self.engine.by_id(i))

    def describe(self, cid: int) -> dict[str, Any]:
        """Familienangaben zu einem Bürger (für Gespräche und Anzeige)."""
        p = self.persons.get(cid)
        if p is None:
            return {}
        h = self.households[p.household]
        name = lambda i: self.engine.by_id(i).name if self.engine.by_id(i) else "?"
        kids = [i for i, q in self.persons.items() if cid in q.parents]
        return {"age": self.age(p), "stage": self.stage(cid), "sex": p.sex, "household": h.id,
                "household_name": h.name, "partner": name(p.partner) if p.partner else None,
                "parents": [name(i) for i in p.parents if i in self.persons],
                "children": [name(i) for i in kids], "sick": p.sick_days > 0,
                "household_size": len(h.members)}

    def stats(self) -> dict[str, Any]:
        stages = {KIND: 0, SCHULE: 0, ARBEIT: 0, RENTE: 0}
        for cid in self.persons:
            stages[self.stage(cid)] += 1
        n = max(1, len(self.persons))
        return {"households": len(self.households), "avg_household": round(len(self.persons) / max(1, len(self.households)), 2),
                "stages": stages, "avg_age": round(sum(self.age(p) for p in self.persons.values()) / n, 1),
                "sick": sum(1 for p in self.persons.values() if p.sick_days > 0),
                "couples": sum(1 for p in self.persons.values() if p.partner) // 2,
                "household_money": self.household_total(), **self.counters,
                "deaths_by_cause": dict(self.deaths_by_cause)}

    def snapshot_rows(self) -> list[dict[str, Any]]:
        """Haushaltskonten und Taschengeld je Person für die Zentralbank-Sicht des Masters."""
        cid = self.engine.city.id
        rows = []
        for h in self.households.values():
            rows.append({"id": f"{cid}:h{h.id}", "kind": "household", "name": h.name,
                         "household": f"{cid}:h{h.id}", "balance": h.balance})
        for p in self.persons.values():
            c = self.engine.by_id(p.id)
            rows.append({"id": f"{cid}:p{p.id}", "kind": "person", "name": c.name if c else str(p.id),
                         "household": f"{cid}:h{p.household}", "balance": c.cash if c else 0})
        return rows

    def drain_events(self) -> list[str]:
        out = list(self.events)
        self.events.clear()
        return out

    def take_escheat(self) -> int:
        amount, self.escheat = self.escheat, 0
        return amount

    def take_outbox(self) -> list[dict[str, Any]]:
        out, self.outbox = self.outbox, []
        return out

    # --- Aufbau ------------------------------------------------------------------
    def bootstrap(self, start: datetime) -> None:
        """Alter, Paare und Familien für die vorhandenen Bürger erzeugen."""
        r, cfg = self.rng, self.cfg
        self.today = start.toordinal()
        cits = self.engine.citizens
        self.next_person = max((c.id for c in cits), default=0) + 1
        span = cfg.start_age_max - cfg.start_age_min
        for c in cits:
            age = cfg.start_age_min + int(span * r.betavariate(1.5, 1.7))
            self.persons[c.id] = Person(c.id, r.choice("mw"), self.today - age * DAYS - r.randrange(DAYS), 0)
        adults = [p for p in self.persons.values() if self.age(p) >= cfg.leave_home_age]
        kids = sorted((p for p in self.persons.values() if self.age(p) < cfg.leave_home_age),
                      key=lambda p: -self.age(p))
        r.shuffle(adults)
        used: set[int] = set()
        for p in adults:
            if p.id in used:
                continue
            used.add(p.id)
            mate = None
            if self.age(p) <= MAX_PARTNER_AGE and r.random() < cfg.start_couple_share:
                mate = next((q for q in adults if q.id not in used and q.sex != p.sex
                             and abs(self.age(q) - self.age(p)) <= 8 and self.age(q) <= MAX_PARTNER_AGE), None)
            h = self._new_household(p)
            if mate:
                used.add(mate.id)
                p.partner, mate.partner = mate.id, p.id
                self._move_person(mate, h)
        homes = [h for h in self.households.values()]
        for k in kids:
            ka = self.age(k)
            fits = [h for h in homes if self._adults(h) and len([i for i in h.members if self.age(self.persons[i]) < cfg.leave_home_age]) < cfg.max_children
                    and any(ka + cfg.birth_age_min <= self.age(self.persons[i]) <= ka + cfg.birth_age_max
                            for i in self._adults(h))]
            pool = fits or [h for h in homes if self._adults(h)]
            if not pool:
                self._new_household(k)
                continue
            h = r.choice(pool)
            self._move_person(k, h)
            k.parents = tuple(self._adults(h)[:2])
        for h in self.households.values():
            head = max((self.persons[i] for i in h.members), key=lambda p: (self.age(p), -p.id))
            last = self.engine.by_id(head.id).name.split()[-1]
            h.name = f"Familie {last}"
            for i in h.members:
                q = self.persons[i]
                if self.age(q) < cfg.leave_home_age and q.parents:
                    c = self.engine.by_id(i)
                    c.name = f"{c.name.split()[0]} {last}"

    def _new_household(self, first: Person | None = None) -> Household:
        h = Household(self.next_household, "Haushalt")
        self.next_household += 1
        self.households[h.id] = h
        if first is not None:
            self._move_person(first, h)
        return h

    def _move_person(self, p: Person, h: Household) -> None:
        old = self.households.get(p.household)
        if old is not None and p.id in old.members:
            old.members.remove(p.id)
        p.household = h.id
        if p.id not in h.members:
            h.members.append(p.id)

    def _adults(self, h: Household) -> list[int]:
        return [i for i in h.members if self.age(self.persons[i]) >= self.cfg.work_age]

    def _kids_of(self, pid: int) -> list[int]:
        return [i for i, q in self.persons.items() if pid in q.parents]

    def _is_kin(self, a: Person, b: Person) -> bool:
        return (a.id in b.parents or b.id in a.parents or bool(set(a.parents) & set(b.parents)))

    def _say(self, text: str) -> None:
        self.events.append(text)

    # --- Ein Weltag ---------------------------------------------------------------
    def daily(self, sim_time: datetime) -> list[int]:
        """Alle seit dem letzten Aufruf vergangenen Tage verarbeiten. Gibt Bürger zurück, die ihre Stelle verlieren."""
        if not self.enabled:
            return []
        day = sim_time.toordinal()
        leavers: list[int] = []
        n = 0
        while self.today < day and n < MAX_CATCHUP_DAYS:
            self.today += 1
            n += 1
            leavers += self._one_day()
        self.today = max(self.today, day)
        return sorted(set(leavers))

    def _one_day(self) -> list[int]:
        leavers: list[int] = []
        self._end_work(leavers)
        self._health(leavers)
        self._partnerships()
        self._separations()
        self._births()
        self._leave_home()
        self._pocket_money()
        self._moves(leavers)
        self._sync_minds()
        return leavers

    def _sync_minds(self) -> None:
        """Partner und Eltern/Kinder in den Bürger-Geist übertragen (Grundlage für Kind-/Umzugsentscheidungen);
        getrennte Paare werden dort zu Bekannten."""
        minds = getattr(self.engine, "minds", None)
        if minds is None:
            return
        for p in self.persons.values():
            if p.partner in self.persons and p.id < p.partner:
                m = minds.get(p.id)
                rel = m.relations.get(p.partner) if m is not None else None
                if rel is None or rel.kind != "partner":
                    minds.relate(p.id, p.partner, "partner", 60.0, 80.0)
            for par in p.parents:
                if par in self.persons:
                    m = minds.get(p.id)
                    if m is not None and par not in m.relations:
                        minds.relate(p.id, par, "familie", 60.0, 80.0)
            m = minds.minds.get(p.id)
            if m is not None:
                for oid, rel in m.relations.items():
                    if rel.kind == "partner" and p.partner != oid:
                        rel.kind, rel.affection = "bekannt", min(rel.affection, 0.0)

    def request_child(self, cid: int) -> int | None:
        """Wunsch eines Bürgers nach einem Kind (Entscheidung des Bürger-Geists): Das Paar bekommt eines, wenn
        Partner und Mutter (Alter, Kinderzahl) es zulassen. Gibt die neue Bürger-ID zurück (sonst None)."""
        p = self.persons.get(cid)
        if not self.enabled or p is None or p.partner not in self.persons:
            return None
        q = self.persons[p.partner]
        mom = p if p.sex == "w" else q if q.sex == "w" else None
        if mom is None or not self.cfg.birth_age_min <= self.age(mom) <= self.cfg.birth_age_max:
            return None
        if len([k for k in self._kids_of(mom.id) if k in self.persons]) >= self.cfg.max_children:
            return None
        kid = self._birth(mom, self.households[mom.household])
        minds = getattr(self.engine, "minds", None)
        if minds is not None:
            for par in (p.id, q.id):
                minds.relate(par, kid, "familie", 80.0, 90.0)
        return kid

    def _end_work(self, leavers: list[int]) -> None:
        for c in self.engine.citizens:
            if c.employed and not self.is_worker(c.id):       # Rente (oder zu jung)
                self.engine.release(c)
                leavers.append(c.id)

    # --- Gesundheit und Tod ----------------------------------------------------
    def _health(self, leavers: list[int]) -> None:
        cfg, r = self.cfg, self.rng
        for pid in sorted(self.persons):
            p = self.persons.get(pid)
            if p is None:
                continue
            age = self.age(p)
            q = cfg.infant_mortality if age < 1 else min(0.6, cfg.mortality_base * math.exp(cfg.mortality_growth * age))
            if r.random() < daily_p(q):
                self._die(p, "Alter" if age >= 65 else "Unfall", leavers)
                continue
            if p.sick_days > 0:
                p.sick_days -= 1
                continue
            if r.random() < daily_p(min(1.0, cfg.illness_per_year * (1 + age / 50))):
                self.counters["illnesses"] += 1
                p.sick_days = r.randint(3, max(3, cfg.illness_days))
                if r.random() < min(0.5, cfg.illness_death_chance * max(0.2, (age / 40) ** 2)):
                    self._die(p, "Krankheit", leavers)

    def _die(self, p: Person, cause: str, leavers: list[int]) -> None:
        """Person stirbt: Erbe verteilen, aus Haushalt und Stadt nehmen."""
        eng = self.engine
        c = eng.by_id(p.id)
        name = c.name if c else str(p.id)
        age = self.age(p)
        if c is not None:
            if c.employed:
                leavers.append(c.id)
            estate = c.cash
            c.cash = 0
            eng.remove_citizen(c.id)
        else:
            estate = 0
        h = self.households.get(p.household)
        del self.persons[p.id]
        if p.partner in self.persons:
            self.persons[p.partner].partner = None
        if h is not None:
            h.members.remove(p.id)
            if not h.members:                                  # letzter Bewohner: Haushaltskonto wird mitvererbt
                estate += h.balance
                del self.households[h.id]
        self._inherit(p, estate, h)
        self.counters["deaths"] += 1
        self.deaths_by_cause[cause] = self.deaths_by_cause.get(cause, 0) + 1
        self.graveyard.append({"name": name, "age": age, "cause": cause, "day": self.today})
        self._say(f"{name} ist mit {age} Jahren gestorben ({cause}).")
        if h is not None and h.id in self.households:
            self._fix_orphans(h)

    def _inherit(self, dead: Person, amount: int, h: Household | None) -> None:
        if amount <= 0:
            return
        tax = int(amount * self.cfg.inheritance_tax)
        self.escheat += tax
        amount -= tax
        alive = lambda ids: [i for i in ids if i in self.persons]
        kin = dead.partner and alive([dead.partner])
        kin = kin or alive(self._kids_of(dead.id)) or alive(dead.parents)
        if not kin:
            siblings = [i for i, q in self.persons.items() if set(q.parents) & set(dead.parents) and dead.parents]
            kin = siblings or (alive(h.members) if h is not None else [])
        kin = sorted(set(kin))
        if not kin or amount <= 0:
            self.escheat += amount                              # keine Erben: fällt an die Stadt
            return
        share = amount // len(kin)
        for i in kin:
            self.engine.by_id(i).cash += share
        self.engine.by_id(kin[0]).cash += amount - share * len(kin)
        names = ", ".join(self.engine.by_id(i).name for i in kin[:3])
        self._say(f"Erben: {names}{' u. a.' if len(kin) > 3 else ''}.")

    def _fix_orphans(self, h: Household) -> None:
        """Ein Haushalt nur mit Kindern kommt zu einem Haushalt mit Erwachsenen."""
        if self._adults(h):
            return
        hosts = [o for o in self.households.values() if o.id != h.id and self._adults(o)]
        if not hosts:
            return
        host = self.rng.choice(hosts)
        for i in list(h.members):
            self._move_person(self.persons[i], host)
        host.balance += h.balance
        del self.households[h.id]
        self._say(f"Die Kinder von {h.name} wachsen jetzt bei {host.name} auf.")

    # --- Partnerschaft ------------------------------------------------------------
    def _partnerships(self) -> None:
        cfg, r = self.cfg, self.rng
        p_day = daily_p(cfg.partner_chance_per_year)
        if p_day <= 0:
            return
        singles = [p for p in self.persons.values() if p.partner is None
                   and cfg.leave_home_age <= self.age(p) <= MAX_PARTNER_AGE]
        r.shuffle(singles)
        taken: set[int] = set()
        for p in singles:
            if p.id in taken or r.random() >= p_day:
                continue
            ap = self.age(p)
            mates = [q for q in singles if q.id not in taken and q.id != p.id and q.sex != p.sex
                     and abs(self.age(q) - ap) <= MAX_PARTNER_GAP and not self._is_kin(p, q)]
            if not mates:
                continue
            q = r.choice(mates)
            taken |= {p.id, q.id}
            self._form_couple(p, q)

    def _form_couple(self, a: Person, b: Person) -> None:
        for x in (a, b):
            h = self.households[x.household]
            kids = set(self._kids_of(x.id))
            others = [i for i in self._adults(h) if i != x.id and i not in kids]
            if others:                                          # wohnt bei Eltern/Verwandten: eigener Haushalt
                self._split_out(x)
        ha, hb = self.households[a.household], self.households[b.household]
        if ha is not hb:
            host, guest = (ha, hb) if ha.balance >= hb.balance else (hb, ha)
            for i in list(guest.members):
                self._move_person(self.persons[i], host)
            host.balance += guest.balance
            del self.households[guest.id]
        a.partner, b.partner = b.id, a.id
        self.counters["couples_formed"] += 1
        self._say(f"{self.engine.by_id(a.id).name} und {self.engine.by_id(b.id).name} sind jetzt ein Paar.")

    def _split_out(self, p: Person) -> Household:
        """Person (mit ihren eigenen Kindern) zieht in einen neuen Haushalt, mit Starthilfe vom alten."""
        old = self.households[p.household]
        gift = int(old.balance * self.cfg.leave_home_gift)
        movers = [p] + [self.persons[i] for i in self._kids_of(p.id) if i in old.members
                        and self.age(self.persons[i]) < self.cfg.leave_home_age]
        h = self._new_household()
        for q in movers:
            self._move_person(q, h)
        if not old.members:                                     # alle sind mitgezogen: nichts bleibt zurück
            gift = old.balance
            del self.households[old.id]
        old.balance -= gift
        h.balance += gift
        last = self.engine.by_id(p.id).name.split()[-1]
        h.name = f"Familie {last}"
        return h

    def _separations(self) -> None:
        r = self.rng
        p_day = daily_p(self.cfg.separation_chance_per_year)
        if p_day <= 0:
            return
        for pid in sorted(self.persons):
            p = self.persons.get(pid)
            if p is None or p.partner is None or p.id > p.partner or p.partner not in self.persons:
                continue
            if r.random() >= p_day:
                continue
            q = self.persons[p.partner]
            leaver, stayer = (p, q) if r.random() < 0.5 else (q, p)
            h = self.households[stayer.household]
            half = h.balance // 2                               # Teilung bei Trennung
            nh = self._new_household()
            self._move_person(leaver, nh)
            h.balance -= half
            nh.balance += half
            nh.name = f"Familie {self.engine.by_id(leaver.id).name.split()[-1]}"
            leaver.partner = stayer.partner = None
            self.counters["separations"] += 1
            self._say(f"{self.engine.by_id(p.id).name} und {self.engine.by_id(q.id).name} haben sich getrennt.")

    # --- Kinder ---------------------------------------------------------------------
    def _births(self) -> None:
        cfg, r = self.cfg, self.rng
        p_day = daily_p(cfg.birth_chance_per_year) * self.birth_damping()
        if p_day <= 0:
            return
        for pid in sorted(self.persons):
            mom = self.persons.get(pid)
            if mom is None or mom.sex != "w" or mom.partner not in self.persons:
                continue
            if not cfg.birth_age_min <= self.age(mom) <= cfg.birth_age_max:
                continue
            h = self.households[mom.household]
            if len([k for k in self._kids_of(mom.id) if k in self.persons]) >= cfg.max_children:
                continue
            if r.random() < p_day:
                self._birth(mom, h)

    def birth_damping(self) -> float:
        """Faktor 0..1 auf die Geburtenrate: sinkt bei hoher Arbeitslosigkeit (Arbeitsalter) und knappem Wohnraum,
        damit die Bevölkerung nicht unbegrenzt wächst (``birth_unemployment_limit``, ``housing_capacity``)."""
        cfg, eng = self.cfg, self.engine
        factor = 1.0
        if cfg.birth_unemployment_limit > 0:
            workers = [c for c in eng.citizens if self.is_worker(c.id)]
            if len(workers) >= 10:
                u = 1.0 - sum(1 for c in workers if c.employed) / len(workers)
                lim = cfg.birth_unemployment_limit
                factor *= max(0.0, min(1.0, (lim - u) / (lim * 0.5)))
        if cfg.housing_capacity > 0:
            cap = cfg.housing_capacity * max(1, eng.city.citizens)
            factor *= max(0.0, min(1.0, (cap - len(eng.citizens)) / (cap * 0.2)))
        return factor

    def _birth(self, mom: Person, h: Household) -> int:
        eng, r = self.engine, self.rng
        dad = self.persons[mom.partner]
        cm, cd = eng.by_id(mom.id), eng.by_id(dad.id)
        last = h.name.removeprefix("Familie ") if h.name.startswith("Familie ") else cd.name.split()[-1]
        cid = self.next_person
        self.next_person += 1
        from virtualcompany.city.engine import FIRST_NAMES
        c = eng.add_citizen(cid, f"{r.choice(FIRST_NAMES)} {last}",
                            skill=_blend(cm.skill, cd.skill, r, 0.8, 1.4, 0.08),
                            thrift=_blend(cm.thrift, cd.thrift, r, 0.6, 1.4, 0.12))
        child = Person(cid, r.choice("mw"), self.today, h.id, None, (mom.id, dad.id))
        self.persons[cid] = child
        h.members.append(cid)
        self.counters["births"] += 1
        self._say(f"{c.name} wurde geboren (Eltern: {cm.name}, {cd.name}).")
        return cid

    def _leave_home(self) -> None:
        for pid in sorted(self.persons):
            p = self.persons.get(pid)
            if p is None or self.age(p) < self.cfg.leave_home_age or p.partner is not None:
                continue
            h = self.households[p.household]
            if any(i in h.members for i in p.parents if i in self.persons):
                self._split_out(p)
                self._say(f"{self.engine.by_id(p.id).name} ist ausgezogen.")

    # --- Geld im Haushalt ---------------------------------------------------------
    def _pocket_money(self) -> None:
        cfg, eng = self.cfg, self.engine
        for h in sorted(self.households.values(), key=lambda x: x.id):
            people = [(self.persons[i], eng.by_id(i)) for i in h.members]
            for p, c in people:
                if self.age(p) >= cfg.work_age and c.cash > cfg.pocket_reserve:
                    give = int((c.cash - cfg.pocket_reserve) * cfg.pool_share)
                    c.cash -= give
                    h.balance += give
            for _p, c in sorted(people, key=lambda t: t[1].cash):
                need = cfg.topup_floor - c.cash
                if need <= 0 or h.balance <= 0:
                    break
                pay = min(need, h.balance)
                c.cash += pay
                h.balance -= pay

    # --- Umzug --------------------------------------------------------------------
    def _moves(self, leavers: list[int]) -> None:
        cities = [c for c in self.engine.config.cities if c.id != self.engine.city.id]
        p_day = daily_p(self.cfg.move_chance_per_year)
        if not cities or p_day <= 0:
            return
        for h in sorted(self.households.values(), key=lambda x: x.id):
            if self.today >= h.no_move_until and self.rng.random() < p_day:
                dest = self.rng.choice(cities)
                self.outbox.append(self.emigrate(h.id, dest.id, leavers))

    def emigrate(self, household_id: int, to_city: str, leavers: list[int] | None = None) -> dict[str, Any]:
        """Haushalt aus der Stadt nehmen und als Nachricht verpacken (Geld und Menschen)."""
        eng = self.engine
        h = self.households.pop(household_id)
        persons = []
        cash = 0
        for pid in list(h.members):
            p = self.persons.pop(pid)
            c = eng.by_id(pid)
            if c.employed and leavers is not None:
                leavers.append(pid)
            cash += c.cash
            persons.append({"id": pid, "sex": p.sex, "birth": p.birth, "partner": p.partner,
                            "parents": list(p.parents), "sick_days": p.sick_days, "name": c.name,
                            "skill": c.skill, "thrift": c.thrift, "appetite": c.appetite,
                            "cash": c.cash, "needs": dict(c.needs)})
            eng.remove_citizen(pid)
        for q in self.persons.values():                       # Verweise auf die Weggezogenen
            if q.partner in {x["id"] for x in persons}:
                q.partner = None
        return {"from_city": eng.city.id, "to_city": to_city, "amount": cash + h.balance,
                "household": {"id": h.id, "name": h.name, "balance": h.balance}, "persons": persons}

    def immigrate(self, payload: dict[str, Any], back: bool = False) -> list[int]:
        """Haushalt aufnehmen (Zuzug, oder Rückkehr nach abgelehntem Umzug). Gibt die neuen Bürger-IDs zurück."""
        eng = self.engine
        h = self._new_household()
        h.name = str(payload["household"]["name"])
        h.balance = int(payload["household"]["balance"])
        if back:
            h.no_move_until = self.today + DAYS
        ids: dict[int, int] = {}
        for d in payload["persons"]:
            ids[int(d["id"])] = self.next_person
            self.next_person += 1
        for d in payload["persons"]:
            nid = ids[int(d["id"])]
            c = eng.add_citizen(nid, d["name"], skill=float(d["skill"]), thrift=float(d["thrift"]),
                                appetite=float(d["appetite"]), cash=int(d["cash"]), needs=d.get("needs"))
            p = Person(nid, d["sex"], int(d["birth"]), h.id,
                       ids.get(d["partner"]) if d.get("partner") is not None else None,
                       tuple(ids[i] for i in d.get("parents", ()) if i in ids), int(d.get("sick_days", 0)))
            self.persons[nid] = p
            h.members.append(nid)
        if not back:
            self.counters["moves_in"] += len(ids)
        return list(ids.values())

    # --- Zustand ------------------------------------------------------------------
    def to_state(self) -> dict[str, Any]:
        return {"today": self.today, "next_household": self.next_household, "next_person": self.next_person,
                "escheat": self.escheat, "counters": dict(self.counters),
                "deaths_by_cause": dict(self.deaths_by_cause), "graveyard": list(self.graveyard),
                "events": list(self.events), "outbox": list(self.outbox),
                "persons": [p.to_state() for p in self.persons.values()],
                "households": [h.to_state() for h in self.households.values()],
                "rng": _rng_to_state(self.rng)}

    def from_state(self, s: dict[str, Any]) -> None:
        self.today = int(s["today"])
        self.next_household, self.next_person = int(s["next_household"]), int(s["next_person"])
        self.escheat = int(s.get("escheat", 0))
        self.counters.update({k: int(v) for k, v in s.get("counters", {}).items()})
        self.deaths_by_cause = {k: int(v) for k, v in s.get("deaths_by_cause", {}).items()}
        self.graveyard = deque(s.get("graveyard", []), maxlen=50)
        self.events = deque(s.get("events", []), maxlen=200)
        self.outbox = list(s.get("outbox", []))
        self.persons = {int(d["id"]): Person.from_state(d) for d in s["persons"]}
        self.households = {int(d["id"]): Household.from_state(d) for d in s["households"]}
        if "rng" in s:
            _rng_from_state(self.rng, s["rng"])


def _blend(a: float, b: float, r: random.Random, lo: float, hi: float, noise: float) -> float:
    return round(min(hi, max(lo, (a + b) / 2 + r.uniform(-noise, noise))), 2)


def _rng_to_state(rng: random.Random) -> list[Any]:
    v, internal, gauss = rng.getstate()
    return [v, list(internal), gauss]


def _rng_from_state(rng: random.Random, s: list[Any]) -> None:
    rng.setstate((s[0], tuple(s[1]), s[2]))


# --- Anbindung an den Stadt-Knoten ---------------------------------------------------
def node_step(node: Any, st: Any) -> None:
    """Nach jedem Abgleich der Konten: Vermögensmeldung (beim ersten Mal) und Erbe ohne Erben."""
    e = st.engine
    if not e.life.enabled:
        return
    amount = e.life.take_escheat()
    if amount > 0:
        node.send(m.T_TRANSFER, {"from": st.city.households_account, "to": st.city.id, "amount": amount,
                                 "memo": "Erbe ohne Erben / Erbschaftssteuer"})
    if not st.last_status.get("_wealth_sent") or amount > 0:
        _send_wealth(node, st)


def node_day(node: Any, st: Any, leavers: list[int]) -> None:
    """Am Ende eines Weltags: Meldungen für den Master (Kündigungen, Umzüge, Vermögen) und Log."""
    e = st.engine
    for text in e.life.drain_events()[:5]:
        node.log(f"{st.city.name}: {text}")
    if leavers and st.labor_active:
        node.send(m.T_QUIT, {"city": st.city.id, "ids": leavers})
    for payload in e.life.take_outbox():
        node.send(m.T_MOVE, payload, on_result=_move_result(node, st, payload))
    _send_wealth(node, st)


def _move_result(node: Any, st: Any, payload: dict[str, Any]):
    def done(res: dict[str, Any]) -> None:
        e = st.engine
        if res.get("ok"):
            e.life.counters["moves_out"] += len(payload["persons"])
            return
        e.life.immigrate(payload, back=True)                    # abgelehnt: alle bleiben
        node.log(f"{st.city.name}: Umzug nach {payload['to_city']} abgelehnt ({res.get('error', '?')})", level="warn")
    return done


def on_migrants(node: Any, data: dict[str, Any]) -> None:
    st = node.cities.get(str(data.get("city", "")))
    if st is None:
        return
    ids = st.engine.life.immigrate(data)
    node.log(f"{st.city.name}: Zuzug von {len(ids)} Bürgern ({data['household']['name']}) aus {data.get('from_city')}")


def _send_wealth(node: Any, st: Any) -> None:
    e = st.engine
    st.last_status["_wealth_sent"] = True
    node.send(m.T_WEALTH, {"city": st.city.id, "parent_balance": e.wallet_sum(), "rows": e.life.snapshot_rows()})
