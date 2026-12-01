"""Laden und Prüfen der Weltkonfiguration (config/welt.toml)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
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
    with p.open("rb") as f:
        raw = tomllib.load(f)
    return parse_config(raw, source=p)


def parse_config(raw: dict, source: Path | None = None) -> Config:
    w = raw.get("world", {})
    b = raw.get("broker", {})
    db = raw.get("database", {})
    web = raw.get("web", {})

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
        ))

    event_types: dict[str, EventType] = {}
    for e in raw.get("event_type", []):
        eid = str(_req(e, "id", "event_type"))
        params = dict(e.get("params", {}))
        if params.get("effect") == "state_order" and params.get("good") not in goods:
            raise ConfigError(f"event_type {eid}: unbekanntes Gut '{params.get('good')}'")
        event_types[eid] = EventType(eid, str(e.get("title", eid)), str(e.get("description", "")),
                                     int(e.get("duration", 24)), params)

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
    )
