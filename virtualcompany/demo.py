"""Regelbasierte Platzhalter für Firmen und Städte.

Solange es noch keine echten Client-Knoten (KI-Chef, Stadt-Engine) gibt,
lassen diese Demo-Knoten die Welt schon laufen: Die Firma baut Getreide an,
mahlt Mehl, backt Brot, verkauft es und zahlt Löhne an die Haushalte. Die Stadt
kauft Brot nach Hunger und isst es auf. So ist der Geldkreislauf geschlossen.

Sie sprechen exakt dasselbe Nachrichtenformat wie später die echten Knoten
und eignen sich deshalb auch als Vorlage.
"""

from __future__ import annotations

import math
from typing import Any

from virtualcompany.common import messages as m
from virtualcompany.common.config import CityConfig, Config, FirmConfig
from virtualcompany.master.broker import Broker

WAGE_PER_LABOR = 250          # Cent Lohn pro Arbeitseinheit und Tick (Festlohn)
MAX_BREAD_STOCK = 150         # darüber backt die Demo-Firma nicht weiter
MEALS_PER_DAY = 3
BREAD = "brot"


def _eur(cents: int) -> str:
    """1234567 -> '12.345,67 €'"""
    return f"{cents / 100:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


class _Node:
    def __init__(self, broker: Broker, node_id: str):
        self.broker = broker
        self.node = node_id
        self.tick = 0
        self.prices: dict[str, int] = {}
        self.demand: dict[str, float] = {}
        self.paused = False
        broker.subscribe(m.CH_TICK, self._on_tick)
        broker.subscribe(m.ch_control(node_id), self._on_control)

    def send(self, typ: str, data: dict[str, Any]) -> None:
        self.broker.publish(m.CH_INBOX, m.make_message(typ, self.node, data, self.tick))

    def log(self, text: str, agent: str | None = None) -> None:
        self.send(m.T_LOG, {"text": text, "agent": agent})

    def _on_tick(self, _ch: str, msg: dict[str, Any]) -> None:
        d = msg["data"]
        self.tick = d["tick"]
        self.prices = {g: v["last_price"] for g, v in d["market"].items()}
        self.demand = d.get("demand_factors", {})

    def _on_control(self, _ch: str, msg: dict[str, Any]) -> None:
        cmd = msg["data"].get("command")
        if cmd == "pause":
            self.paused = True
        elif cmd == "resume":
            self.paused = False
        elif cmd == "reset":
            self.reset()
        self.log(f"Befehl erhalten: {cmd}")

    def reset(self) -> None:
        pass


