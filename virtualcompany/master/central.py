"""Zentralfirmen und Ereignis-Engine.

Zentralfirmen leben im Master: kein eigener PC, keine Arbeiter, nur ein Regel-Chef
(optional mit Sprachmodell, sonst feste Regeln). Jede hat ein eigenes Konto im Ledger,
stellt eine Dienstleistung bereit und bekommt dafür eine Gebühr vom Staat (täglich).

Ereignis-Engine: etwa alle `event_minutes` ECHTE Minuten (Standard 40) löst eine
Zentralfirma ein Ereignis aus. Es läuft über den bestehenden EventManager und wird
über die bestehende event-Nachricht verteilt. Wirkung: Nachfrage-Faktor (wie bisher)
und Stimmung (`mood`, Summe der aktiven Ereignisse, wird in der Tick-Nachricht mitgeschickt).
"""

from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from virtualcompany.common.config import EventType
from virtualcompany.master.ledger import SYSTEM_BANK, SYSTEM_STATE, Ledger, LedgerError

log = logging.getLogger(__name__)

TICKS_PER_DAY = 24
LLM = Callable[[str], "str | None"]


@dataclass(frozen=True)
class CentralSpec:
    id: str
    name: str
    service: str
    fee: int            # Cent je Weltag, die der Staat für die Dienstleistung zahlt
    capital: int = 2_000_000


CENTRAL_SPECS: tuple[CentralSpec, ...] = (
    CentralSpec("o3", "O³", "Internet und Telefon", 40_000),
    CentralSpec("rost", "Deutsche Rost", "Post und Paketdienst", 30_000),
    CentralSpec("harzbank", "Harz-IV-Bank", "Bürgergeld und Grundsicherung", 20_000),
    CentralSpec("tageshau", "Tageshau", "Nachrichten", 25_000),
    CentralSpec("antenne", "Antenne Lindenfeld", "Radio", 15_000),
    CentralSpec("finanzamt", "Finanzamt Steuer-Schlau", "Steuern", 20_000),
    CentralSpec("gericht", "Gericht Recht & Ordnung", "Insolvenz und Streit", 20_000),
    CentralSpec("bahn", "Deutsche Bummelbahn", "Bahnverkehr", 35_000),
    CentralSpec("grossmarkt", "Großmarkt Alles-Muss-Raus", "Großhandel", 30_000),
    CentralSpec("sicher", "Versicherung Sicher-ist-Sicher", "Versicherungen", 25_000, 5_000_000),
)


def account_id(firm_id: str) -> str:
    return f"central:{firm_id}"


# Ereignisse: kind -> (Firma, Titel, Beschreibung, Dauer in Ticks, Gewicht, Parameter)
# params: factor = Nachfrage-Faktor, mood = Stimmung (+/-), payout = Zahlung der Firma an Haushalte
_EV: dict[str, tuple[str, str, str, int, int, dict[str, Any]]] = {
    "eilmeldung_gut": ("tageshau", "Eilmeldung: Gute Nachricht",
                       "Die Tageshau meldet Erfreuliches, die Stimmung steigt.", 12, 3,
                       {"factor": 1.05, "mood": 8}),
    "eilmeldung_schlecht": ("tageshau", "Eilmeldung: Schlechte Nachricht",
                            "Die Tageshau meldet Beunruhigendes.", 12, 3, {"factor": 0.92, "mood": -10}),
    "stromausfall": ("tageshau", "Stromausfall", "Großflächiger Stromausfall, viele Läden bleiben zu.",
                     6, 2, {"factor": 0.6, "mood": -12}),
    "internet_down": ("o3", "Internet down bei O³",
                      "Das Netz von O³ ist gestört, Kunden bekommen eine Gutschrift.", 8, 3,
                      {"factor": 0.85, "mood": -6, "payout": 10_000}),
    "streik": ("tageshau", "Streik", "Streik legt Betriebe lahm, die Kauflaune sinkt.",
               24, 2, {"factor": 0.8, "mood": -8}),
    "bahnausfall": ("bahn", "Bahnausfall", "Die Bummelbahn fährt heute nicht (oder sehr langsam).",
                    10, 3, {"factor": 0.9, "mood": -5}),
    "versicherungsfall": ("sicher", "Versicherungsfall", "Ein Schaden wird von Sicher-ist-Sicher reguliert.",
                          6, 3, {"factor": 1.0, "mood": 2, "payout": 50_000}),
    "postverzug": ("rost", "Paketstau bei der Deutschen Rost", "Pakete kommen verspätet an.",
                   12, 2, {"factor": 0.95, "mood": -3}),
    "radio_hit": ("antenne", "Antenne Lindenfeld: Hit des Jahres", "Ganz Lindenfeld singt mit, gute Laune.",
                  12, 2, {"factor": 1.1, "mood": 6}),
    "grossmarkt_aktion": ("grossmarkt", "Alles-Muss-Raus-Aktion",
                          "Der Großmarkt räumt das Lager, die Leute kaufen.", 12, 2,
                          {"factor": 1.25, "mood": 4}),
    "steuerpruefung": ("finanzamt", "Steuer-Schlau prüft", "Betriebsprüfung, die Firmen halten Geld zurück.",
                       24, 1, {"factor": 0.95, "mood": -3}),
    "grossprozess": ("gericht", "Großprozess", "Recht & Ordnung verhandelt einen Streit, die Stadt redet darüber.",
                     12, 1, {"factor": 1.0, "mood": -2}),
}


