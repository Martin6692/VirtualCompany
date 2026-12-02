"""Zentralbank: Leitzins, Kredite, Sparkonten, Mahnwesen.

Die Bank sitzt im Master und ist die einzige Geldquelle der Welt neben dem Staat. Alles läuft über
den Ledger (doppelte Buchführung, Summe aller Salden bleibt 0):

- Kreditauszahlung  = Geldschöpfung:  Konto der Zentralbank -> Kreditnehmer        (Art "loan_disburse")
- Tilgung           = Geldvernichtung: Kreditnehmer -> Konto der Zentralbank        (Art "loan_repay")
- Kreditzinsen      =                  Kreditnehmer -> Konto der Zentralbank        (Art "loan_interest")
- Sparen            = Eigentümer -> Sparkonto ``bank:spar:<konto>`` (und zurück)    (Art "savings_deposit"/"savings_withdraw")
- Sparzinsen        =  Konto der Zentralbank -> Sparkonto                          (Art "savings_interest")
- Pfändung bei Ausfall: Kreditnehmer -> Zentralbank                                (Art "loan_recovery")

Das negative Konto der Zentralbank ist damit genau die Geldmenge, die sie netto in die Welt gesetzt hat.

Der Chef der Bank trifft einmal pro Weltag eine Entscheidung (Leitzins, Mindestbonität, Notiz). Das ist
entweder die Regelstrategie (Standard, deterministisch) oder ein lokales Sprachmodell, das nur
innerhalb enger Grenzen vom Regelvorschlag abweichen darf und bei Fehlern von den Regeln ersetzt wird.
Die Leitstelle kann jederzeit von Hand eingreifen (Zins festsetzen, Kreditvergabe sperren).

Zinssätze sind Jahreszinsen. Ein Weltjahr dauert ``year_days`` Weltage (Standard 30, die Welt ist
verdichtet), Zinsen und Raten werden pro Weltag abgerechnet.
"""

from __future__ import annotations

import json
import logging
import math
import threading
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from virtualcompany.common import messages as m
from virtualcompany.master.ledger import SYSTEM_BANK, SYSTEM_STATE

log = logging.getLogger(__name__)

META_KEY = "bank"
SAVINGS_PREFIX = "bank:spar:"

KIND_FIRM, KIND_CITIZEN, KIND_CITY, KIND_STATE = "firma", "buerger", "stadt", "staat"
KINDS = (KIND_FIRM, KIND_CITIZEN, KIND_CITY, KIND_STATE)

OPEN_STATES = ("laufend", "gemahnt")
CLOSED_KEEP = 200            # so viele beendete Kredite bleiben in der Liste
MAX_OPEN_PER_BORROWER = 3
RATE_HISTORY = 200


# --- Einstellungen ---------------------------------------------------------------
@dataclass
class BankSettings:
    start_rate: float = 0.04          # Leitzins zu Beginn (Jahreszins)
    rate_min: float = 0.0
    rate_max: float = 0.12
    year_days: int = 30               # Weltage je Weltjahr
    savings_share: float = 0.6        # Sparzins = Leitzins * savings_share
    max_spread: float = 0.10          # Risikoaufschlag bei Bonität 0
    min_score: float = 40.0           # Mindestbonität (0..100) für einen Kredit
    loan_cap_share: float = 0.6       # Kreditvolumen höchstens so viel wie die Geldmenge in der Welt
    min_amount: int = 1000            # Cent
    min_term_days: int = 2
    max_term_days: int = 90
    dunning_limit: int = 3            # verpasste Raten bis zur Insolvenzmeldung (Mahnung 1, 2, dann Ausfall)
    max_rate_step: float = 0.01       # das Sprachmodell darf den Zins höchstens so weit verschieben
    premium: dict[str, float] = field(default_factory=lambda: {
        KIND_FIRM: 0.01, KIND_CITIZEN: 0.02, KIND_CITY: 0.0, KIND_STATE: 0.0})
    income_share: dict[str, float] = field(default_factory=lambda: {
        KIND_FIRM: 0.4, KIND_CITIZEN: 0.3, KIND_CITY: 0.4, KIND_STATE: 0.4})


# --- Kredit ----------------------------------------------------------------------
@dataclass
class Loan:
    id: int
    borrower: str            # Kennung: Konto, bei Bürgern "buerger:<stadt>:<nr>"
    kind: str
    account: str             # Ledger-Konto, über das gezahlt wird
    principal: int
    outstanding: int
    rate: float              # Jahreszins, fest bei Vergabe
    term_days: int
    installment: int
    granted_tick: int
    next_due: int
    score: float = 0.0
    purpose: str = ""
    status: str = "laufend"  # laufend, gemahnt, getilgt, ausgefallen
    missed: int = 0
    paid_installments: int = 0
    interest_paid: int = 0
    written_off: int = 0
    node: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATES


# --- Gehirn des Bankchefs ----------------------------------------------------------
@dataclass
class BankContext:
    tick: int
    rate: float
    min_score: float
    price_index: float        # mittlerer Preis / Richtwert, 1.0 = stabil
    circulation: int          # Geld in der Welt (ohne System-Konten)
    loan_volume: int
    savings_volume: int
    default_rate: float       # Anteil ausgefallener Kredite an allen Krediten (0..1)
    late_loans: int
    manual_rate: float | None


