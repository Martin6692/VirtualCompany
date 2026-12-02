"""Insolvenz und Neugründung.

Gericht „Recht & Ordnung“ (Zentralfirma im Master) prüft alle ``check_every`` Ticks jede Firma:

- **Überschuldet:** Vermögen (Konto + Lager zu Marktpreisen) kleiner als Verbindlichkeiten
  (Bankkredit, Lohnrückstände).
- **Zahlungsunfähig:** Lohnrückstände, und das Konto reicht nicht einmal für einen Lohntag.

Hält der Zustand ``grace_checks`` Prüfungen in Folge an, eröffnet das Gericht das Verfahren:

1. Aufträge am Markt und Stellen streichen, Patente freigeben.
2. Lager wird vom Staat zum Zwangsverkaufspreis (``liquidation_rate`` des Marktpreises) übernommen.
3. Verteilung der Masse in fester Rangfolge: Gerichtskosten, Lohnrückstände der Beschäftigten,
   Bank (über die schmale Schnittstelle, siehe unten), Rest an den Staat.
4. Alle Beschäftigten werden entlassen und sind arbeitslos (Arbeitsmarkt, Arbeitslosengeld der Stadt).
5. Der Platz (Firmenkonto und Client-Rechner) wird **frei**, der Rechner pausiert.

Neugründung: Ein Bürger mit Idee schickt ``found_firm`` {city, citizen, name, product, savings, loan}.
Der Master vergibt einen freien Platz, bucht die Ersparnisse vom Haushaltskonto auf das Firmenkonto,
holt optional einen Kredit der Bank, meldet die Firma an (Rezept für das Produkt) und weckt den Rechner
mit der Nachricht ``founded``. Der Rechner bekommt einen neuen Chef.

Schmale Bank-Schnittstelle (``world.bank``, wird von master/bank.py geliefert; alles optional, fehlt
sie, gilt der Rückfall ohne Kredit, Gründung nur aus Ersparnissen):

    bank.debt(account) -> int                      Schulden der Firma bei der Bank (Cent)
    bank.grant_loan(account, amount, *, tick, purpose, borrower) -> int   bewilligter Betrag (0 = abgelehnt)
    bank.settle_on_insolvency(account, estate, tick) -> int               aus der Masse gezahlt (Bank bucht selbst)
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any

from virtualcompany.common import messages as m
from virtualcompany.master.ledger import SYSTEM_STATE, LedgerError

log = logging.getLogger(__name__)

COURT = "gericht"                 # Absender im Log
MIN_CAPITAL = 100_000             # Startkapital mit Bank (Ersparnisse + Kredit): 1.000 €
MIN_CAPITAL_NO_BANK = 25_000      # Rückfall ohne Bank: Gründung nur aus Ersparnissen, daher kleiner (250 €)
DEFAULT_LABOR = 4


class InsolvencyError(Exception):
    """Gründung oder Verfahren nicht möglich (Begründung im Text)."""


class Insolvency:
    def __init__(self, world, check_every: int = 24, grace_checks: int = 3, liquidation_rate: float = 0.5,
                 court_fee_rate: float = 0.05, min_capital: int | None = None, enabled: bool = True):
        self.world = world
        self.check_every = check_every
        self.grace_checks = grace_checks
        self.liquidation_rate = liquidation_rate
        self.court_fee_rate = court_fee_rate
        self._min_capital = min_capital
        self.enabled = enabled
        self.distress: dict[str, int] = {}              # Firma -> aufeinanderfolgende Prüfungen in Not
        self.vacant: dict[str, dict[str, Any]] = {}     # Firma -> {since, former, case}
        self.names: dict[str, str] = {}                 # Firma -> Name nach Neugründung
        self.founders: dict[str, str] = {}              # Firma -> "stadt/bürger"
        self.cases: list[dict[str, Any]] = []
        self.outbox: list[tuple[str, dict[str, Any]]] = []
        self._lock = threading.RLock()
        self._load()

    @property
    def min_capital(self) -> int:
        """Mindest-Startkapital einer Neugründung; ohne Bank (Rückfall) gilt ein kleinerer Wert."""
        if self._min_capital is not None:
            return self._min_capital
        return MIN_CAPITAL if getattr(self.world, "bank", None) is not None else MIN_CAPITAL_NO_BANK

    # --- Speichern -------------------------------------------------------------
    def _load(self) -> None:
        raw = self.world.ledger.get_meta("insolvency")
        if not raw:
            return
        try:
            d = json.loads(raw)
            self.distress = {k: int(v) for k, v in d.get("distress", {}).items()}
            self.vacant = dict(d.get("vacant", {}))
            self.names = dict(d.get("names", {}))
            self.founders = dict(d.get("founders", {}))
            self.cases = list(d.get("cases", []))
        except (ValueError, TypeError):
            pass

    def _save(self) -> None:
        self.world.ledger.set_meta("insolvency", json.dumps({
            "distress": self.distress, "vacant": self.vacant, "names": self.names,
            "founders": self.founders, "cases": self.cases[-50:]}))

    def restore(self) -> None:
        """Nach einem Neustart: freie Plätze pausieren wieder (nach ``world.setup``)."""
        w = self.world
        for firm in self.vacant:
            node = w.owners.get(firm)
            if node and node in w.nodes:
                w.nodes[node].paused = True

    # --- Hilfen ----------------------------------------------------------------
    def _log(self, text: str, level: str = "info") -> None:
        self.world.logs.add(COURT, text, level=level, tick=self.world.tick)

    def _out(self, channel: str, typ: str, data: dict[str, Any]) -> None:
        self.outbox.append((channel, m.make_message(typ, "master", data, self.world.tick)))

    def flush(self) -> None:
        """Gesammelte Nachrichten senden (nie unter der Welt-Sperre)."""
        with self._lock:
            out, self.outbox = self.outbox, []
        for channel, msg in out:
            self.world.broker.publish(channel, msg)

    def firm_name(self, firm_id: str, default: str) -> str:
        return self.names.get(firm_id, default)

    def view(self, firm_id: str) -> dict[str, Any]:
        v = self.vacant.get(firm_id)
        return {"vacant": v is not None, "vacant_since": v["since"] if v else None,
                "founder": self.founders.get(firm_id, ""), "legal_name": self.names.get(firm_id, "")}

    def _stock_value(self, account: str, prices: dict[str, int]) -> int:
        w = self.world
        return sum(q * prices.get(g, w.config.goods[g].base_price if g in w.config.goods else 0)
                   for g, q in w.ledger.holdings(account).items() if q > 0)

    def _debt(self, account: str) -> int:
        bank = getattr(self.world, "bank", None)
        fn = getattr(bank, "debt", None)
        try:
            return max(0, int(fn(account))) if callable(fn) else 0
        except Exception:
            log.exception("Bank.debt fehlgeschlagen")
            return 0

    def _wage_claims(self, firm: str) -> list:
        return [c for c in self.world.labor.contracts.values() if c.firm == firm and c.arrears > 0]

    def assess(self, firm: str, prices: dict[str, int]) -> str | None:
        """Begründung, wenn die Firma in Not ist (überschuldet oder zahlungsunfähig), sonst None."""
        w = self.world
        balance = w.ledger.balance(firm)
        claims = self._wage_claims(firm)
        owed = sum(c.wage * c.arrears for c in claims)
        debt = self._debt(firm)
        assets = balance + self._stock_value(firm, prices)
        if assets < owed + debt:
            return f"überschuldet: Vermögen {assets} < Verbindlichkeiten {owed + debt}"
        if claims:
            payroll = sum(c.wage for c in w.labor.contracts.values() if c.firm == firm)
            if balance < payroll:
                return f"zahlungsunfähig: Lohnrückstand bei {len(claims)} Beschäftigten, Konto {balance}"
        return None

    # --- Prüfung (aus World.step, unter der Welt-Sperre) -----------------------
    def check(self, tick: int) -> list[str]:
        """Alle Firmen prüfen; gibt die Firmen zurück, über die das Verfahren eröffnet wurde."""
        if not self.enabled or tick % self.check_every:
            return []
        w = self.world
        prices = w.market.prices()
        opened = []
        with self._lock:
            for f in w.config.firms:
                if f.id in self.vacant or not w.production.is_registered(f.id):
                    self.distress.pop(f.id, None)
                    continue
                reason = self.assess(f.id, prices)
                if reason is None:
                    self.distress.pop(f.id, None)
                    continue
                self.distress[f.id] = self.distress.get(f.id, 0) + 1
                self._log(f"{f.name}: {reason} (Prüfung {self.distress[f.id]}/{self.grace_checks})", "warn")
                if self.distress[f.id] >= self.grace_checks:
                    self.open_case(f.id, reason, tick)
                    opened.append(f.id)
            self._save()
            if self.vacant:
                self._announce_vacancies()
        return opened

    # --- Verfahren -------------------------------------------------------------
    def open_case(self, firm: str, reason: str, tick: int) -> dict[str, Any]:
        w = self.world
        led = w.ledger
        name = self.names.get(firm) or next((f.name for f in w.config.firms if f.id == firm), firm)
        case: dict[str, Any] = {"firm": firm, "name": name, "tick": tick, "reason": reason, "steps": []}

        def step(text: str) -> None:
            case["steps"].append(text)
            self._log(f"Verfahren {name}: {text}", "warn")

        with self._lock:
            step(f"Insolvenzverfahren eröffnet ({reason})")
            # 1. Markt und Stellen
            for o in w.market.open_orders(firm):
                w.market.cancel(o.id, firm)
            # 2. Lager zum Zwangsverkaufspreis an den Staat
            prices = w.market.prices()
            proceeds = 0
            for good, qty in led.holdings(firm).items():
                if qty <= 0:
                    continue
                value = int(qty * prices.get(good, w.config.goods[good].base_price
                                             if good in w.config.goods else 1) * self.liquidation_rate)
                led.move_goods(firm, SYSTEM_STATE, good, qty, kind="liquidation", memo=f"Insolvenz {name}", tick=tick)
                if value > 0:
                    led.transfer(SYSTEM_STATE, firm, value, kind="liquidation", memo=f"Zwangsverkauf {good}", tick=tick)
                    proceeds += value
            if proceeds:
                step(f"Lager zwangsverkauft: {proceeds} Cent")
            estate = led.balance(firm)
            case["estate"] = estate
            # 3. Rangfolge: Gerichtskosten, Löhne, Bank, Rest
            fee = min(estate, int(estate * self.court_fee_rate))
            if fee > 0:
                led.transfer(firm, SYSTEM_STATE, fee, kind="court_fee", memo=f"Gerichtskosten {name}", tick=tick)
                estate -= fee
            wages_paid = wages_owed = 0
            for c in sorted(self._wage_claims(firm), key=lambda c: c.since):
                claim = c.wage * c.arrears
                wages_owed += claim
                pay = min(claim, estate)
                if pay > 0:
                    hh = next((x.households_account for x in w.config.cities if x.id == c.city), None)
                    if hh:
                        led.transfer(firm, hh, pay, kind="wages", memo="Insolvenz: Lohnrückstand", tick=tick)
                        estate -= pay
                        wages_paid += pay
            if wages_owed:
                step(f"Lohnrückstände: {wages_paid} von {wages_owed} bezahlt")
            debt = self._debt(firm)
            bank_paid = 0
            if debt > 0:
                bank = getattr(w, "bank", None)
                fn = getattr(bank, "settle_on_insolvency", None)
                if callable(fn) and estate > 0:
                    try:
                        bank_paid = int(fn(firm, estate, tick) or 0)
                    except Exception:
                        log.exception("Bank.settle_on_insolvency fehlgeschlagen")
                    estate = led.balance(firm)
                step(f"Bank: {bank_paid} von {debt} bedient, Ausfall {max(0, debt - bank_paid)}")
            if estate > 0:
                led.transfer(firm, SYSTEM_STATE, estate, kind="insolvency", memo=f"Restmasse {name}", tick=tick)
                step(f"Restmasse {estate} an den Staat")
            # 4. Entlassung über den Arbeitsmarkt
            ended = w.labor.release_firm(firm)
            step(f"{len(ended)} Beschäftigte entlassen")
            case["dismissed"] = len(ended)
            # 5. Patente, Anmeldung, freier Platz
            patents = w.patents.release_account(firm) if getattr(w, "patents", None) else []
            if patents:
                step(f"Patente freigegeben: {', '.join(patents)}")
            w.production.release(firm)
            self.distress.pop(firm, None)
            self.names.pop(firm, None)
            self.founders.pop(firm, None)
            self.vacant[firm] = {"since": tick, "former": name, "case": len(self.cases)}
            node = w.owners.get(firm)
            if node and node in w.nodes:
                w.nodes[node].paused = True
            if node:
                self._out(m.ch_reply(node), m.T_INSOLVENT, {"firm": firm, "reason": reason})
                self._out(m.ch_control(node), m.T_CONTROL, {"command": "pause", "agent": None})
            step("Platz ist frei: der Rechner pausiert, bis ein Bürger hier gründet")
            self.cases.append(case)
            self._save()
            self._announce_vacancies()
        return case

    # --- Freie Plätze und Neugründung ------------------------------------------
    def vacancies(self) -> list[dict[str, Any]]:
        return [{"firm": f, "node": self.world.owners.get(f), "since": v["since"], "former": v["former"]}
                for f, v in sorted(self.vacant.items())]

    def _announce_vacancies(self) -> None:
        for node in sorted({c.node for c in self.world.config.cities}):
            self._out(m.ch_reply(node), m.T_VACANCY, {"slots": self.vacancies(), "min_capital": self.min_capital})

    def found_firm(self, city_id: str, data: dict[str, Any], tick: int) -> dict[str, Any]:
        """Ein Bürger gründet in einem freien Platz. Gibt das Ergebnis für den Stadt-Knoten zurück."""
        w = self.world
        led = w.ledger
        with self._lock:
            city = next((c for c in w.config.cities if c.id == city_id), None)
            if city is None:
                raise InsolvencyError(f"unbekannte Stadt {city_id}")
            if not self.vacant:
                raise InsolvencyError("kein freier Firmenplatz")
            slot = str(data.get("slot") or "")
            if slot and slot not in self.vacant:
                raise InsolvencyError(f"Platz {slot} ist nicht frei")
            slot = slot or min(self.vacant, key=lambda f: self.vacant[f]["since"])
            name = str(data.get("name", "")).strip()[:60]
            if not name:
                raise InsolvencyError("Firmenname fehlt")
            product = str(data.get("product", ""))
            catalog = getattr(w, "catalog", None)
            if catalog is not None and catalog.get(product) is None and product not in w.config.goods:
                raise InsolvencyError(f"Produkt '{product}' steht nicht im Katalog")
            if catalog is None and product not in w.config.goods:
                raise InsolvencyError(f"Produkt '{product}' unbekannt")
            try:
                savings, loan = int(data.get("savings", 0)), int(data.get("loan", 0))
            except (TypeError, ValueError) as e:
                raise InsolvencyError("savings und loan müssen Zahlen sein") from e
            if savings < 0 or loan < 0 or savings + loan < self.min_capital:
                raise InsolvencyError(f"Startkapital (Ersparnisse + Kredit) muss mindestens {self.min_capital} sein")
            citizen = f"{city_id}/{int(data.get('citizen', 0))}"
            rid = catalog.recipe_id(product) if catalog is not None else next(
                (r.id for r in w.config.recipes.values() if r.product == product), "")
            recipe = w.config.recipes.get(rid)
            if recipe is None and catalog is not None:
                rid = catalog.activate(product)
                recipe = w.config.recipes[rid]
            if recipe is None:
                raise InsolvencyError(f"Für '{product}' gibt es kein Rezept")
            if getattr(w, "patents", None) and (why := w.patents.blocked(slot, recipe.product, tick)):
                raise InsolvencyError(why)
            # Geld: erst Ersparnisse, dann Kredit (die Bank ist optional)
            if savings > 0:
                led.transfer(city.households_account, slot, savings, kind="founding",
                             memo=f"Gründung {name}", tick=tick)
            granted = 0
            bank = getattr(w, "bank", None)
            fn = getattr(bank, "grant_loan", None)
            if loan > 0 and callable(fn):
                try:
                    granted = max(0, int(fn(slot, loan, tick=tick, purpose="Firmengründung", borrower=citizen) or 0))
                except Exception:
                    log.exception("Bank.grant_loan fehlgeschlagen")
            if savings + granted < self.min_capital:
                if savings > 0:
                    try:
                        led.transfer(slot, city.households_account, savings, kind="founding",
                                     memo="Gründung abgebrochen", tick=tick)
                    except LedgerError:
                        log.exception("Rückbuchung der Ersparnisse fehlgeschlagen")
                raise InsolvencyError(f"Startkapital zu gering: Ersparnisse {savings} + Kredit {granted} "
                                      f"< {self.min_capital}" + (" (kein Kredit bewilligt)" if loan and not granted else ""))
            labor = max(DEFAULT_LABOR, recipe.labor)
            w.production.register(slot, labor, [recipe.id], force=True)
            self.vacant.pop(slot)
            self.names[slot] = name
            self.founders[slot] = citizen
            self.distress.pop(slot, None)
            node = w.owners.get(slot)
            capital = led.balance(slot)
            if node:
                if node in w.nodes:
                    w.nodes[node].paused = False
                self._out(m.ch_control(node), m.T_CONTROL, {"command": "resume", "agent": None})
                self._out(m.ch_control(node), m.T_CONTROL, {"command": "reset", "agent": None})
                self._out(m.ch_reply(node), m.T_FOUNDED, {
                    "firm": slot, "name": name, "founder": citizen, "recipes": [recipe.id],
                    "capital": capital, "loan": granted})
            self._log(f"Neugründung: {citizen} gründet „{name}“ im Platz {slot} ({recipe.name}, "
                      f"Kapital {capital}, davon Kredit {granted})")
            self._save()
            return {"ok": True, "firm": slot, "node": node, "name": name, "capital": capital,
                    "loan": granted, "recipe": recipe.id}

    def summary(self) -> dict[str, Any]:
        return {"vacant": self.vacancies(), "distress": dict(self.distress), "cases": self.cases[-10:][::-1],
                "min_capital": self.min_capital}
