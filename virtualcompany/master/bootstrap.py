"""Setzt alle Master-Bausteine zu einer Welt zusammen."""

from __future__ import annotations

from datetime import datetime

from virtualcompany.common.config import Config
from virtualcompany.master.broker import Broker, make_broker
from virtualcompany.master.central import Central
from virtualcompany.common import messages as m
from virtualcompany.master.catalog import Catalog
from virtualcompany.master.events import EventManager
from virtualcompany.master.insolvency import Insolvency
from virtualcompany.master.patents import PatentRegister
from virtualcompany.master.ideas import IdeaReviewer
from virtualcompany.master.ledger import SYSTEM_STATE, Ledger
from virtualcompany.master.logs import LogBuffer
from virtualcompany.master.market import Market
from virtualcompany.master.production import Production
from virtualcompany.master.world import World


def build_world(config: Config, db_path: str | None = None, broker: Broker | None = None) -> World:
    ledger = Ledger(db_path or config.db_path)
    broker = broker or make_broker(config.broker_type, config.broker_url)
    market = Market(ledger, config.goods)
    production = Production(ledger, config.recipes)
    ideas = IdeaReviewer(ledger, production, config.recipes, config.investment_cost_per_labor,
                         sink_account=SYSTEM_STATE)
    events = EventManager(config.event_types, market, state_account=SYSTEM_STATE)
    events.good_need = {g.id: g.need for g in config.goods.values() if g.need}
    world = World(config, ledger, broker, market, production, ideas, events, LogBuffer())
    # Materialkatalog zuerst: aktivierte Materialien müssen in der Konfiguration stehen, bevor die Firmen
    # ihren gespeicherten Zustand (freigeschaltete Rezepte) laden
    catalog = Catalog(config)
    catalog.bind(ledger, market, on_activated=lambda goods, recipes: _announce_catalog(world, goods, recipes))
    catalog.restore()
    world.setup()
    central = Central(ledger, events, [c.id for c in config.cities],
                      {c.id: c.households_account for c in config.cities},
                      enabled=config.central_enabled, event_minutes=config.central_event_minutes,
                      trigger=lambda kind, params=None: world.trigger_event(kind, params),
                      wage_share=config.central_wage_share, reserve_days=config.central_reserve_days,
                      dividend_share=config.central_dividend_share, fee_source=config.central_fee_source,
                      fee_cap=config.central_fee_cap, income_tax=config.income_tax,
                      population=lambda: _populations(world, config))
    central.city_names = {c.id: c.name for c in config.cities}
    central.city_tags = {c.id: tuple(c.tags) for c in config.cities}
    central.sim_time = lambda tick: datetime.fromisoformat(world.sim_time(tick))
    central.setup(world.tick)
    world.central = central
    if central.enabled:                        # Lohnsteuer läuft über das Finanzamt (ohne Änderung der Beträge)
        world.labor.tax_router = central.route_tax

    # Patente, Insolvenz (Hooks: Ideen, Produktion, Welttakt)
    patents = PatentRegister(ledger, production, SYSTEM_STATE,
                             known_products=lambda p: p in catalog.materials or p in config.goods)
    production.patent_guard = patents.blocked
    ideas.catalog, ideas.patents = catalog, patents
    world.catalog, world.patents = catalog, patents
    world.insolvency = Insolvency(world)
    world.insolvency.restore()
    return world


def _populations(world: World, config: Config) -> dict[str, int]:
    """Einwohner je Stadt laut Meldung des Stadt-Knotens (Rückfall: Startzahl aus der Konfiguration)."""
    out = {}
    for c in config.cities:
        n = world._city_status(world.nodes.get(c.node), c.id).get("citizens")
        out[c.id] = int(n) if isinstance(n, (int, float)) and n > 0 else c.citizens
    return out


def _announce_catalog(world: World, goods, recipes) -> None:
    """Neu aufgenommene Güter und Rezepte allen Knoten melden (Clients haben eine eigene Konfiguration)."""
    data = {"goods": [{"id": g.id, "name": g.name, "unit": g.unit, "base_price": g.base_price, "need": g.need}
                      for g in goods],
            "recipes": [{"id": r.id, "name": r.name, "product": r.product, "output": r.output, "labor": r.labor,
                         "inputs": r.inputs, "unlock_cost": r.unlock_cost} for r in recipes]}
    for node in sorted(set(world.owners.values())):
        world.broker.publish(m.ch_reply(node), m.make_message(m.T_CATALOG, "master", data, world.tick))
