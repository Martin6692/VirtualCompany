"""Master-Materialkatalog: die große Liste aller Materialien und Waren der Welt.

Jeder Eintrag hat einen **vom Master festgelegten Referenzpreis** (Richtwert), eine Einheit,
eine Kategorie und einen **Rezept-Vorschlag** (Vorprodukte, Ausstoß, Arbeit). Der Marktpreis
darf um den Referenzpreis schwanken, das Preisband sagt, wie weit.

Der Katalog ist größer als die Welt: Aktiv (handelbar am Markt, mit Rezept) wird ein Eintrag
erst, wenn eine Firma ihn per Idee freischaltet. Dann trägt der Master ihn als Gut und Rezept
in die Weltkonfiguration ein und meldet das den Knoten (T_CATALOG).

Neue Materialien erfinden die Chefs (Idee ``new_material``): Der Master prüft, legt den
Preis fest und trägt sie ein. Eigene Einträge und die Aktivierungen bleiben im Ledger (meta)
und überstehen Neustarts.
"""

from __future__ import annotations

import json
import os
import re
import threading
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from virtualcompany.common.config import Config, Good, Recipe

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "materialien.toml"
DEFAULT_BAND = (0.5, 2.0)
# Preisband je Kategorie (Faktor auf den Referenzpreis): Rohwaren schwanken stärker als Dienstleistungen
CATEGORY_BANDS: dict[str, tuple[float, float]] = {
    "Landwirtschaft": (0.4, 2.5), "Energie": (0.4, 2.5), "Rohstoffe": (0.4, 2.5),
    "Dienstleistung": (0.6, 1.8),
}
PRICE_MARGIN = 1.25            # der Master legt den Preis auf Selbstkosten * Marge fest
MAX_NAME = 60
MAX_INPUTS = 8
UNLOCK_FACTOR = 5              # Freischaltkosten = Wert eines Durchlaufs * Faktor, begrenzt:
UNLOCK_MIN, UNLOCK_MAX = 50_000, 3_000_000
DEFAULT_CATEGORY = "Sonstiges"


class CatalogError(Exception):
    """Katalogeintrag ungültig oder nicht möglich (Begründung im Text)."""


@dataclass(frozen=True)
class Material:
    id: str
    name: str
    category: str
    unit: str
    price: int                       # Referenzpreis in Cent je Einheit
    output: int = 1                  # Rezept-Vorschlag: Einheiten je Durchlauf
    labor: int = 1                   # Arbeitseinheiten je Durchlauf
    inputs: dict[str, int] = field(default_factory=dict)
    need: str | None = None
    origin: str = "basis"            # "basis" (Liste) oder "firma" (per Idee erfunden)
    proposer: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def slugify(name: str) -> str:
    s = name.lower().strip()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:40]


def _parse(raw: dict[str, Any], where: str) -> Material:
    try:
        mid = str(raw["id"])
        price = int(raw["price"])
    except (KeyError, TypeError, ValueError) as e:
        raise CatalogError(f"{where}: id oder price fehlt/ungültig") from e
    if not mid or ":" in mid or mid.startswith("system") or price <= 0:
        raise CatalogError(f"{where}: ungültige id '{mid}' oder price <= 0")
    inputs = {str(k): int(v) for k, v in dict(raw.get("inputs", {})).items()}
    output, labor = int(raw.get("output", 1)), int(raw.get("labor", 1))
    if output <= 0 or labor < 0 or any(v <= 0 for v in inputs.values()):
        raise CatalogError(f"{where}: output > 0, labor >= 0 und Zutatenmengen > 0 nötig")
    return Material(mid, str(raw.get("name", mid)), str(raw.get("category", DEFAULT_CATEGORY)),
                    str(raw.get("unit", "Stück")), price, output, labor, inputs,
                    raw.get("need"), str(raw.get("origin", "basis")), str(raw.get("proposer", "")))


def load_materials(path: str | os.PathLike | None = None) -> dict[str, Material]:
    p = Path(path or os.environ.get("VC_CATALOG") or DEFAULT_PATH)
    if not p.exists():
        return {}
    raw = tomllib.loads(p.read_text(encoding="utf-8"))
    out: dict[str, Material] = {}
    for r in raw.get("material", []):
        m = _parse(r, f"material {r.get('id', '?')}")
        if m.id in out:
            raise CatalogError(f"material '{m.id}' doppelt")
        out[m.id] = m
    return out