@dataclass
class BankDecision:
    rate: float
    min_score: float
    note: str = ""
    source: str = "regeln"


class RuleBankStrategist:
    """Einfache Taylor-artige Regel: teurer Preise -> Zins rauf, Deflation -> Zins runter,
    viele Ausfälle oder überhitzte Kreditvergabe -> vorsichtiger."""

    name = "regeln"
    asynchronous = False

    def __init__(self, settings: BankSettings | None = None):
        self.settings = settings or BankSettings()

    def decide(self, ctx: BankContext) -> BankDecision:
        s = self.settings
        rate, score, why = ctx.rate, ctx.min_score, []
        if ctx.price_index > 1.08:
            rate += 0.005; why.append("Preise deutlich über Richtwert")
        elif ctx.price_index > 1.03:
            rate += 0.0025; why.append("Preise leicht über Richtwert")
        elif ctx.price_index < 0.92:
            rate -= 0.005; why.append("Preise deutlich unter Richtwert")
        elif ctx.price_index < 0.97:
            rate -= 0.0025; why.append("Preise leicht unter Richtwert")
        else:
            rate += (s.start_rate - rate) * 0.1; why.append("Preise stabil, Zins nähert sich dem Normalwert")
        ratio = ctx.loan_volume / ctx.circulation if ctx.circulation > 0 else 0.0
        if ratio > s.loan_cap_share * 0.8:
            rate += 0.0025; score += 2; why.append("Kreditvolumen nahe der Obergrenze")
        if ctx.default_rate > 0.15:
            rate += 0.0025; score += 5; why.append("viele Zahlungsausfälle")
        elif ctx.default_rate < 0.03 and ctx.late_loans == 0:
            score -= 1
        rate = max(s.rate_min, min(s.rate_max, round(rate, 4)))
        score = max(25.0, min(70.0, score))
        return BankDecision(rate, score, "; ".join(why) or "keine Änderung", self.name)


SYSTEM_PROMPT = ("Du bist der Chef einer Zentralbank in einer simulierten Wirtschaft. Du setzt den Leitzins und die "
                 "Mindestbonität für Kredite. Antworte ausschließlich mit JSON.")
SCHEMA_HINT = {"rate": "neuer Leitzins als Jahreszins, z. B. 0.035", "min_score": "Mindestbonität 25..70",
               "note": "eine Begründung in einem Satz"}


class OllamaBankStrategist:
    """Fragt ein lokales Sprachmodell. Abweichungen vom Regelvorschlag sind begrenzt, bei Fehlern gilt
    der Regelvorschlag (Muster wie OllamaStrategist der Firmen)."""

    name = "ollama"
    asynchronous = True

    def __init__(self, settings: BankSettings | None = None, client: Any = None,
                 chat: Callable[[list[dict[str, str]]], str] | None = None,
                 fallback: RuleBankStrategist | None = None):
        self.settings = settings or BankSettings()
        self.fallback = fallback or RuleBankStrategist(self.settings)
        self._chat = chat or (client.chat if client else None)
        if self._chat is None:
            raise ValueError("OllamaBankStrategist braucht einen Client oder eine chat-Funktion")

    def decide(self, ctx: BankContext) -> BankDecision:
        base = self.fallback.decide(ctx)
        info = {"tick": ctx.tick, "leitzins": ctx.rate, "preisindex": round(ctx.price_index, 3),
                "geldmenge_cent": ctx.circulation, "kreditvolumen_cent": ctx.loan_volume,
                "spareinlagen_cent": ctx.savings_volume, "ausfallquote": round(ctx.default_rate, 3),
                "ueberfaellige_kredite": ctx.late_loans, "mindestbonitaet": ctx.min_score,
                "vorschlag_der_regeln": {"rate": base.rate, "min_score": base.min_score, "note": base.note}}
        try:
            raw = self._chat([{"role": "system", "content": SYSTEM_PROMPT},
                              {"role": "user", "content": "Lage:\n" + json.dumps(info, ensure_ascii=False) +
                               "\n\nAntwortformat (JSON):\n" + json.dumps(SCHEMA_HINT, ensure_ascii=False)}])
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("Antwort ist kein JSON-Objekt")
            s = self.settings
            rate = float(data["rate"])
            if not math.isfinite(rate):
                raise ValueError("Zins ist keine Zahl")
            rate = max(ctx.rate - s.max_rate_step, min(ctx.rate + s.max_rate_step, rate))
            rate = max(s.rate_min, min(s.rate_max, round(rate, 4)))
            score = float(data.get("min_score", base.min_score))
            score = max(25.0, min(70.0, score)) if math.isfinite(score) else base.min_score
            return BankDecision(rate, score, str(data.get("note") or base.note)[:300], self.name)
        except Exception as e:   # LLMError, ValueError, KeyError, TypeError ...
            log.warning("Sprachmodell der Bank unbrauchbar (%s) – Regeln übernehmen", e)
            base.note += f" (Modell nicht verfügbar: {str(e)[:80]})"
            return base