def event_types() -> dict[str, EventType]:
    return {k: EventType(k, v[1], v[2], v[3], {"effect": "demand", "source": v[0], **v[5]})
            for k, v in _EV.items()}


class RuleChef:
    """Regel-Chef einer Zentralfirma. Mit `llm` fragt er das Modell, fällt bei Fehlern auf Regeln zurück."""

    def __init__(self, spec: CentralSpec, llm: LLM | None = None):
        self.spec = spec
        self.llm = llm
        self.last_thought = ""

    def _ask(self, prompt: str) -> str | None:
        if self.llm is None:
            return None
        try:
            answer = self.llm(f"Du bist der Chef von {self.spec.name} ({self.spec.service}). {prompt}")
        except Exception:  # Modell nicht da, Zeitüberschreitung ...: Regeln übernehmen
            log.warning("Chef %s: Sprachmodell nicht erreichbar, Regeln greifen", self.spec.id)
            return None
        return (answer or "").strip() or None

    def announce(self, title: str, description: str) -> str:
        text = self._ask(f"Formuliere in einem Satz eine Meldung zum Ereignis '{title}': {description}")
        self.last_thought = text or description
        return self.last_thought

    def decide_fee(self, fee: int, balance: int) -> int:
        """Gebühr anpassen. Regel: bei knapper Kasse +5 %, bei sehr voller Kasse -5 %, Grenzen 50..200 % vom Basiswert."""
        base = self.spec.fee
        new = fee
        if balance < self.spec.capital // 2:
            new = int(fee * 1.05)
        elif balance > self.spec.capital * 3:
            new = int(fee * 0.95)
        if self.llm is not None:
            answer = self._ask(f"Deine Tagesgebühr ist {fee} Cent, dein Kontostand {balance} Cent. "
                               "Antworte nur mit der neuen Tagesgebühr in Cent.")
            digits = "".join(ch for ch in (answer or "") if ch.isdigit())
            if digits:
                new = int(digits)
        return max(base // 2, min(base * 2, new))


@dataclass
class CentralFirm:
    spec: CentralSpec
    chef: RuleChef
    fee: int
    revenue: int = 0
    paid_out: int = 0
    events: int = 0
    last_news: str = ""
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def account(self) -> str:
        return account_id(self.spec.id)


class Central:
    def __init__(self, ledger: Ledger, events, cities: list[str], households: dict[str, str],
                 enabled: bool = True, event_minutes: float = 40.0, llm: LLM | None = None,
                 seed: int | None = None, clock: Callable[[], float] = time.monotonic,
                 trigger: Callable[[str], dict[str, Any]] | None = None,
                 wage_share: float = 0.7, reserve_days: float = 30.0, dividend_share: float = 0.02,
                 fee_source: str = "cities", fee_cap: float = 0.05, income_tax: float = 0.0,
                 population: Callable[[], dict[str, int]] | None = None):
        """`events` ist der EventManager, `households` Stadt -> Haushaltskonto.
        `trigger(kind)` löst ein Ereignis über die Welt aus (Verteilung per event-Nachricht).

        Rückfluss (siehe docs/12): Die Tagesgebühr kommt aus dem Kreislauf (`fee_source` "cities": erst aus dem
        Überschuss des Staatskontos, dann aus den Stadtkassen, je höchstens `fee_cap` der Kasse und Tag; "state":
        der Staat schöpft das Geld wie früher). Die Zentralfirma zahlt `wage_share` der Einnahmen als Löhne an die
        Haushaltskonten der Städte (nach Einwohnern, je Stadt eine Sammelüberweisung, abzüglich Lohnsteuer an die
        Stadtkasse) und schüttet täglich `dividend_share` des Kontostands über `reserve_days` Tagesgebühren aus."""
        self.ledger = ledger
        self.events = events
        self.cities = cities
        self.households = households
        self.enabled = enabled
        self.event_minutes = max(0.0, float(event_minutes))
        self.clock = clock
        self.trigger = trigger
        self.wage_share = max(0.0, min(1.0, float(wage_share)))
        self.reserve_days = max(0.0, float(reserve_days))
        self.dividend_share = max(0.0, min(1.0, float(dividend_share)))
        self.fee_source = fee_source
        self.fee_cap = max(0.0, min(1.0, float(fee_cap)))
        self.income_tax = max(0.0, min(1.0, float(income_tax)))
        self.population = population
        self.flows = {"fees_from_state": 0, "fees_from_cities": 0, "fees_created": 0, "wages": 0,
                      "dividends": 0, "tax": 0}
        self.rng = random.Random(seed)
        self.firms: dict[str, CentralFirm] = {s.id: CentralFirm(s, RuleChef(s, llm), s.fee) for s in CENTRAL_SPECS}
        self.log: list[dict[str, Any]] = []
        self.mood_history: list[int] = []
        self._next_at: float | None = None
        self._last_tx = 0
        self._lock = threading.RLock()
        for et in event_types().values():          # Event-Manager erweitern, nicht ersetzen
            events.register_type(et)

    # --- Einrichtung ---------------------------------------------------------
    def setup(self, tick: int = 0) -> None:
        for f in self.firms.values():
            if self.ledger.ensure_account(f.account, f.spec.name, "central", tick=tick) and f.spec.capital > 0:
                self.ledger.transfer(SYSTEM_BANK, f.account, f.spec.capital, "start_capital", "Startkapital", tick)
        self._last_tx = int((self.ledger.transactions(1) or [{"id": 0}])[0]["id"])

    # --- Takt ----------------------------------------------------------------
    def step(self, tick: int) -> dict[str, Any] | None:
        """Pro Tick aufrufen. Gibt das ausgelöste Ereignis zurück (oder None)."""
        if not self.enabled:
            return None
        with self._lock:
            if tick > 0 and tick % TICKS_PER_DAY == 0:
                self._daily(tick)
            if self.event_minutes <= 0:
                return None
            now = self.clock()
            if self._next_at is None:
                self._next_at = now + self.event_minutes * 60
                return None
            if now < self._next_at:
                return None
            self._next_at = now + self.event_minutes * 60
        return self.fire(tick)

    def fire(self, tick: int, kind: str | None = None) -> dict[str, Any]:
        """Ein Ereignis auslösen (zufällig gewichtet oder die gewünschte Art)."""
        with self._lock:
            kind = kind or self.rng.choices(list(_EV), weights=[v[4] for v in _EV.values()])[0]
            owner = self.firms[_EV[kind][0]]
            et = self.events.types[kind]
            news = owner.chef.announce(et.title, et.description)
            owner.events += 1
            owner.last_news = news
        ev = self.trigger(kind) if self.trigger else self.events.trigger(kind, tick).to_dict()
        with self._lock:
            note = self._payout(owner, kind, tick)
            self._annotate(ev, kind, [n for n in (note, f"{owner.spec.name}: {news}") if n])
            self.log.append({"tick": tick, "kind": kind, "title": et.title, "firm": owner.spec.id, "news": news})
            del self.log[:-50]
        return ev

    def _annotate(self, ev: dict[str, Any], kind: str, notes: list[str]) -> None:
        for e in self.events.history:               # Notizen am echten Ereignis ergänzen
            if e.id == ev.get("id"):
                e.notes.extend(notes)

    def _payout(self, owner: CentralFirm, kind: str, tick: int) -> str:
        amount = int(_EV[kind][5].get("payout", 0))
        if amount <= 0 or not self.households:
            return ""
        city = self.rng.choice(sorted(self.households))
        amount = min(amount, max(0, self.ledger.balance(owner.account)))
        if amount <= 0:
            return ""
        try:
            self.ledger.transfer(owner.account, self.households[city], amount, "central_payout",
                                 self.events.types[kind].title, tick)
        except LedgerError:
            return ""
        owner.paid_out += amount
        return f"{owner.spec.name} zahlt {amount / 100:.2f} an die Haushalte von {city}"

    def _daily(self, tick: int) -> None:
        taxes = self._tax_since_last()
        for f in self.firms.values():
            f.fee = f.chef.decide_fee(f.fee, self.ledger.balance(f.account))
            try:
                got = self._collect_fee(f, tick)
                f.revenue += got
                self._pay_wages(f, got, tick)
                self._pay_dividend(f, tick)
            except LedgerError:
                log.exception("Tagesabschluss für %s nicht gebucht", f.spec.id)
        fa = self.firms["finanzamt"]
        fa.stats["verwaltete_steuern"] = fa.stats.get("verwaltete_steuern", 0) + taxes
        self.mood_history.append(self.mood(tick))
        del self.mood_history[:-100]

    # --- Rückfluss: Gebühr, Löhne, Ausschüttung ----------------------------------------
    def _shares(self, amount: int) -> dict[str, int]:
        """Betrag auf die Städte nach Einwohnern verteilen (Summe stimmt exakt)."""
        ids = sorted(self.households)
        if not ids or amount <= 0:
            return {}
        pop = self.population() if self.population else {}
        w = {c: max(0, int(pop.get(c, 0))) for c in ids}
        if sum(w.values()) <= 0:
            w = {c: 1 for c in ids}
        total, out, rest = sum(w.values()), {}, amount
        for i, c in enumerate(ids):
            out[c] = rest if i == len(ids) - 1 else int(amount * w[c] / total)
            rest -= out[c]
        return out

    def _collect_fee(self, f: CentralFirm, tick: int) -> int:
        """Tagesgebühr einnehmen. Gibt die tatsächlich gebuchte Summe zurück."""
        memo = f"{f.spec.service}: Tagesgebühr"
        if self.fee_source == "state" or not self.households:
            self.ledger.transfer(SYSTEM_STATE, f.account, f.fee, "central_fee", memo, tick)
            self.flows["fees_created"] += f.fee
            return f.fee
        got, want = 0, f.fee
        avail = max(0, self.ledger.balance(SYSTEM_STATE))    # Einnahmen des Staats (Investitionen, Gerichtskosten)
        take = min(want, avail)
        if take > 0:
            self.ledger.transfer(SYSTEM_STATE, f.account, take, "central_fee", memo, tick)
            got += take
            self.flows["fees_from_state"] += take
        for city, share in self._shares(want - got).items():
            amount = min(share, int(self.ledger.balance(city) * self.fee_cap))
            if amount > 0:
                self.ledger.transfer(city, f.account, amount, "central_fee", memo, tick)
                got += amount
                self.flows["fees_from_cities"] += amount
        return got

    def _pay_out(self, f: CentralFirm, amount: int, kind: str, memo: str, tick: int) -> int:
        """Betrag als Sammelüberweisung je Stadt an das Haushaltskonto (Lohnsteuer geht an die Stadtkasse)."""
        paid = 0
        for city, share in self._shares(min(amount, max(0, self.ledger.balance(f.account)))).items():
            tax = int(share * self.income_tax)
            if tax > 0:
                if f.spec.id == "finanzamt":          # das Finanzamt leitet sich nicht selbst durch
                    self.ledger.transfer(f.account, city, tax, "central_tax", f"Lohnsteuer {f.spec.name}", tick)
                else:
                    self.route_tax(f.account, city, tax, tick, f"Lohnsteuer {f.spec.name}")
                self.flows["tax"] += tax
            if share - tax > 0:
                self.ledger.transfer(f.account, self.households[city], share - tax, kind, memo, tick)
            paid += share
        return paid

    def _pay_wages(self, f: CentralFirm, income: int, tick: int) -> None:
        wage = int(income * self.wage_share)
        if wage > 0 and self.households:
            paid = self._pay_out(f, wage, "central_wage", f"Löhne {f.spec.name}", tick)
            f.paid_out += paid
            f.stats["loehne"] = f.stats.get("loehne", 0) + paid
            self.flows["wages"] += paid

    def _pay_dividend(self, f: CentralFirm, tick: int) -> None:
        if self.dividend_share <= 0 or not self.households:
            return
        surplus = self.ledger.balance(f.account) - int(self.reserve_days * f.fee)
        amount = int(surplus * self.dividend_share)
        if amount > 0:
            paid = self._pay_out(f, amount, "central_dividend", f"Bonus {f.spec.name}", tick)
            f.paid_out += paid
            f.stats["dividende"] = f.stats.get("dividende", 0) + paid
            self.flows["dividends"] += paid

    def _tax_since_last(self) -> int:
        """Finanzamt: Summe der seit dem letzten Mal gebuchten Steuern (Lohnsteuer läuft weiter an die Städte)."""
        rows = self.ledger.transactions(1000)
        total = sum(r["amount"] for r in rows if r["id"] > self._last_tx and r["kind"] == "tax")
        if rows:
            self._last_tx = max(self._last_tx, rows[0]["id"])
        return total

    # --- Steuer und Bürgergeld über die Zentralfirmen ----------------------------------
    def route_tax(self, src: str, dst: str, amount: int, tick: int = 0, memo: str = "Steuer") -> int:
        """Steuer läuft durch das Finanzamt (src -> Finanzamt -> dst, eine Transaktion). Das Finanzamt behält
        nichts: für Zahler und Stadtkasse ändert sich wirtschaftlich nichts, die Buchungen sind aber sichtbar."""
        return self._route("finanzamt", "tax", "tax_transfer", src, dst, amount, tick, memo)

    def route_benefit(self, src: str, dst: str, amount: int, tick: int = 0, memo: str = "Bürgergeld") -> int:
        """Bürgergeld/Arbeitslosengeld läuft durch die Harz-IV-Bank (Stadtkasse -> Harz-IV-Bank -> Haushalte)."""
        return self._route("harzbank", "benefit_in", "benefit", src, dst, amount, tick, memo)

    def _route(self, firm_id: str, kind_in: str, kind_out: str, src: str, dst: str, amount: int,
               tick: int, memo: str) -> int:
        f = self.firms[firm_id]
        tx = self.ledger.transfer_via(src, f.account, dst, amount, kind_in, kind_out, memo, tick)
        with self._lock:
            f.stats["durchgeleitet"] = f.stats.get("durchgeleitet", 0) + int(amount)
            f.stats["buchungen"] = f.stats.get("buchungen", 0) + 1
        return tx

    # --- Wirkung / Anzeige ---------------------------------------------------
    def mood(self, tick: int) -> int:
        return self.events.mood(tick)

    def snapshot(self, tick: int = 0) -> dict[str, Any]:
        with self._lock:
            firms = [{"id": f.spec.id, "name": f.spec.name, "service": f.spec.service,
                      "account": f.account, "balance": self.ledger.balance(f.account),
                      "fee": f.fee, "revenue": f.revenue, "paid_out": f.paid_out,
                      "events": f.events, "last_news": f.last_news, "llm": f.chef.llm is not None,
                      "stats": dict(f.stats)} for f in self.firms.values()]
            remaining = None
            if self.enabled and self._next_at is not None:
                remaining = max(0, round(self._next_at - self.clock()))
            return {"enabled": self.enabled, "event_minutes": self.event_minutes,
                    "next_event_in_s": remaining, "mood": self.mood(tick),
                    "mood_history": list(self.mood_history[-24:]), "firms": firms, "flows": dict(self.flows),
                    "log": list(self.log[-10:][::-1])}