class DemoFirm(_Node):
    PREFERENCE = ("brot_backen", "mehl_mahlen", "getreide_anbau")

    def __init__(self, broker: Broker, firm: FirmConfig, city: CityConfig, config: Config):
        super().__init__(broker, firm.node)
        self.firm = firm
        self.city = city
        self.recipes = config.recipes
        self.base_price = config.goods[BREAD].base_price if BREAD in config.goods else 250
        self.price = self.base_price
        self.sold_today = 0
        broker.subscribe(m.ch_reply(firm.node), self._on_reply)
        self.send(m.T_HELLO, {"role": "firm", "agents": ["chef (demo)"] +
                              [f"mitarbeiter-{i + 1} (demo)" for i in range(firm.workers)]})

    def reset(self) -> None:
        self.price = self.base_price

    def _on_reply(self, _ch: str, msg: dict[str, Any]) -> None:
        if msg["type"] == m.T_FILL and msg["data"].get("side") == "sell":
            self.sold_today += msg["data"]["qty"]
        elif msg["type"] == m.T_ACCOUNTS and not self.paused:
            acc = msg["data"]["accounts"].get(self.firm.id)
            if acc:
                self._act(acc)

    def _act(self, acc: dict[str, Any]) -> None:
        stock = dict(acc["holdings"])
        unsold = stock.get(BREAD, 0)
        labor = acc.get("labor_left", 0)
        allowed = set(acc.get("recipes", []))
        used = 0

        # Produzieren: immer die höchste Stufe, für die Zutaten da sind –
        # aber nicht endlos auf Lager
        while labor > 0 and stock.get(BREAD, 0) < MAX_BREAD_STOCK:
            for rid in self.PREFERENCE:
                r = self.recipes.get(rid)
                if r and rid in allowed and r.labor <= labor and \
                        all(stock.get(g, 0) >= q for g, q in r.inputs.items()):
                    self.send(m.T_PRODUCE, {"account": self.firm.id, "recipe": rid, "runs": 1})
                    for g, q in r.inputs.items():
                        stock[g] -= q
                    stock[r.product] = stock.get(r.product, 0) + r.output
                    labor -= r.labor
                    used += r.labor
                    break
            else:
                break

        # Preis anpassen: Ladenhüter -> billiger, ausverkauft -> teurer
        if unsold > 40:
            self.price = max(self.base_price // 2, int(self.price * 0.97))
        elif unsold < 10:
            self.price = min(self.base_price * 3, int(self.price * 1.02) + 1)

        if stock.get(BREAD, 0) > 0:
            self.send(m.T_ORDER, {"account": self.firm.id, "good": BREAD, "side": "sell",
                                  "qty": stock[BREAD], "limit": self.price, "ttl": 1})

        # Festlohn an die Haushalte der Stadt, auch wenn gerade wenig zu tun ist
        wages = acc.get("labor_capacity", 0) * WAGE_PER_LABOR
        if wages and acc["balance"] >= wages:
            self.send(m.T_TRANSFER, {"from": self.firm.id, "to": self.city.households_account,
                                     "amount": wages, "memo": "Löhne"})

        if self.tick % 24 == 0:
            self.log(f"Tagesbilanz: {self.sold_today} Brot verkauft, Preis {_eur(self.price)}, "
                     f"Kontostand {_eur(acc['balance'])}", agent="chef (demo)")
            self.sold_today = 0
        self.send(m.T_STATUS, {"tasks": [f"Brot backen, Preis {_eur(self.price)}"],
                               "agents": ["chef (demo)"] +
                                         [f"mitarbeiter-{i + 1} (demo)" for i in range(self.firm.workers)]})


class DemoCity(_Node):
    def __init__(self, broker: Broker, city: CityConfig, base_price: int):
        super().__init__(broker, city.node)
        self.city = city
        self.base_price = base_price
        self.hunger = 0.0     # offene Mahlzeiten aller Bürger
        self.eaten_today = 0
        broker.subscribe(m.ch_reply(city.node), self._on_reply)
        self.send(m.T_HELLO, {"role": "city", "agents": []})

    def reset(self) -> None:
        self.hunger = 0.0

    def _on_reply(self, _ch: str, msg: dict[str, Any]) -> None:
        if msg["type"] == m.T_ACCOUNTS and not self.paused:
            acc = msg["data"]["accounts"].get(self.city.households_account)
            if acc:
                self._act(acc)

    def _act(self, acc: dict[str, Any]) -> None:
        c = self.city
        factor = float(self.demand.get(BREAD, 1.0))
        self.hunger = min(self.hunger + c.citizens * MEALS_PER_DAY / 24 * factor, c.citizens * MEALS_PER_DAY)

        stock = acc["holdings"].get(BREAD, 0)
        eat = min(stock, int(self.hunger))
        if eat > 0:
            self.send(m.T_CONSUME, {"account": c.households_account, "good": BREAD, "qty": eat,
                                    "memo": "Mahlzeiten"})
            self.hunger -= eat
            self.eaten_today += eat
            stock -= eat

        want = math.ceil(self.hunger) - stock
        if want > 0:
            urgency = min(1.0, self.hunger / max(1, c.citizens))
            last = self.prices.get(BREAD, self.base_price)
            limit = max(1, int(last * (1.05 + 0.3 * urgency)))
            budget = int(acc["balance"] * 0.2)
            want = min(want, budget // limit)
            if want > 0:
                self.send(m.T_ORDER, {"account": c.households_account, "good": BREAD, "side": "buy",
                                      "qty": want, "limit": limit, "ttl": 1})

        if self.tick % 24 == 0:
            self.log(f"{c.name}: {self.eaten_today} Mahlzeiten heute, offener Hunger {self.hunger:.0f}, "
                     f"Haushaltskasse {_eur(acc['balance'])}")
            self.eaten_today = 0
        self.send(m.T_STATUS, {"tasks": [f"Hunger {self.hunger:.0f}", f"Brot im Haus {stock}"],
                               "citizens": c.citizens})


def attach_demo_nodes(broker: Broker, config: Config) -> list[_Node]:
    """Je eine Demo-Firma pro Firma und eine Demo-Stadt pro Stadt anmelden."""
    if not config.cities:
        return []
    base = config.goods[BREAD].base_price if BREAD in config.goods else 250
    nodes: list[_Node] = []
    for i, f in enumerate(config.firms):
        nodes.append(DemoFirm(broker, f, config.cities[i % len(config.cities)], config))
    for c in config.cities:
        nodes.append(DemoCity(broker, c, base))
    return nodes
