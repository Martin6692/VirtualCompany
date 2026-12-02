"""Alle Knoten der Welt in einem Prozess starten (zum Ausprobieren und für Tests).

Im echten Betrieb läuft jeder Knoten auf seinem eigenen Rechner
(python -m virtualcompany.firm / python -m virtualcompany.city) und spricht
über Redis mit dem Master. Hier teilen sie sich einen Speicher-Bus.
"""

from __future__ import annotations

from pathlib import Path

from virtualcompany.city.node import CityNode
from virtualcompany.common.config import Config
from virtualcompany.firm.memory import FirmMemory
from virtualcompany.firm.node import FirmNode
from virtualcompany.master.broker import Broker
from virtualcompany.nodes.base import NodeBase


def attach_engine_nodes(broker: Broker, config: Config, strategist_factory=None,
                        memory_dir: str | Path | None = None, seed: int | None = None, llm=None,
                        answer_async: bool = True) -> list[NodeBase]:
    """Je einen Firmenknoten pro Firma und einen Stadtknoten pro Stadt-PC anmelden."""
    nodes: list[NodeBase] = []
    for f in config.firms:
        mem = FirmMemory(Path(memory_dir) / f"{f.id}.json" if memory_dir else None)
        strat = strategist_factory(config, f) if strategist_factory else None
        nodes.append(FirmNode(broker, f, config, strategist=strat, memory=mem, llm=llm))
    for node_id in dict.fromkeys(c.node for c in config.cities):
        nodes.append(CityNode(broker, node_id, config, seed=seed, llm=llm))
    for n in nodes:
        n.answer_async = answer_async
        n.start()
    return nodes
