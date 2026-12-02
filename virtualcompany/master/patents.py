"""Patentregister: Wer ein Produkt patentiert, darf es allein herstellen.

Regeln
- Ein Erfinder (oder jede Firma, die ein Produkt als Einzige herstellt) kann es patentieren.
  Dafür fällt eine Patentgebühr an (an den Staat), das Patent gilt eine feste Laufzeit.
- Solange das Patent läuft, darf nur der Inhaber das Produkt herstellen. Die Prüfung steht in
  ``Production.produce`` (Hook ``patent_guard``) und beim Freischalten des Rezepts.
- Ohne Patent darf jede Firma jedes Produkt herstellen (Wettbewerb).
- Optional: Der Inhaber bietet eine **Lizenz** an (Gebühr je Lizenz). Wer sie bezahlt, darf bis
  zum Ablauf des Patents ebenfalls herstellen. Die Gebühr geht an den Inhaber.
- Nach Ablauf (oder wenn der Inhaber insolvent wird) ist das Produkt frei.
- Existiert das Produkt schon und stellen andere Firmen es her, kann es niemand mehr sperren.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from typing import Any

from virtualcompany.master.ledger import Ledger

PATENT_FEE = 150_000            # Cent (1.500 €)
PATENT_TERM = 24 * 90           # Ticks (90 Weltage bei 1 Tick = 1 Stunde)


class PatentError(Exception):
    """Patent abgelehnt (Begründung im Text)."""


@dataclass
class Patent:
    product: str
    owner: str
    filed: int
    expires: int
    license_fee: int = 0                       # 0 = keine Lizenzen
    licensees: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {"product": self.product, "owner": self.owner, "filed": self.filed, "expires": self.expires,
                "license_fee": self.license_fee, "licensees": sorted(self.licensees)}


class PatentRegister:
    def __init__(self, ledger: Ledger, production, sink_account: str, fee: int = PATENT_FEE,
                 term: int = PATENT_TERM, known_products=None):
        self.ledger = ledger
        self.production = production
        self.sink_account = sink_account
        self.fee = fee
        self.term = term
        self.known_products = known_products or (lambda p: True)   # Prüfung, ob es das Produkt gibt
        self.patents: dict[str, Patent] = {}
        self._lock = threading.RLock()
        self._load()

    # --- Speichern -------------------------------------------------------------
    def _load(self) -> None:
        raw = self.ledger.get_meta("patents")
        if not raw:
            return
        try:
            for d in json.loads(raw):
                p = Patent(**{**d, "licensees": set(d.get("licensees", []))})
                self.patents[p.product] = p
        except (ValueError, TypeError):
            pass

    def _save(self) -> None:
        self.ledger.set_meta("patents", json.dumps([p.to_dict() for p in self.patents.values()]))

    # --- Prüfung ---------------------------------------------------------------
    def get(self, product: str) -> Patent | None:
        return self.patents.get(product)

    def blocked(self, account: str, product: str, tick: int) -> str | None:
        """Begründung, wenn ``account`` das Produkt wegen eines Patents nicht herstellen darf, sonst None."""
        p = self.patents.get(product)
        if p is None or p.expires <= tick or p.owner == account or account in p.licensees:
            return None
        hint = f" (Lizenz {p.license_fee / 100:.2f} möglich)" if p.license_fee else ""
        return f"Produkt {product} ist durch ein Patent von {p.owner} geschützt, bis Tick {p.expires}{hint}"

    # --- Anmelden --------------------------------------------------------------
    def check_filing(self, account: str, product: str, tick: int) -> None:
        if not self.production.is_registered(account):
            raise PatentError(f"{account} ist keine Firma")
        if not self.known_products(product):
            raise PatentError(f"Produkt '{product}' gibt es nicht")
        cur = self.patents.get(product)
        if cur and cur.expires > tick:
            raise PatentError(f"Produkt {product} ist schon patentiert (Inhaber {cur.owner})")
        others = [a for a in self.production.producers(product) if a != account]
        if others:
            raise PatentError(f"Produkt {product} stellen schon andere Firmen her ({', '.join(others)}): "
                              "kein Patent mehr möglich")

    def file(self, account: str, product: str, tick: int, license_fee: int = 0) -> Patent:
        with self._lock:
            self.check_filing(account, product, tick)
            if license_fee < 0:
                raise PatentError("Lizenzgebühr darf nicht negativ sein")
            balance = self.ledger.balance(account)
            if balance < self.fee:
                raise PatentError(f"Patentgebühr {self.fee} übersteigt den Kontostand {balance}")
            self.ledger.transfer(account, self.sink_account, self.fee, kind="patent",
                                 memo=f"Patent {product}", tick=tick)
            p = Patent(product, account, tick, tick + self.term, int(license_fee))
            self.patents[product] = p
            self._save()
            return p

    # --- Lizenzen --------------------------------------------------------------
    def offer_license(self, owner: str, product: str, fee: int, tick: int) -> Patent:
        with self._lock:
            p = self.patents.get(product)
            if p is None or p.owner != owner or p.expires <= tick:
                raise PatentError(f"{owner} hält kein gültiges Patent auf {product}")
            if fee < 0:
                raise PatentError("Lizenzgebühr darf nicht negativ sein")
            p.license_fee = int(fee)
            self._save()
            return p

    def take_license(self, account: str, product: str, tick: int) -> Patent:
        with self._lock:
            p = self.patents.get(product)
            if p is None or p.expires <= tick:
                raise PatentError(f"Auf {product} liegt kein Patent")
            if p.owner == account or account in p.licensees:
                raise PatentError("Lizenz oder Patent schon vorhanden")
            if p.license_fee <= 0:
                raise PatentError(f"{p.owner} vergibt keine Lizenzen auf {product}")
            if not self.production.is_registered(account):
                raise PatentError(f"{account} ist keine Firma")
            if p.license_fee > 0:
                self.ledger.transfer(account, p.owner, p.license_fee, kind="license",
                                     memo=f"Lizenz {product}", tick=tick)
            p.licensees.add(account)
            self._save()
            return p

    # --- Pflege ----------------------------------------------------------------
    def expire(self, tick: int) -> list[Patent]:
        with self._lock:
            gone = [p for p in self.patents.values() if p.expires <= tick]
            for p in gone:
                del self.patents[p.product]
            if gone:
                self._save()
            return gone

    def release_account(self, account: str) -> list[str]:
        """Alle Patente einer Firma freigeben (Insolvenz) und ihre Lizenznehmer-Rechte entfernen."""
        with self._lock:
            freed = [p.product for p in self.patents.values() if p.owner == account]
            for product in freed:
                del self.patents[product]
            for p in self.patents.values():
                p.licensees.discard(account)
            self._save()
            return freed

    def summary(self) -> list[dict[str, Any]]:
        return [p.to_dict() for p in sorted(self.patents.values(), key=lambda p: p.product)]