class Catalog:
    def __init__(self, config: Config, materials: dict[str, Material] | None = None):
        self.config = config
        self.materials: dict[str, Material] = dict(materials if materials is not None else load_materials())
        # Güter der Weltkonfiguration stehen immer im Katalog (die Konfiguration hat Vorrang)
        for g in config.goods.values():
            r = next((r for r in config.recipes.values() if r.product == g.id), None)
            old = self.materials.get(g.id)
            self.materials[g.id] = Material(
                g.id, g.name, old.category if old else DEFAULT_CATEGORY, g.unit, g.base_price,
                r.output if r else (old.output if old else 1), r.labor if r else (old.labor if old else 1),
                dict(r.inputs) if r else (dict(old.inputs) if old else {}), g.need,
                old.origin if old else "basis", old.proposer if old else "")
        self.custom: dict[str, Material] = {}
        self._initial_goods = set(config.goods)     # stehen schon in der Konfiguration, werden nicht gespeichert
        self._ledger = None
        self._market = None
        self._on_activated = None        # Rückruf(list[Good], list[Recipe]) für Meldungen an die Knoten
        self._lock = threading.RLock()

    # --- Einbindung in die Welt ------------------------------------------------
    def bind(self, ledger, market, on_activated=None) -> None:
        self._ledger, self._market, self._on_activated = ledger, market, on_activated

    def restore(self) -> None:
        """Eigene Einträge und aktivierte Materialien aus dem Ledger wiederherstellen."""
        if self._ledger is None:
            return
        raw = self._ledger.get_meta("catalog")
        if not raw:
            return
        try:
            data = json.loads(raw)
            for d in data.get("custom", []):
                m = _parse(d, "catalog")
                self.materials[m.id] = m
                self.custom[m.id] = m
            for mid in data.get("active", []):
                if mid in self.materials:
                    self._register(mid, notify=False)
        except (ValueError, CatalogError):
            pass

    def _save(self) -> None:
        if self._ledger is None:
            return
        active = [m for m in self.materials if m in self.config.goods and m not in self._initial_goods]
        self._ledger.set_meta("catalog", json.dumps({
            "custom": [m.to_dict() for m in self.custom.values()], "active": sorted(active)}))

    # --- Abfragen --------------------------------------------------------------
    def get(self, mid: str) -> Material | None:
        return self.materials.get(mid)

    def categories(self) -> list[str]:
        return sorted({m.category for m in self.materials.values()})

    def search(self, query: str = "", category: str | None = None) -> list[Material]:
        q = query.lower().strip()
        return [m for m in sorted(self.materials.values(), key=lambda m: (m.category, m.name))
                if (category is None or m.category == category) and (not q or q in m.name.lower() or q in m.id)]

    def is_active(self, mid: str) -> bool:
        return mid in self.config.goods

    def recipe_id(self, mid: str) -> str:
        """Rezept, das dieses Material herstellt (aus der Konfiguration, sonst das des Katalogs)."""
        for r in self.config.recipes.values():
            if r.product == mid:
                return r.id
        return f"{mid}_herstellen"

    @staticmethod
    def fee_for(m: Material) -> int:
        """Gebühr für das Aufnehmen/Freischalten: Wert eines Durchlaufs mal Faktor, begrenzt."""
        return max(UNLOCK_MIN, min(UNLOCK_MAX, m.price * m.output * UNLOCK_FACTOR))

    def unlock_cost(self, mid: str) -> int:
        return self.fee_for(self.materials[mid])

    # --- Preisband -------------------------------------------------------------
    def price_band(self, mid: str) -> tuple[int, int]:
        """Erlaubter Bereich des Marktpreises (Cent): Referenzpreis mal Band der Kategorie."""
        m = self.materials[mid]
        lo, hi = CATEGORY_BANDS.get(m.category, DEFAULT_BAND)
        return max(1, int(m.price * lo)), max(1, int(m.price * hi + 0.999))

    def in_band(self, mid: str, price: int) -> bool:
        lo, hi = self.price_band(mid)
        return lo <= price <= hi

    def deviation(self, mid: str, price: int) -> float:
        """Abweichung des Marktpreises vom Referenzpreis (0,1 = 10 % darüber)."""
        return price / self.materials[mid].price - 1

    def suggest_price(self, inputs: dict[str, int], output: int, labor: int) -> int:
        cost = sum(self._price_of(k) * q for k, q in inputs.items()) + labor * self.config.reference_wage
        return max(1, int(cost / max(1, output) * PRICE_MARGIN + 0.999))

    def _price_of(self, mid: str) -> int:
        m = self.materials.get(mid)
        return m.price if m else self.config.goods[mid].base_price

    # --- Aktivierung -----------------------------------------------------------
    def _register(self, mid: str, notify: bool = True) -> tuple[list[Good], list[Recipe]]:
        """Material (und seine Vorprodukte als Güter) in die Welt eintragen."""
        goods: list[Good] = []
        recipes: list[Recipe] = []

        def add_good(x: str) -> None:
            m = self.materials[x]
            if x not in self.config.goods:
                need = m.need if m.need in self.config.needs else None
                g = Good(m.id, m.name, m.unit, m.price, need)
                self.config.goods[x] = g
                if self._market is not None:
                    self._market.add_good(g)
                goods.append(g)
            for k in m.inputs:
                if k in self.materials:
                    add_good(k)

        add_good(mid)
        m = self.materials[mid]
        rid = self.recipe_id(mid)
        if rid not in self.config.recipes:
            r = Recipe(rid, f"{m.name} herstellen", m.id, m.output, m.labor,
                       {k: q for k, q in m.inputs.items() if k in self.config.goods}, self.unlock_cost(mid))
            self.config.recipes[rid] = r
            recipes.append(r)
        if notify and self._on_activated and (goods or recipes):
            self._on_activated(goods, recipes)
        return goods, recipes

    def activate(self, mid: str) -> str:
        """Material für den Markt aktivieren; gibt die Rezept-ID zurück."""
        with self._lock:
            if mid not in self.materials:
                raise CatalogError(f"'{mid}' steht nicht im Katalog")
            self._register(mid)
            self._save()
            return self.recipe_id(mid)

    # --- Neue Materialien ------------------------------------------------------
    def review_proposal(self, spec: dict[str, Any], proposer: str) -> Material:
        """Vorschlag eines Chefs prüfen und als Eintrag aufbereiten (noch nicht eingetragen).
        Der Master legt den Preis fest: Der Wunschpreis des Chefs zählt nur innerhalb von
        +-30 % um den vom Master berechneten Preis."""
        name = str(spec.get("name") or "").strip()
        if not name or len(name) > MAX_NAME:
            raise CatalogError(f"name fehlt oder ist länger als {MAX_NAME} Zeichen")
        mid = slugify(str(spec.get("id") or name))
        if not mid:
            raise CatalogError("aus dem Namen lässt sich keine Kennung bilden")
        if mid in self.materials:
            raise CatalogError(f"'{mid}' gibt es schon im Katalog ({self.materials[mid].name}). "
                               f"Bitte als new_product mit material='{mid}' beantragen.")
        existing = next((m for m in self.materials.values() if m.name.lower() == name.lower()), None)
        if existing:
            raise CatalogError(f"'{name}' gibt es schon im Katalog (id {existing.id})")
        try:
            inputs = {str(k): int(v) for k, v in dict(spec.get("inputs") or {}).items()}
            output, labor = int(spec.get("output", 1)), int(spec.get("labor", 1))
            wish = int(spec.get("price", 0) or 0)
        except (TypeError, ValueError) as e:
            raise CatalogError("inputs, output, labor und price müssen Zahlen sein") from e
        if len(inputs) > MAX_INPUTS:
            raise CatalogError(f"höchstens {MAX_INPUTS} Vorprodukte")
        for k, q in inputs.items():
            if k not in self.materials:
                raise CatalogError(f"Vorprodukt '{k}' steht nicht im Katalog")
            if q <= 0:
                raise CatalogError(f"Menge von '{k}' muss > 0 sein")
        if not 1 <= output <= 1000 or not 0 <= labor <= 20:
            raise CatalogError("output 1..1000 und labor 0..20 nötig")
        category = str(spec.get("category") or DEFAULT_CATEGORY).strip()
        if category not in self.categories():
            category = DEFAULT_CATEGORY
        price = self.suggest_price(inputs, output, labor)
        if wish > 0:
            price = max(int(price * 0.7), min(int(price * 1.3) + 1, wish))
        need = spec.get("need")
        need = need if need in self.config.needs else None
        return Material(mid, name, category, str(spec.get("unit") or "Stück")[:20], price, output, labor,
                        inputs, need, "firma", proposer)

    def add(self, material: Material) -> None:
        with self._lock:
            if material.id in self.materials:
                raise CatalogError(f"'{material.id}' gibt es schon")
            self.materials[material.id] = material
            self.custom[material.id] = material
            self._save()

    # --- Übersicht -------------------------------------------------------------
    def summary(self) -> dict[str, Any]:
        cats: dict[str, int] = {}
        for m in self.materials.values():
            cats[m.category] = cats.get(m.category, 0) + 1
        return {"materials": len(self.materials), "active": sum(1 for m in self.materials if m in self.config.goods),
                "custom": len(self.custom), "categories": cats}

    def producers(self, production, product: str) -> list[str]:
        """Alle Firmen, die ein Produkt herstellen dürfen (Wettbewerb)."""
        return production.producers(product)

    def competition(self, production, market_prices: dict[str, int]) -> list[dict[str, Any]]:
        """Produkte mit mehr als einem Hersteller samt Marktpreis und Abweichung vom Referenzpreis."""
        out = []
        for gid in self.config.goods:
            prod = production.producers(gid)
            if len(prod) > 1:
                price = market_prices.get(gid)
                out.append({"product": gid, "producers": prod, "price": price,
                            "reference": self.materials[gid].price if gid in self.materials else None,
                            "deviation": round(self.deviation(gid, price), 3)
                            if price and gid in self.materials else None})
        return out