# --- Die Bank ----------------------------------------------------------------------
class Bank:
    """``world`` liefert ledger, config, market, labor, logs, broker, owners, tick und _own()."""

    def __init__(self, world: Any, strategist: Any = None, settings: BankSettings | None = None):
        self.world = world
        self.settings = settings or BankSettings()
        self.strategist = strategist or RuleBankStrategist(self.settings)
        self._lock = threading.RLock()
        self.rate = self.settings.start_rate
        self.manual_rate: float | None = None
        self.frozen = False
        self.blocked: set[str] = set()
        self.min_score = self.settings.min_score
        self.note = "Noch keine Entscheidung."
        self.source = "start"
        self.last_policy_tick = 0
        self.loans: dict[int, Loan] = {}
        self.next_id = 1
        self.defaults: dict[str, int] = {}
        self.insolvencies: list[dict[str, Any]] = []
        self.counters = {"interest_income": 0, "interest_paid_savings": 0, "written_off": 0,
                         "recovered": 0, "created": 0, "destroyed": 0}
        self.rate_history: deque[tuple[int, float]] = deque(maxlen=RATE_HISTORY)
        self._pending: BankDecision | None = None
        self._thread: threading.Thread | None = None
        self._dirty = False

    # --- Hilfen ----------------------------------------------------------------
    @property
    def ledger(self):
        return self.world.ledger

    @property
    def ticks_per_day(self) -> int:
        return max(1, 1440 // max(1, self.world.config.minutes_per_tick))

    @property
    def savings_rate(self) -> float:
        return round(self.rate * self.settings.savings_share, 4)

    def _log(self, text: str, level: str = "info", tick: int | None = None) -> None:
        self.world.logs.add("master", text, level=level, agent="zentralbank",
                            tick=self.world.tick if tick is None else tick)

    # --- Persistenz --------------------------------------------------------------
    def setup(self) -> None:
        self.ledger.ensure_account(SYSTEM_BANK, "Zentralbank", "system", allow_negative=True)
        raw = self.ledger.get_meta(META_KEY)
        if raw:
            try:
                self.from_state(json.loads(raw))
            except (ValueError, TypeError, KeyError) as e:
                self._log(f"Bankzustand unlesbar, starte neu: {e}", "error")
        if not self.rate_history:
            self.rate_history.append((self.world.tick, self.rate))

    def to_state(self) -> dict[str, Any]:
        with self._lock:
            return {"v": 1, "rate": self.rate, "manual_rate": self.manual_rate, "frozen": self.frozen,
                    "blocked": sorted(self.blocked), "min_score": self.min_score, "note": self.note,
                    "source": self.source, "last_policy_tick": self.last_policy_tick, "next_id": self.next_id,
                    "loans": [l.to_dict() for l in self.loans.values()], "defaults": dict(self.defaults),
                    "insolvencies": list(self.insolvencies[-100:]), "counters": dict(self.counters),
                    "rate_history": [list(x) for x in self.rate_history]}

    def from_state(self, state: dict[str, Any]) -> "Bank":
        with self._lock:
            self.rate = float(state.get("rate", self.rate))
            mr = state.get("manual_rate")
            self.manual_rate = None if mr is None else float(mr)
            self.frozen = bool(state.get("frozen", False))
            self.blocked = {str(b) for b in state.get("blocked", [])}
            self.min_score = float(state.get("min_score", self.min_score))
            self.note = str(state.get("note", self.note))
            self.source = str(state.get("source", self.source))
            self.last_policy_tick = int(state.get("last_policy_tick", 0))
            self.next_id = int(state.get("next_id", 1))
            self.loans = {}
            for d in state.get("loans", []):
                loan = Loan(**{k: v for k, v in d.items() if k in Loan.__dataclass_fields__})
                self.loans[loan.id] = loan
            self.defaults = {str(k): int(v) for k, v in (state.get("defaults") or {}).items()}
            self.insolvencies = list(state.get("insolvencies", []))
            self.counters.update({k: int(v) for k, v in (state.get("counters") or {}).items()})
            self.rate_history = deque(((int(t), float(r)) for t, r in state.get("rate_history", [])),
                                      maxlen=RATE_HISTORY)
        return self

    def save(self) -> None:
        self.ledger.set_meta(META_KEY, json.dumps(self.to_state(), separators=(",", ":")))
        self._dirty = False

    # --- Konten ------------------------------------------------------------------
    def savings_account(self, owner: str) -> str:
        return SAVINGS_PREFIX + owner

    def savings_balance(self, owner: str) -> int:
        acc = self.savings_account(owner)
        return self.ledger.balance(acc) if self.ledger.has_account(acc) else 0

    def savings_volume(self) -> int:
        return sum(a["balance"] for a in self.ledger.accounts("savings"))

    # --- Kennzahlen ----------------------------------------------------------------
    def circulation(self) -> int:
        return sum(a["balance"] for a in self.ledger.accounts() if a["kind"] != "system")

    def price_index(self) -> float:
        goods = [g for g in self.world.market.snapshot(with_history=False) if g.get("base_price")]
        if not goods:
            return 1.0
        return sum(g["last_price"] / g["base_price"] for g in goods) / len(goods)

    def loan_volume(self) -> int:
        return sum(l.outstanding for l in self.loans.values() if l.is_open)

    def _debt(self, borrower: str) -> int:
        return sum(l.outstanding for l in self.loans.values() if l.is_open and l.borrower == borrower)

    def _open_count(self, borrower: str) -> int:
        return sum(1 for l in self.loans.values() if l.is_open and l.borrower == borrower)

    def _late(self, borrower: str) -> int:
        return sum(1 for l in self.loans.values() if l.is_open and l.borrower == borrower and l.missed)

    def _income_day(self, account: str, tick: int) -> int:
        """Einnahmen des Kontos pro Weltag (letzte bis zu 3 Tage), ohne Kredit-, Spar- und Startgeld."""
        tpd = self.ticks_per_day
        window = max(1, min(tick, 3 * tpd))
        led = self.ledger
        with led._lock:
            total = led._conn.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE dst = ? AND tick > ? "
                "AND kind NOT LIKE 'loan%' AND kind NOT LIKE 'savings%' AND kind != 'start_capital'",
                (account, tick - window)).fetchone()[0]
        return int(total * tpd / window)

    # --- Bonität ---------------------------------------------------------------------
    @staticmethod
    def annuity(principal: int, annual_rate: float, term_days: int, year_days: int) -> int:
        r = annual_rate / year_days
        if r <= 0:
            return max(1, math.ceil(principal / term_days))
        return max(1, math.ceil(principal * r / (1 - (1 + r) ** -term_days)))

    def score(self, assets: int, income_day: int, debt: int, amount: int, term: int, kind: str,
              defaults: int = 0, late: int = 0) -> float:
        share = self.settings.income_share[kind]
        cover = (assets * 0.5 + income_day * term * share) / max(1, debt + amount)
        return max(0.0, round(min(100.0, cover * 50) - 25 * defaults - 10 * late, 1))

    def quote_rate(self, score: float, kind: str) -> float:
        spread = (100.0 - score) / 100.0 * self.settings.max_spread
        r = self.rate + spread + self.settings.premium[kind]
        return round(min(r, self.settings.rate_max + self.settings.max_spread), 4)

    # --- Kreditantrag ------------------------------------------------------------------
    def request(self, kind: str, borrower: str, account: str, amount: int, term_days: int, *,
                tick: int, assets: int | None = None, income_day: int | None = None, node: str | None = None,
                purpose: str = "", force: bool = False) -> dict[str, Any]:
        """Prüft einen Antrag und zahlt bei Zusage sofort aus. Gibt immer ein Ergebnis zurück
        (approved True/False mit Begründung); Fehler in den Eingaben werfen ValueError."""
        if kind not in KINDS:
            raise ValueError(f"unbekannte Art Kreditnehmer: {kind}")
        s = self.settings
        amount, term_days = int(amount), int(term_days)
        if amount < s.min_amount:
            return self._reject(borrower, f"Betrag unter dem Mindestbetrag ({s.min_amount} Cent)")
        if not s.min_term_days <= term_days <= s.max_term_days:
            return self._reject(borrower, f"Laufzeit muss {s.min_term_days} bis {s.max_term_days} Tage sein")
        with self._lock:
            if self.frozen and not force:
                return self._reject(borrower, "Kreditvergabe ist gesperrt (Eingriff der Leitstelle)")
            if (borrower in self.blocked or account in self.blocked) and not force:
                return self._reject(borrower, "Kreditnehmer ist gesperrt (Eingriff der Leitstelle)")
            if self._open_count(borrower) >= MAX_OPEN_PER_BORROWER and not force:
                return self._reject(borrower, "zu viele laufende Kredite")
            if self._late(borrower) and not force:
                return self._reject(borrower, "es gibt überfällige Raten")
            debt = self._debt(borrower)
            if assets is None:
                assets = max(0, self.ledger.balance(account)) + self.savings_balance(account)
            if income_day is None:
                income_day = self._income_day(account, tick)
            cap = int(self.circulation() * s.loan_cap_share)
            share = s.income_share[kind]
            balance = max(0, self.ledger.balance(account))
            last_reason = "Bonität zu schwach"
            for frac in ((1.0,) if force else (1.0, 0.75, 0.5)):
                amt = int(amount * frac)
                if amt < s.min_amount:
                    break
                score = self.score(assets, income_day, debt, amt, term_days, kind, self.defaults.get(borrower, 0),
                                   self._late(borrower))
                rate = self.quote_rate(score, kind)
                inst = self.annuity(amt, rate, term_days, s.year_days)
                if not force:
                    if self.loan_volume() + amt > cap:
                        last_reason = "Kreditobergrenze der Zentralbank erreicht"
                        continue
                    if score < self.min_score:
                        last_reason = f"Bonität {score:.0f} unter dem Mindestwert {self.min_score:.0f}"
                        continue
                    if inst > max(income_day * share, balance / 10):
                        last_reason = "Rate wäre nicht tragbar"
                        continue
                loan = self._grant(kind, borrower, account, amt, rate, term_days, inst, score, tick, node, purpose)
                return {"ok": True, "approved": True, "partial": amt < amount, "amount": amt, "rate": rate,
                        "installment": inst, "term_days": term_days, "score": score, "loan": loan.to_dict(),
                        "reason": "genehmigt" if amt == amount else f"teilweise genehmigt ({amt} von {amount})"}
            return self._reject(borrower, last_reason)

    def _reject(self, borrower: str, reason: str) -> dict[str, Any]:
        self._log(f"Kredit für {borrower} abgelehnt: {reason}")
        return {"ok": True, "approved": False, "reason": reason, "amount": 0}

    def _grant(self, kind, borrower, account, amount, rate, term, inst, score, tick, node, purpose) -> Loan:
        src_dst_ok = self.ledger.has_account(account)
        if not src_dst_ok:
            raise ValueError(f"Konto {account} gibt es nicht")
        loan = Loan(id=self.next_id, borrower=borrower, kind=kind, account=account, principal=amount,
                    outstanding=amount, rate=rate, term_days=term, installment=inst, granted_tick=tick,
                    next_due=tick + self.ticks_per_day, score=score, purpose=purpose[:120], node=node)
        self.ledger.transfer(SYSTEM_BANK, account, amount, "loan_disburse",
                             f"Kredit #{loan.id} ({kind}, {rate:.2%}, {term} Tage)", tick)
        self.next_id += 1
        self.loans[loan.id] = loan
        self.counters["created"] += amount
        self._dirty = True
        self._log(f"Kredit #{loan.id} an {borrower}: {amount} Cent zu {rate:.2%}, {term} Tage, "
                  f"Bonität {score:.0f}", tick=tick)
        self._prune()
        return loan

    def _prune(self) -> None:
        closed = [l for l in self.loans.values() if not l.is_open]
        for l in sorted(closed, key=lambda x: x.id)[:-CLOSED_KEEP]:
            del self.loans[l.id]

    # --- Anfragen der Knoten --------------------------------------------------------
    def handle(self, node: Any, typ: str, data: dict[str, Any], tick: int) -> dict[str, Any]:
        if typ == m.T_APPLY_CREDIT:
            return self._handle_apply(node, data, tick)
        if typ == m.T_SAVINGS:
            return self._handle_savings(node, data, tick)
        raise ValueError(f"Bank kennt den Nachrichtentyp nicht: {typ}")

    def _handle_apply(self, node: Any, data: dict[str, Any], tick: int) -> dict[str, Any]:
        w, cfg = self.world, self.world.config
        kind = str(data.get("kind", KIND_FIRM))
        amount, term = int(data["amount"]), int(data.get("term_days", 14))
        purpose = str(data.get("purpose", ""))
        if kind == KIND_FIRM:
            acc = w._own(node, data["account"])
            if not any(f.id == acc for f in cfg.firms):
                raise ValueError(f"{acc} ist keine Firma")
            return self.request(kind, acc, acc, amount, term, tick=tick, node=node.id, purpose=purpose)
        if kind == KIND_CITY:
            acc = w._own(node, data.get("account") or data.get("city"))
            city = next((c for c in cfg.cities if c.id == acc), None)
            if city is None:
                raise ValueError(f"{acc} ist keine Stadtkasse")
            return self.request(kind, acc, acc, amount, term, tick=tick, node=node.id, purpose=purpose)
        if kind == KIND_CITIZEN:
            city_id, cid = str(data["city"]), int(data["cid"])
            city = next((c for c in cfg.cities if c.id == city_id), None)
            if city is None or w.owners.get(city_id) != node.id:
                raise PermissionError(f"Knoten {node.id} darf nicht für {city_id} sprechen")
            hh = city.households_account
            contract = w.labor.contracts.get((city_id, cid))
            income_day = (contract.wage * self.ticks_per_day) if contract else 0
            wealth = max(0, min(int(data.get("wealth", 0)), self.ledger.balance(hh)))
            res = self.request(kind, f"buerger:{city_id}:{cid}", hh, amount, term, tick=tick, assets=wealth,
                               income_day=income_day, node=node.id, purpose=purpose)
            if res.get("approved"):
                res["city"], res["cid"] = city_id, cid
            return res
        raise ValueError("Kredite gibt es nur für firma, stadt und buerger")

    def _handle_savings(self, node: Any, data: dict[str, Any], tick: int) -> dict[str, Any]:
        acc = self.world._own(node, data["account"])
        action, amount = str(data.get("action", "")), int(data.get("amount", 0))
        return self.savings(acc, action, amount, tick)

    def savings(self, owner: str, action: str, amount: int, tick: int) -> dict[str, Any]:
        """Einzahlen oder abheben. Wirft LedgerError (z. B. zu wenig Geld), dann ist nichts verändert."""
        if action not in ("deposit", "withdraw"):
            raise ValueError("action muss deposit oder withdraw sein")
        sav = self.savings_account(owner)
        name = self.ledger.account(owner)["name"]
        with self._lock:
            self.ledger.ensure_account(sav, f"Sparkonto {name}", "savings", tick=tick)
            if action == "deposit":
                self.ledger.transfer(owner, sav, amount, "savings_deposit", "Einzahlung Sparkonto", tick)
            else:
                self.ledger.transfer(sav, owner, amount, "savings_withdraw", "Abhebung Sparkonto", tick)
        return {"ok": True, "savings_balance": self.ledger.balance(sav), "savings_rate": self.savings_rate}

    def manual_loan(self, account: str, amount: int, term_days: int, tick: int) -> dict[str, Any]:
        """Leitstelle: Kredit ohne Bonitätsprüfung (z. B. an den Staat), aber zum aktuellen Leitzins."""
        cfg = self.world.config
        if account == SYSTEM_STATE:
            kind = KIND_STATE
        elif any(f.id == account for f in cfg.firms):
            kind = KIND_FIRM
        elif any(c.id == account for c in cfg.cities):
            kind = KIND_CITY
        else:
            raise ValueError(f"Für {account} gibt es keine Kreditart (erlaubt: Firma, Stadtkasse, Staat)")
        return self.request(kind, account, account, amount, term_days, tick=tick, assets=0, income_day=0,
                            node=self.world.owners.get(account), purpose="Eingriff der Leitstelle", force=True)

    # --- Schnittstelle für Gericht/Insolvenz (master/insolvency.py) ---------------------------
    def debt(self, account: str) -> int:
        """Offene Schulden eines Kontos bei der Bank (Cent)."""
        with self._lock:
            return self._debt(account)

    def grant_loan(self, account: str, amount: int, *, tick: int, purpose: str = "", borrower: Any = None) -> int:
        """Firmengründung: Kredit auf ein Firmenkonto ohne Stadt-Bonitätsprüfung der Gründer, aber zum Leitzins.
        Gibt den bewilligten Betrag zurück (0 = abgelehnt)."""
        try:
            res = self.request(KIND_FIRM, account, account, int(amount), 30, tick=tick, assets=0, income_day=0,
                               node=self.world.owners.get(account), purpose=purpose or "Firmengründung", force=True)
        except (ValueError, KeyError):
            return 0
        return int(res.get("amount", 0)) if res.get("approved") else 0

    def settle_on_insolvency(self, account: str, estate: int, tick: int) -> int:
        """Aus der Masse bedienen: zahlt bis zur Höhe der Schulden an die Bank, schreibt den Rest ab."""
        paid = 0
        with self._lock:
            for loan in [l for l in self.loans.values() if l.is_open and l.borrower == account]:
                pay = min(max(0, estate - paid), loan.outstanding)
                if pay > 0:
                    self.ledger.transfer(account, SYSTEM_BANK, pay, "loan_recovery",
                                         f"Insolvenzmasse Kredit #{loan.id}", tick)
                    self.counters["recovered"] += pay
                    self.counters["destroyed"] += pay
                    paid += pay
                loan.written_off = loan.outstanding - pay
                loan.outstanding = 0
                loan.status = "ausgefallen"
                self.counters["written_off"] += loan.written_off
            self._dirty = True
        return paid

    # --- Eingriffe der Leitstelle ------------------------------------------------------
    def set_rate(self, rate: float | None, tick: int | None = None) -> dict[str, Any]:
        """Leitzins von Hand festsetzen (rate=None gibt ihn an den Bankchef zurück)."""
        with self._lock:
            if rate is None:
                self.manual_rate = None
                self._log("Eingriff: Leitzins wieder dem Bankchef überlassen", "warning", tick)
            else:
                rate = float(rate)
                if not math.isfinite(rate) or not self.settings.rate_min <= rate <= self.settings.rate_max:
                    raise ValueError(f"Leitzins muss zwischen {self.settings.rate_min:.0%} und "
                                     f"{self.settings.rate_max:.0%} liegen")
                self.manual_rate = rate
                self._apply_rate(rate, "Eingriff der Leitstelle", tick)
                self._log(f"Eingriff: Leitzins von Hand auf {rate:.2%} gesetzt", "warning", tick)
            self._dirty = True
            self.save()
        return {"rate": self.rate, "manual_rate": self.manual_rate}

    def set_frozen(self, frozen: bool) -> None:
        with self._lock:
            self.frozen = bool(frozen)
            self._log("Eingriff: Kreditvergabe " + ("gesperrt" if frozen else "freigegeben"), "warning")
            self.save()

    def set_blocked(self, borrower: str, blocked: bool) -> None:
        with self._lock:
            (self.blocked.add if blocked else self.blocked.discard)(str(borrower))
            self._log(f"Eingriff: {borrower} für Kredite " + ("gesperrt" if blocked else "freigegeben"), "warning")
            self.save()

    def _apply_rate(self, rate: float, note: str, tick: int | None) -> None:
        tick = self.world.tick if tick is None else tick
        if abs(rate - self.rate) > 1e-9:
            self._log(f"Leitzins {self.rate:.2%} -> {rate:.2%} ({note})", tick=tick)
        self.rate = rate
        self.rate_history.append((tick, rate))

    # --- Takt ----------------------------------------------------------------------------
    def step(self, tick: int) -> list[tuple[str, dict[str, Any]]]:
        """Einmal pro Tick (im Master-Takt). Gibt Benachrichtigungen (Knoten, Inhalt) zurück,
        die der Aufrufer nach dem Takt über publish() verschickt."""
        out: list[tuple[str, dict[str, Any]]] = []
        with self._lock:
            if self._pending is not None:
                self._apply_decision(self._pending, tick)
                self._pending = None
            if tick % self.ticks_per_day == 0 and tick > self.last_policy_tick:
                self._policy_day(tick)
                self._pay_savings_interest(tick, out)
            for loan in [l for l in self.loans.values() if l.is_open and l.next_due <= tick]:
                self._collect(loan, tick, out)
            if self._dirty or tick % 12 == 0:
                self.save()
        return out

    def publish(self, out: list[tuple[str, dict[str, Any]]], tick: int) -> None:
        for node, payload in out:
            if node:
                self.world.broker.publish(m.ch_reply(node), m.make_message(m.T_CREDIT_RESULT, "master", payload, tick))

    # --- Bankchef --------------------------------------------------------------------------
    def context(self, tick: int) -> BankContext:
        loans = list(self.loans.values())
        bad = sum(1 for l in loans if l.status == "ausgefallen")
        return BankContext(
            tick=tick, rate=self.rate, min_score=self.min_score, price_index=self.price_index(),
            circulation=self.circulation(), loan_volume=self.loan_volume(), savings_volume=self.savings_volume(),
            default_rate=bad / len(loans) if loans else 0.0,
            late_loans=sum(1 for l in loans if l.is_open and l.missed), manual_rate=self.manual_rate)

    def _policy_day(self, tick: int) -> None:
        self.last_policy_tick = tick
        ctx = self.context(tick)
        if getattr(self.strategist, "asynchronous", False):
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._decide_async, args=(ctx,), daemon=True,
                                                name="bankchef")
                self._thread.start()
            return
        self._apply_decision(self._decide(ctx), tick)

    def _decide(self, ctx: BankContext) -> BankDecision:
        try:
            return self.strategist.decide(ctx)
        except Exception as e:     # eine kaputte Strategie darf die Welt nicht anhalten
            log.exception("Bankstrategie fehlgeschlagen")
            return RuleBankStrategist(self.settings).decide(ctx) if not isinstance(
                self.strategist, RuleBankStrategist) else BankDecision(ctx.rate, ctx.min_score, f"Fehler: {e}",
                                                                        "regeln")

    def _decide_async(self, ctx: BankContext) -> None:
        decision = self._decide(ctx)
        with self._lock:
            self._pending = decision

    def _apply_decision(self, d: BankDecision, tick: int) -> None:
        s = self.settings
        self.min_score = max(25.0, min(70.0, d.min_score))
        self.note, self.source = d.note, d.source
        if self.manual_rate is None:
            self._apply_rate(max(s.rate_min, min(s.rate_max, d.rate)), d.note, tick)
        self._dirty = True

    # --- Sparzinsen -------------------------------------------------------------------------
    def _pay_savings_interest(self, tick: int, out: list) -> None:
        rate = self.savings_rate
        if rate <= 0:
            return
        for acc in self.ledger.accounts("savings"):
            interest = int(acc["balance"] * rate / self.settings.year_days)
            if interest <= 0:
                continue
            self.ledger.transfer(SYSTEM_BANK, acc["id"], interest, "savings_interest",
                                 f"Sparzinsen {rate:.2%} p. a.", tick)
            self.counters["interest_paid_savings"] += interest
            self.counters["created"] += interest
            owner = acc["id"][len(SAVINGS_PREFIX):]
            out.append((self.world.owners.get(owner), {"event": "savings_interest", "account": owner,
                                                       "amount": interest, "rate": rate}))
            self._dirty = True

    # --- Raten einziehen, Mahnwesen ------------------------------------------------------------
    def _collect(self, loan: Loan, tick: int, out: list) -> None:
        s, tpd = self.settings, self.ticks_per_day
        led = self.ledger
        interest = int(round(loan.outstanding * loan.rate / s.year_days))
        pay = min(max(loan.installment, interest + 1), loan.outstanding + interest)
        acc = led.account(loan.account)
        if acc["allow_negative"] or acc["balance"] >= pay:
            principal = pay - interest
            with led._tx():
                if principal > 0:
                    led.transfer(loan.account, SYSTEM_BANK, principal, "loan_repay",
                                 f"Tilgung Kredit #{loan.id}", tick)
                if interest > 0:
                    led.transfer(loan.account, SYSTEM_BANK, interest, "loan_interest",
                                 f"Zinsen Kredit #{loan.id}", tick)
            loan.outstanding -= principal
            loan.interest_paid += interest
            loan.paid_installments += 1
            loan.missed = 0
            loan.status = "laufend"
            loan.next_due = tick + tpd
            self.counters["interest_income"] += interest
            self.counters["destroyed"] += principal + interest
            self._dirty = True
            payload = {"event": "installment", "loan": loan.id, "borrower": loan.borrower, "amount": pay,
                       "principal": principal, "interest": interest, "outstanding": loan.outstanding}
            if loan.outstanding <= 0:
                loan.status = "getilgt"
                payload["event"] = "paid_off"
                self._log(f"Kredit #{loan.id} von {loan.borrower} vollständig getilgt", tick=tick)
            out.append((loan.node or self.world.owners.get(loan.account), self._tag(loan, payload)))
            return
        # Zahlung ausgeblieben: Zinsen laufen weiter (werden dem Kredit zugeschlagen), Mahnung
        loan.outstanding += interest
        loan.missed += 1
        loan.next_due = tick + tpd
        self._dirty = True
        node = loan.node or self.world.owners.get(loan.account)
        if loan.missed < s.dunning_limit:
            loan.status = "gemahnt"
            self._log(f"Mahnung {loan.missed} für {loan.borrower}: Rate von {pay} Cent für Kredit #{loan.id} "
                      f"nicht bezahlt", "warning", tick)
            out.append((node, self._tag(loan, {"event": "reminder", "loan": loan.id, "level": loan.missed,
                                               "amount": pay, "outstanding": loan.outstanding})))
        else:
            self._default(loan, tick, out, node)

    @staticmethod
    def _tag(loan: Loan, payload: dict[str, Any]) -> dict[str, Any]:
        """Bürger-Kredite tragen Stadt und Bürger-Nummer, damit der Stadt-Knoten die Börse findet."""
        if loan.kind == KIND_CITIZEN:
            _, city, cid = loan.borrower.split(":")
            payload.update({"kind": KIND_CITIZEN, "city": city, "cid": int(cid)})
        else:
            payload["kind"] = loan.kind
        return payload

    def _default(self, loan: Loan, tick: int, out: list, node: str | None) -> None:
        """Dritte verpasste Rate: Restguthaben pfänden (Firmen, Städte), Rest abschreiben,
        Insolvenz melden."""
        led = self.ledger
        recovered = 0
        if loan.kind in (KIND_FIRM, KIND_CITY):
            avail = max(0, led.balance(loan.account))
            recovered = min(avail, loan.outstanding)
            if recovered > 0:
                led.transfer(loan.account, SYSTEM_BANK, recovered, "loan_recovery",
                             f"Pfändung Kredit #{loan.id}", tick)
                self.counters["recovered"] += recovered
                self.counters["destroyed"] += recovered
        loan.written_off = loan.outstanding - recovered
        loan.outstanding = 0
        loan.status = "ausgefallen"
        self.counters["written_off"] += loan.written_off
        self.defaults[loan.borrower] = self.defaults.get(loan.borrower, 0) + 1
        entry = {"tick": tick, "borrower": loan.borrower, "kind": loan.kind, "loan": loan.id,
                 "written_off": loan.written_off, "recovered": recovered}
        self.insolvencies.append(entry)
        self._log(f"INSOLVENZMELDUNG: {loan.borrower} bedient Kredit #{loan.id} nicht mehr "
                  f"(gepfändet {recovered}, abgeschrieben {loan.written_off} Cent)", "error", tick)
        out.append((node, self._tag(loan, {"event": "insolvency", "loan": loan.id, "written_off": loan.written_off,
                                           "recovered": recovered})))
        hook = getattr(self.world, "on_insolvency", None)       # Gericht o. Ä. kann sich einklinken
        if callable(hook):
            hook(entry)

    # --- Anzeige -----------------------------------------------------------------------------
    def balance_sheet(self) -> dict[str, int]:
        c = self.counters
        receivables, savings = self.loan_volume(), self.savings_volume()
        profit = c["interest_income"] - c["interest_paid_savings"] - c["written_off"]
        return {"forderungen": receivables, "spareinlagen": savings,
                "geld_netto_geschaffen": -self.ledger.balance(SYSTEM_BANK),
                "zinsertrag": c["interest_income"], "sparzinsen_gezahlt": c["interest_paid_savings"],
                "abschreibungen": c["written_off"], "gepfaendet": c["recovered"], "ergebnis": profit}

    def loans_list(self, status: str | None = None, borrower: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = [l for l in self.loans.values()
                     if (not status or l.status == status or (status == "offen" and l.is_open))
                     and (not borrower or l.borrower == borrower)]
        return [l.to_dict() for l in sorted(items, key=lambda x: -x.id)]

    def summary(self) -> dict[str, Any]:
        with self._lock:
            loans = list(self.loans.values())
            return {
                "rate": self.rate, "savings_rate": self.savings_rate, "manual_rate": self.manual_rate,
                "frozen": self.frozen, "blocked": sorted(self.blocked), "min_score": self.min_score,
                "note": self.note, "source": self.source, "strategist": self.strategist.name,
                "loan_volume": self.loan_volume(), "savings_volume": self.savings_volume(),
                "circulation": self.circulation(), "cap": int(self.circulation() * self.settings.loan_cap_share),
                "open_loans": sum(1 for l in loans if l.is_open), "late_loans": sum(1 for l in loans if l.is_open and l.missed),
                "defaulted_loans": sum(1 for l in loans if l.status == "ausgefallen"),
                "balance_sheet": self.balance_sheet(), "price_index": round(self.price_index(), 3),
                "loans": self.loans_list()[:60], "insolvencies": list(self.insolvencies[-20:])[::-1],
                "rate_history": [list(x) for x in self.rate_history][-60:],
                "savings": [{"account": a["id"][len(SAVINGS_PREFIX):], "name": a["name"], "balance": a["balance"]}
                            for a in self.ledger.accounts("savings") if a["balance"] > 0],
            }
