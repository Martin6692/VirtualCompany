"""Laden und Prüfen der Weltkonfiguration (config/welt.toml)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any


class ConfigError(Exception):
    """Die Konfiguration ist unvollständig oder widersprüchlich."""


@dataclass(frozen=True)
class Good:
    id: str
    name: str
    unit: str
    base_price: int
    need: str | None = None


@dataclass(frozen=True)
class NeedSpec:
    """Ein Bürger-Bedürfnis. Pegel 0 (satt) bis 100 (dringend)."""
    id: str
    rise_per_hour: float      # Anstieg pro simulierter Stunde
    relief_per_unit: float    # so viel senkt eine Einheit des Guts den Pegel
    trigger: float = 30.0     # ab diesem Pegel wird eingekauft und verbraucht
    weight: float = 1.0       # Gewicht für die Zufriedenheit


# Vorgaben, falls die Konfiguration nichts anderes sagt ([[need]] in welt.toml)
NEED_DEFAULTS: dict[str, NeedSpec] = {
    "hunger":   NeedSpec("hunger", 4.2, 33.0, 30.0, 2.0),    # ~3 Mahlzeiten pro Tag
    "energie":  NeedSpec("energie", 4.2, 10.0, 35.0, 1.0),   # Strom für den Haushalt
    "freizeit": NeedSpec("freizeit", 1.0, 50.0, 45.0, 0.6),  # ~1 Kinobesuch alle 2 Tage
    "kleidung": NeedSpec("kleidung", 0.08, 50.0, 60.0, 0.5), # ein Stück alle paar Wochen
}


@dataclass(frozen=True)
class Recipe:
    id: str
    name: str
    product: str
    output: int
    labor: int
    inputs: dict[str, int]
    unlock_cost: int = 0


@dataclass(frozen=True)
class FirmConfig:
    id: str
    name: str
    node: str
    workers: int
    labor_per_tick: int
    start_capital: int
    recipes: tuple[str, ...]


@dataclass(frozen=True)
class CityConfig:
    id: str
    name: str
    node: str
    citizens: int
    treasury: int
    households_capital: int
    tags: tuple[str, ...] = ()      # Charakter der Stadt (z. B. "hafen", "berg", "land", "hauptstadt"): Namen, Ereignisse

    @property
    def households_account(self) -> str:
        return f"{self.id}:haushalte"


@dataclass(frozen=True)
class EventType:
    id: str
    title: str
    description: str
    duration: int
    params: dict[str, Any]


@dataclass(frozen=True)
class LifeConfig:
    """Lebenslauf und Haushalte ([life] in welt.toml). Alle Raten sind Wahrscheinlichkeiten pro Jahr."""
    enabled: bool = True
    start_age_min: int = 0             # Altersspanne der Bürger beim Start
    start_age_max: int = 85
    start_couple_share: float = 0.6    # Anteil der Erwachsenen, die beim Start in einer Partnerschaft leben
    school_age: int = 6                # ab hier Schule
    work_age: int = 18                 # ab hier Arbeitsalter
    retirement_age: int = 67           # ab hier Rente
    leave_home_age: int = 20           # ab hier ziehen Kinder zu Hause aus
    birth_chance_per_year: float = 0.14      # je Paar mit Frau im gebärfähigen Alter
    birth_age_min: int = 18
    birth_age_max: int = 42
    max_children: int = 4
    partner_chance_per_year: float = 0.18    # je Single im Partnersuche-Alter
    separation_chance_per_year: float = 0.02
    mortality_base: float = 0.0000855  # Sterblichkeit q(a) = base * exp(growth * a) pro Jahr (Alterssterblichkeit)
    mortality_growth: float = 0.082
    infant_mortality: float = 0.004    # im ersten Lebensjahr
    illness_per_year: float = 0.3      # Krankheitsfälle je Person und Jahr (mit dem Alter häufiger)
    illness_days: int = 12             # längste Krankheitsdauer in Tagen
    illness_death_chance: float = 0.002  # Sterberisiko je Krankheit mit 40 (wächst mit dem Alter)
    inheritance_tax: float = 0.0       # Anteil des Erbes, der an die Stadtkasse fällt
    move_chance_per_year: float = 0.03       # je Haushalt: Umzug in eine andere Stadt
    pool_share: float = 0.3            # Anteil des Taschengelds über der Reserve, den Erwachsene täglich ins Haushaltskonto legen
    pocket_reserve: int = 10000        # Cent, die Erwachsene für sich behalten
    topup_floor: int = 3000            # Cent: darunter füllt das Haushaltskonto das Taschengeld auf
    leave_home_gift: float = 0.1       # Anteil des Haushaltskontos als Starthilfe beim Auszug
    birth_unemployment_limit: float = 0.3  # Arbeitslosenquote, ab der es keine Geburten mehr gibt (Dämpfung ab der Hälfte); 0 = aus
    housing_capacity: float = 1.5      # Wohnraum in Vielfachen der Startbevölkerung der Stadt; ab 80 % sinken die Geburten, 0 = unbegrenzt
    child_benefit: float = 0.5         # Kindergeld aus der Stadtkasse: Anteil des Arbeitslosengelds je Kind/Schüler und Tick


def _parse_life(raw: dict) -> LifeConfig:
    base = LifeConfig()
    kw = {}
    for k, default in base.__dict__.items():
        if k in raw:
            kw[k] = type(default)(raw[k])
    unknown = set(raw) - set(base.__dict__)
    if unknown:
        raise ConfigError(f"life: unbekannte Schlüssel: {', '.join(sorted(unknown))}")
    lc = LifeConfig(**kw)
    if not (0 <= lc.start_age_min <= lc.start_age_max <= 120):
        raise ConfigError("life: start_age_min <= start_age_max (0..120) nötig")
    if not (0 < lc.school_age <= lc.work_age <= lc.retirement_age):
        raise ConfigError("life: school_age <= work_age <= retirement_age nötig")
    for k in ("start_couple_share", "birth_chance_per_year", "partner_chance_per_year",
              "separation_chance_per_year", "infant_mortality", "illness_per_year",
              "illness_death_chance", "inheritance_tax", "move_chance_per_year", "pool_share",
              "leave_home_gift", "child_benefit", "birth_unemployment_limit"):
        if not 0 <= getattr(lc, k) <= 1:
            raise ConfigError(f"life: {k} muss zwischen 0 und 1 liegen")
    if lc.housing_capacity < 0:
        raise ConfigError("life: housing_capacity darf nicht negativ sein")
    return lc


@dataclass(frozen=True)
class Config:
    name: str
    currency: str
    start_time: datetime
    minutes_per_tick: int
    ticks_per_second: float
    investment_cost_per_labor: int
    broker_type: str
    broker_url: str
    db_path: str
    web_host: str
    web_port: int
    goods: dict[str, Good]
    recipes: dict[str, Recipe]
    firms: tuple[FirmConfig, ...]
    cities: tuple[CityConfig, ...]
    event_types: dict[str, EventType]
    source: Path | None = None
    needs: dict[str, NeedSpec] = field(default_factory=dict)
    reference_wage: int = 250          # Cent pro Arbeitseinheit und Tick (Richtwert)
    income_tax: float = 0.10           # Anteil der Löhne, der an die Stadtkasse geht
    unemployment_benefit: float = 0.6  # Arbeitslosengeld als Anteil des Richtlohns
    workers_per_labor: int = 3         # Beschäftigte je Arbeitseinheit pro Tick (Schichtbetrieb: 8 von 24 Stunden)
    raw_text: str = ""                  # Originaltext der Konfiguration (der Master gibt ihn an Clients weiter)
    profit_tax: float = 0.3            # Anteil des Überschusses über dem Startkapital, der täglich an die Städte geht
    # Denk-Planer ([llm], [think]; siehe docs/07-denkplaner.md)
    model: str = "qwen2.5:3b"          # gemeinsames Sprachmodell (Ollama-Name)
    citizens_per_city: int = 0         # 0 = Wert aus [[city]] verwenden, sonst überall dieser Wert
    think_budget_per_hour: int = 0     # LLM-Entscheidungen pro Weltstunde und PC; 0 = aus Messung ableiten
    minutes_per_world_hour: float = 1.0  # Echtminuten je Weltstunde (Regler der Leitstelle)
    central_enabled: bool = True       # Zentralfirmen und Ereignis-Engine ([central] enabled)
    central_event_minutes: float = 40.0  # echte Minuten zwischen zwei Zufallsereignissen ([central] event_minutes)
    central_wage_share: float = 0.7    # Anteil der Tageseinnahmen, den Zentralfirmen als Löhne an die Städte zahlen
    central_reserve_days: float = 30.0   # Reserve in Tagesgebühren; was darüber liegt, wird ausgeschüttet
    central_dividend_share: float = 0.02 # Anteil des Überschusses über der Reserve, der täglich ausgeschüttet wird
    central_fee_source: str = "cities"   # "cities": Gebühr aus den Stadtkassen (Kreislauf); "state": Staat schöpft Geld
    central_fee_cap: float = 0.05        # höchstens dieser Anteil einer Stadtkasse pro Tag als Gebühr

    # Lebenszyklus: Stichtag, Savegames, Sicherung, Modelle (siehe docs/05-grundidee.md)
    checkpoint_minutes: float = 10.0   # Echt-Minuten zwischen zwei gemeinsamen Stichtagen
    checkpoint_timeout: float = 30.0   # Sekunden, die Knoten für ihren Stand brauchen dürfen
    end_timeout: float = 60.0          # Sekunden für den Endstand und das Löschen beim Beenden
    keep_auto_saves: int = 6           # so viele automatische Savegames bleiben erhalten
    saves_dir: str = ""                # leer = Ordner "saves" neben der Datenbank
    backup_path: str = "data/backup"   # zweites Laufwerk / USB-Stick
    backup_keep_days: float = 14.0     # so lange bleiben tägliche Sicherungen liegen
    backup_interval_hours: float = 24.0
    models_dir: str = "models"         # alle KI-Modelle des Masters
    model_file: str = ""               # Datei, die Clients beim Beitritt holen (leer = keine)
    model_name: str = ""               # Name, unter dem der Client sie in Ollama anmeldet
    life: LifeConfig = field(default_factory=LifeConfig)
    status_people: int = 10            # so viele Personen meldet der Stadt-Knoten je Stadt in status/people ([ui] status_people)


def _req(table: dict, key: str, ctx: str) -> Any:
    if key not in table:
        raise ConfigError(f"{ctx}: Feld '{key}' fehlt")
    return table[key]


def _check_id(value: str, ctx: str) -> str:
    value = str(value)
    if not value or ":" in value or value.startswith("system"):
        raise ConfigError(f"{ctx}: ungültige id '{value}' (kein ':' und nicht mit 'system' beginnen)")
    return value


def load_config(path: str | os.PathLike) -> Config:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"Konfigurationsdatei nicht gefunden: {p}")
    text = p.read_text(encoding="utf-8")
    return replace(parse_config(tomllib.loads(text), source=p), raw_text=text)


def load_config_text(text: str) -> Config:
    """Konfiguration aus Text lesen (so bekommen Clients die Weltkonfiguration vom Master)."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"Weltkonfiguration ist kein gültiges TOML: {e}") from e
    return replace(parse_config(raw), raw_text=text)


