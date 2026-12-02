"""Arbeitsmarkt: Stellen, Bewerber, Arbeitsverträge, Lohnabrechnung.

Firmen schreiben Stellen aus (Anzahl und Lohn je Beschäftigtem und Tick), arbeitslose
Bürger bewerben sich mit ihrem Mindestlohn. Der Master führt jeden Tick zusammen:

1. Hat eine Firma mehr Beschäftigte als Stellen, werden die zuletzt Eingestellten entlassen.
2. Freie Stellen werden besetzt, die am besten zahlenden Firmen zuerst (Lohnwettbewerb);
   unter den Bewerbern, die den Lohn akzeptieren, kommen die geschicktesten zuerst dran.
3. Lohnabrechnung: Der Master überweist den Lohn von der Firma an die Haushalte der Stadt und
   behält die Lohnsteuer für die Stadtkasse ein. Kann eine Firma nicht zahlen, gerät der
   Vertrag in Rückstand und endet nach ARREARS_LIMIT Ticks.
4. Die Belegschaft begrenzt, wie viel die Firma produzieren kann (WORKERS_PER_LABOR Beschäftigte
   ergeben eine Arbeitseinheit pro Tick).

Verträge werden im Ledger gespeichert und überstehen Neustarts.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from typing import Any

from virtualcompany.common.config import Config
from virtualcompany.master.ledger import InsufficientFunds, Ledger
from virtualcompany.master.production import Production

ARREARS_LIMIT = 6        # Ticks ohne Lohn, dann endet der Vertrag
APPLICANT_TTL = 3        # Bewerbungen verfallen nach so vielen Ticks ohne Erneuerung
SAVE_EVERY = 12
MAX_PEOPLE_PER_MESSAGE = 5000


@dataclass
class Opening:
    firm: str
    slots: int
    wage: int
    tick: int = 0


@dataclass
class Applicant:
    city: str
    cid: int
    min_wage: int
    skill: float
    tick: int
    prefer: str = ""       # Wunschfirma (Jobtipp, empfohlene Firma nach Jobwechsel); wird beim Matching bevorzugt


@dataclass
class Contract:
    city: str
    cid: int
    firm: str
    wage: int
    since: int
    arrears: int = 0

    @property
    def key(self) -> tuple[str, int]:
        return (self.city, self.cid)


@dataclass
class CityPayroll:
    paid: dict[int, int] = field(default_factory=dict)       # Bürger -> Netto
    employed: dict[int, str] = field(default_factory=dict)   # Bürger -> Firma
    wages: dict[int, int] = field(default_factory=dict)      # Bürger -> Brutto je Tick
    tax: int = 0
    gross: int = 0


class LaborMarket:
    def __init__(self, ledger: Ledger, config: Config, production: Production):
        self.ledger = ledger
        self.config = config
        self.production = production
        self.openings: dict[str, Opening] = {}
        self.applicants: dict[tuple[str, int], Applicant] = {}
        self.contracts: dict[tuple[str, int], Contract] = {}
        self._lock = threading.RLock()
        self._dirty = False
        # Lohnsteuer über das Finanzamt buchen (bootstrap hängt Central.route_tax ein); sonst direkt an die Stadt
        self.tax_router = None
        self._cities = {c.id: c for c in config.cities}
        self.stats: dict[str, Any] = {"hired": 0, "fired": 0, "quit": 0, "unpaid": 0}
        self._load()

    # --- Speichern -------------------------------------------------------------
    def reload(self) -> None:
        """Verträge und Stellen neu aus der Datenbank lesen (nach dem Laden eines Savegames)."""
        with self._lock:
            self.openings.clear()
            self.applicants.clear()
            self.contracts.clear()
            self._dirty = False
            self._load()

    def _load(self) -> None:
        raw = self.ledger.get_meta("labor")
        if not raw:
            return
        try:
            data = json.loads(raw)
            for c in data.get("contracts", []):
                con = Contract(**c)
                self.contracts[con.key] = con
            for f, o in data.get("openings", {}).items():
                self.openings[f] = Opening(**o)
        except (ValueError, TypeError):
            pass

    def save(self, force: bool = False) -> None:
        if not self._dirty and not force:
            return
        self.ledger.set_meta("labor", json.dumps({
            "contracts": [c.__dict__ for c in self.contracts.values()],
            "openings": {f: o.__dict__ for f, o in self.openings.items()}}))
        self._dirty = False

    # --- Anfragen der Knoten ---------------------------------------------------
    def post_jobs(self, firm: str, slots: int, wage: int, tick: int) -> None:
        if not self.production.is_registered(firm):
            raise ValueError(f"{firm} ist keine Firma")
        slots, wage = int(slots), int(wage)
        if slots < 0 or wage <= 0:
            raise ValueError("slots >= 0 und wage > 0 nötig")
        facility = self.production.facility_capacity(firm) * self.config.workers_per_labor
        with self._lock:
            self.openings[firm] = Opening(firm, min(slots, facility), wage, tick)
            self._dirty = True
            self.production.set_workforce(firm, self._units(self.employees(firm)))

    def apply(self, city: str, people: list[dict[str, Any]], tick: int) -> int:
        if city not in self._cities:
            raise ValueError(f"unbekannte Stadt {city}")
        n = 0
        with self._lock:
            for p in people[:MAX_PEOPLE_PER_MESSAGE]:
                cid = int(p["id"])
                if (city, cid) in self.contracts:
                    continue
                self.applicants[(city, cid)] = Applicant(city, cid, max(1, int(p["min_wage"])),
                                                         float(p.get("skill", 1.0)), tick,
                                                         str(p.get("prefer") or "")[:80])
                n += 1
        return n

    def quit(self, city: str, ids: list[int]) -> int:
        n = 0
        with self._lock:
            for cid in ids:
                self.applicants.pop((city, int(cid)), None)      # Gestorbene/Weggezogene bewerben sich nicht mehr
                if self.contracts.pop((city, int(cid)), None) is not None:
                    n += 1
            self.stats["quit"] += n
            self._dirty = self._dirty or n > 0
        return n

    def release_firm(self, firm: str) -> list[Contract]:
        """Insolvenz: Stellen streichen und alle Beschäftigten entlassen (sie werden arbeitslos und
        bewerben sich über den Arbeitsmarkt neu). Gibt die beendeten Verträge zurück."""
        with self._lock:
            self.openings.pop(firm, None)
            ended = [c for c in self.contracts.values() if c.firm == firm]
            for c in ended:
                del self.contracts[c.key]
            self.stats["fired"] += len(ended)
            self.production._workforce.pop(firm, None)
            self._dirty = True
            self.save()
            return ended

    def arrears(self, firm: str) -> int:
        """Anzahl der Beschäftigten, denen die Firma Lohn schuldet."""
        return sum(1 for c in self.contracts.values() if c.firm == firm and c.arrears > 0)

    # --- Auswertung ------------------------------------------------------------
    def employees(self, firm: str) -> int:
        return sum(1 for c in self.contracts.values() if c.firm == firm)

    def _units(self, employees: int) -> int:
        return int(employees / self.config.workers_per_labor + 0.5)

    def pool(self, city: str | None = None) -> int:
        return sum(1 for a in self.applicants.values() if city in (None, a.city))

    def firm_view(self, firm: str) -> dict[str, Any]:
        op = self.openings.get(firm)
        staff = [c for c in self.contracts.values() if c.firm == firm]
        return {"employees": len(staff), "slots": op.slots if op else 0, "wage": op.wage if op else 0,
                "applicants": self.pool(), "avg_wage": (sum(c.wage for c in staff) // len(staff)) if staff else 0}

    def summary(self) -> dict[str, Any]:
        with self._lock:
            n_citizens = sum(c.citizens for c in self.config.cities) or 1
            wages = [c.wage for c in self.contracts.values()]
            return {"employed": len(self.contracts), "citizens": n_citizens,
                    "unemployment": round(1 - len(self.contracts) / n_citizens, 3),
                    "avg_wage": sum(wages) // len(wages) if wages else 0,
                    "openings": sum(max(0, o.slots - self.employees(o.firm)) for o in self.openings.values()),
                    **self.stats}

    # --- Takt ------------------------------------------------------------------
    def step(self, tick: int, frozen: frozenset[str] | set[str] = frozenset()) -> dict[str, CityPayroll]:
        """`frozen`: Konten (Firmen, Städte), deren Rolle gerade keinen Client hat. Dort steht die Welt still:
        keine Einstellungen, keine Löhne, keine Rückstände."""
        with self._lock:
            for k in [k for k, a in self.applicants.items() if tick - a.tick > APPLICANT_TTL]:
                del self.applicants[k]
            self._fire_excess()
            self._match(tick, frozen)
            payroll = self._pay(tick, frozen)
            for firm in self.openings:
                self.production.set_workforce(firm, self._units(self.employees(firm)))
            if tick % SAVE_EVERY == 0:
                self.save()
            return payroll

    def _fire_excess(self) -> None:
        for firm, op in self.openings.items():
            staff = sorted((c for c in self.contracts.values() if c.firm == firm), key=lambda c: -c.since)
            for c in staff[:max(0, len(staff) - op.slots)]:
                del self.contracts[c.key]
                self.stats["fired"] += 1
                self._dirty = True

    def _match(self, tick: int, frozen: frozenset[str] | set[str] = frozenset()) -> None:
        """Freie Stellen besetzen. Wer eine Wunschfirma nennt (``prefer``), wird dort zuerst genommen und ist für
        andere Firmen gesperrt, solange die Wunschfirma freie Stellen hat und den Mindestlohn zahlt."""
        free_of = {f: o.slots - self.employees(f) for f, o in self.openings.items()}
        reserved: dict[tuple[str, int], str] = {}
        for firm, op in self.openings.items():
            if free_of[firm] <= 0 or firm in frozen:
                continue
            wish = sorted((a for a in self.applicants.values() if a.prefer == firm and (a.city, a.cid) not in self.contracts
                           and a.min_wage <= op.wage), key=lambda a: -a.skill)
            for a in wish[:free_of[firm]]:
                reserved[(a.city, a.cid)] = firm
        for firm, op in sorted(self.openings.items(), key=lambda kv: -kv[1].wage):
            free = op.slots - self.employees(firm)
            if free <= 0 or firm in frozen:
                continue
            pool = sorted((a for a in self.applicants.values()
                           if (a.city, a.cid) not in self.contracts and a.min_wage <= op.wage
                           and reserved.get((a.city, a.cid), firm) == firm),
                          key=lambda a: (reserved.get((a.city, a.cid)) != firm, -a.skill))
            for a in pool[:free]:
                con = Contract(a.city, a.cid, firm, op.wage, tick)
                self.contracts[con.key] = con
                self.applicants.pop((a.city, a.cid), None)
                self.stats["hired"] += 1
                self._dirty = True
                if a.prefer == firm:
                    self.stats["preferred"] = self.stats.get("preferred", 0) + 1

    def _pay(self, tick: int, frozen: frozenset[str] | set[str] = frozenset()) -> dict[str, CityPayroll]:
        result: dict[str, CityPayroll] = {c: CityPayroll() for c in self._cities}
        tax_rate = self.config.income_tax
        by_firm: dict[str, list[Contract]] = {}
        for c in self.contracts.values():
            by_firm.setdefault(c.firm, []).append(c)
        for firm, staff in by_firm.items():
            if firm in frozen:
                continue
            staff = [c for c in staff if c.city not in frozen]
            available = self.ledger.balance(firm)
            totals: dict[str, list[int]] = {}      # Stadt -> [netto, steuer]
            ended = []
            for con in sorted(staff, key=lambda c: c.since):
                pr = result[con.city]
                pr.employed[con.cid] = firm
                pr.wages[con.cid] = con.wage
                if available < con.wage:
                    con.arrears += 1
                    self.stats["unpaid"] += 1
                    if con.arrears >= ARREARS_LIMIT:
                        ended.append(con)
                    continue
                con.arrears = 0
                available -= con.wage
                tax = int(con.wage * tax_rate)
                net = con.wage - tax
                pr.paid[con.cid] = net
                pr.tax += tax
                pr.gross += con.wage
                t = totals.setdefault(con.city, [0, 0])
                t[0] += net
                t[1] += tax
            for city_id, (net, tax) in totals.items():
                city = self._cities[city_id]
                try:
                    if net > 0:
                        self.ledger.transfer(firm, city.households_account, net, kind="wages",
                                             memo="Löhne", tick=tick)
                    if tax > 0 and self.tax_router is not None:
                        self.tax_router(firm, city.id, tax, tick, "Lohnsteuer")
                    elif tax > 0:
                        self.ledger.transfer(firm, city.id, tax, kind="tax", memo="Lohnsteuer", tick=tick)
                except InsufficientFunds:
                    pass  # durch die Vorprüfung nicht zu erwarten
            for con in ended:
                self.contracts.pop(con.key, None)
                result[con.city].employed.pop(con.cid, None)
                self.stats["fired"] += 1
                self._dirty = True
        return result
