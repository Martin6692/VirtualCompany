"""Setzt alle Master-Bausteine zu einer Welt zusammen."""

from __future__ import annotations

from virtualcompany.common.config import Config
from virtualcompany.master.broker import Broker, make_broker
from virtualcompany.master.central import Central
from virtualcompany.master.events import EventManager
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
    world = World(config, ledger, broker, market, production, ideas, events, LogBuffer())
    world.setup()
    central = Central(ledger, events, [c.id for c in config.cities],
                      {c.id: c.households_account for c in config.cities},
                      enabled=config.central_enabled, event_minutes=config.central_event_minutes,
                      trigger=lambda kind: world.trigger_event(kind))
    central.setup(world.tick)
    world.central = central
    return world