def parse_config(raw: dict, source: Path | None = None) -> Config:
    w = raw.get("world", {})
    b = raw.get("broker", {})
    db = raw.get("database", {})
    web = raw.get("web", {})
    sg = raw.get("savegame", {})
    bk = raw.get("backup", {})
    md = raw.get("models", {})

    goods: dict[str, Good] = {}
    for g in raw.get("good", []):
        gid = _check_id(_req(g, "id", "good"), "good")
        if gid in goods:
            raise ConfigError(f"good '{gid}' doppelt")
        price = int(_req(g, "base_price", f"good {gid}"))
        if price <= 0:
            raise ConfigError(f"good {gid}: base_price muss > 0 sein")
        goods[gid] = Good(gid, str(g.get("name", gid)), str(g.get("unit", "Stück")), price, g.get("need"))
    if not goods:
        raise ConfigError("Es ist kein Gut ([[good]]) definiert")

    recipes: dict[str, Recipe] = {}
    for r in raw.get("recipe", []):
        rid = _check_id(_req(r, "id", "recipe"), "recipe")
        ctx = f"recipe {rid}"
        if rid in recipes:
            raise ConfigError(f"recipe '{rid}' doppelt")
        product = str(_req(r, "product", ctx))
        if product not in goods:
            raise ConfigError(f"{ctx}: unbekanntes Produkt '{product}'")
        inputs = {str(k): int(v) for k, v in dict(r.get("inputs", {})).items()}
        for k, v in inputs.items():
            if k not in goods:
                raise ConfigError(f"{ctx}: unbekannte Zutat '{k}'")
            if v <= 0:
                raise ConfigError(f"{ctx}: Zutat '{k}' braucht Menge > 0")
        output = int(_req(r, "output", ctx))
        labor = int(r.get("labor", 0))
        if output <= 0 or labor < 0:
            raise ConfigError(f"{ctx}: output muss > 0 und labor >= 0 sein")
        recipes[rid] = Recipe(rid, str(r.get("name", rid)), product, output, labor, inputs,
                              int(r.get("unlock_cost", 0)))

    used_ids: set[str] = set()
    used_nodes_firms: set[str] = set()

    firms: list[FirmConfig] = []
    for f in raw.get("firm", []):
        fid = _check_id(_req(f, "id", "firm"), "firm")
        ctx = f"firm {fid}"
        if fid in used_ids:
            raise ConfigError(f"id '{fid}' doppelt")
        used_ids.add(fid)
        node = str(_req(f, "node", ctx))
        if node in used_nodes_firms:
            raise ConfigError(f"{ctx}: Knoten '{node}' hat schon eine Firma")
        used_nodes_firms.add(node)
        rec = tuple(str(x) for x in f.get("recipes", []))
        for x in rec:
            if x not in recipes:
                raise ConfigError(f"{ctx}: unbekanntes Rezept '{x}'")
        firms.append(FirmConfig(
            id=fid, name=str(f.get("name", fid)), node=node,
            workers=int(f.get("workers", 2)), labor_per_tick=int(f.get("labor_per_tick", 4)),
            start_capital=int(f.get("start_capital", 0)), recipes=rec,
        ))

    cities: list[CityConfig] = []
    for c in raw.get("city", []):
        cid = _check_id(_req(c, "id", "city"), "city")
        ctx = f"city {cid}"
        if cid in used_ids:
            raise ConfigError(f"id '{cid}' doppelt")
        used_ids.add(cid)
        node = str(_req(c, "node", ctx))
        if node in used_nodes_firms:
            raise ConfigError(f"{ctx}: Knoten '{node}' ist schon eine Firma")
        cities.append(CityConfig(
            id=cid, name=str(c.get("name", cid)), node=node,
            citizens=int(c.get("citizens", 100)), treasury=int(c.get("treasury", 0)),
            households_capital=int(c.get("households_capital", 0)),
            tags=tuple(str(t).lower() for t in c.get("tags", ())),
        ))

    event_types: dict[str, EventType] = {}
    for e in raw.get("event_type", []):
        eid = str(_req(e, "id", "event_type"))
        params = dict(e.get("params", {}))
        if params.get("effect") == "state_order" and params.get("good") not in goods:
            raise ConfigError(f"event_type {eid}: unbekanntes Gut '{params.get('good')}'")
        event_types[eid] = EventType(eid, str(e.get("title", eid)), str(e.get("description", "")),
                                     int(e.get("duration", 24)), params)

    needs: dict[str, NeedSpec] = dict(NEED_DEFAULTS)
    for n in raw.get("need", []):
        nid = str(_req(n, "id", "need"))
        base = needs.get(nid) or NeedSpec(nid, 1.0, 50.0)
        spec = NeedSpec(nid, float(n.get("rise_per_hour", base.rise_per_hour)),
                        float(n.get("relief_per_unit", base.relief_per_unit)),
                        float(n.get("trigger", base.trigger)), float(n.get("weight", base.weight)))
        if spec.rise_per_hour < 0 or spec.relief_per_unit <= 0 or not 0 <= spec.trigger <= 100:
            raise ConfigError(f"need {nid}: rise_per_hour >= 0, relief_per_unit > 0, trigger 0..100 nötig")
        needs[nid] = spec
    for g in goods.values():
        if g.need and g.need not in needs:
            raise ConfigError(f"good {g.id}: unbekanntes Bedürfnis '{g.need}' (bekannt: {', '.join(needs)})")
    tax = float(w.get("income_tax", 0.10))
    benefit = float(w.get("unemployment_benefit", 0.6))
    profit_tax = float(w.get("profit_tax", 0.3))
    if not 0 <= tax < 1 or not 0 <= benefit <= 1 or not 0 <= profit_tax <= 1:
        raise ConfigError("world: income_tax 0..<1, unemployment_benefit 0..1 und profit_tax 0..1 nötig")

    llm_t, think_t = raw.get("llm", {}), raw.get("think", {})
    citizens_per_city = int(llm_t.get("citizens_per_city", 0))
    think_budget = int(think_t.get("budget_per_hour", 0))
    min_per_hour = float(think_t.get("minutes_per_world_hour", 1.0))
    if citizens_per_city < 0 or think_budget < 0 or min_per_hour <= 0:
        raise ConfigError("llm/think: citizens_per_city >= 0, budget_per_hour >= 0, minutes_per_world_hour > 0 nötig")
    if citizens_per_city:
        cities = [replace(c, citizens=citizens_per_city) for c in cities]

    cen = raw.get("central", {})
    if not (0 <= float(cen.get("wage_share", 0.7)) <= 1 and 0 <= float(cen.get("dividend_share", 0.02)) <= 1
            and 0 <= float(cen.get("fee_cap", 0.05)) <= 1 and float(cen.get("reserve_days", 30.0)) >= 0):
        raise ConfigError("central: wage_share, dividend_share, fee_cap 0..1 und reserve_days >= 0 nötig")
    if str(cen.get("fee_source", "cities")) not in ("cities", "state"):
        raise ConfigError("central: fee_source muss 'cities' oder 'state' sein")

    status_people = int(raw.get("ui", {}).get("status_people", 10))
    if not 1 <= status_people <= 500:
        raise ConfigError("ui: status_people muss zwischen 1 und 500 liegen")

    start = w.get("start_time", "2027-01-01T06:00:00")
    start_time = start if isinstance(start, datetime) else datetime.fromisoformat(str(start))

    return Config(
        name=str(w.get("name", "VirtualCompany")),
        currency=str(w.get("currency", "€")),
        start_time=start_time,
        minutes_per_tick=int(w.get("minutes_per_tick", 60)),
        ticks_per_second=float(w.get("ticks_per_second", 1.0)),
        investment_cost_per_labor=int(w.get("investment_cost_per_labor", 500000)),
        broker_type=os.environ.get("VC_BROKER", str(b.get("type", "redis"))),
        broker_url=os.environ.get("VC_REDIS_URL", str(b.get("url", "redis://127.0.0.1:6379/0"))),
        db_path=os.environ.get("VC_DB", str(db.get("path", "data/runtime/welt.sqlite"))),
        web_host=str(web.get("host", "0.0.0.0")),
        web_port=int(web.get("port", 8080)),
        goods=goods,
        recipes=recipes,
        firms=tuple(firms),
        cities=tuple(cities),
        event_types=event_types,
        source=source,
        needs=needs,
        reference_wage=int(w.get("reference_wage", 250)),
        income_tax=tax,
        unemployment_benefit=benefit,
        profit_tax=profit_tax,
        workers_per_labor=max(1, int(w.get("workers_per_labor", 3))),
        model=str(llm_t.get("model", "qwen2.5:3b")),
        citizens_per_city=citizens_per_city,
        think_budget_per_hour=think_budget,
        minutes_per_world_hour=min_per_hour,
        central_enabled=bool(raw.get("central", {}).get("enabled", True)),
        central_event_minutes=float(raw.get("central", {}).get("event_minutes", 40.0)),
        central_wage_share=float(raw.get("central", {}).get("wage_share", 0.7)),
        central_reserve_days=float(raw.get("central", {}).get("reserve_days", 30.0)),
        central_dividend_share=float(raw.get("central", {}).get("dividend_share", 0.02)),
        central_fee_source=str(raw.get("central", {}).get("fee_source", "cities")),
        central_fee_cap=float(raw.get("central", {}).get("fee_cap", 0.05)),

        checkpoint_minutes=max(0.01, float(sg.get("checkpoint_minutes", 10))),
        checkpoint_timeout=max(1.0, float(sg.get("checkpoint_timeout_seconds", 30))),
        end_timeout=max(1.0, float(sg.get("end_timeout_seconds", 60))),
        keep_auto_saves=max(1, int(sg.get("keep_auto", 6))),
        saves_dir=os.environ.get("VC_SAVES_DIR", str(sg.get("dir", ""))),
        backup_path=os.environ.get("VC_BACKUP_PATH", str(bk.get("path", "data/backup"))),
        backup_keep_days=max(0.0, float(bk.get("keep_days", 14))),
        backup_interval_hours=max(0.0001, float(bk.get("interval_hours", 24))),
        models_dir=os.environ.get("VC_MODELS_DIR", str(md.get("dir", "models"))),
        model_file=str(md.get("file", "")),
        model_name=str(md.get("name", "")),
        life=_parse_life(dict(raw.get("life", {}))),
        status_people=status_people,
    )
