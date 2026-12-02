"""Welt ohne Netzwerk und ohne Wartezeit durchrechnen und Kennzahlen ausgeben.

    python -m virtualcompany.simulate --config config/welt-voll.toml --days 30

Läuft komplett im Speicher (kein Redis, kein Browser) und braucht nur Python.
Gut zum Abstimmen der Konfiguration, bevor die echten Rechner laufen.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from typing import Any

from virtualcompany.common.config import Config, load_config
from virtualcompany.engine import attach_engine_nodes
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker
from virtualcompany.master.world import World


@dataclass
class Report:
    ticks: int
    days: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    final: dict[str, Any] = field(default_factory=dict)


def run(config: Config, ticks: int, seed: int = 1, events: dict[int, str] | None = None,
        strategist_factory=None, sample_every: int = 24) -> tuple[World, list, Report]:
    broker = MemoryBroker()
    world = build_world(config, db_path=":memory:", broker=broker)
    nodes = attach_engine_nodes(broker, config, strategist_factory=strategist_factory, seed=seed)
    cities = [st for n in nodes if hasattr(n, "cities") for st in n.cities.values()]
    firms = [n for n in nodes if hasattr(n, "firm")]
    world.start()
    report = Report(ticks)
    events = events or {}
    for t in range(1, ticks + 1):
        if t in events:
            world.trigger_event(events[t])
        world.step()
        if t % sample_every == 0:
            stats = [c.engine.stats() for c in cities]
            citizens = sum(s["citizens"] for s in stats) or 1
            report.days.append({
                "tag": t // 24,
                "beschäftigung": round(sum(s["employed"] for s in stats) / citizens, 3),
                "stimmung": round(sum(s["mood"] * s["citizens"] for s in stats) / citizens, 1),
                "preise": world.market.prices(),
                "firmen": {f.firm.id: world.ledger.balance(f.firm.id) for f in firms},
                "haushalte": sum(world.ledger.balance(c.city.households_account) for c in cities),
                "umlauf": world.snapshot()["money"]["circulation"],
            })
        bad = world.ledger.check_invariants()
        if bad:
            report.problems.extend(bad)
            break
    report.final = world.snapshot()
    return world, nodes, report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m virtualcompany.simulate")
    ap.add_argument("--config", default="config/welt-voll.toml")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--every", type=int, default=5, help="Tabellenzeile alle N Tage")
    args = ap.parse_args(argv)
    config = load_config(args.config)
    world, nodes, rep = run(config, args.days * 24, seed=args.seed)
    goods = list(config.goods)
    print(f"{'Tag':>4} {'Arbeit':>7} {'Stimmung':>8} " + " ".join(f"{g[:8]:>8}" for g in goods))
    for d in rep.days:
        if d["tag"] % args.every == 0 or d["tag"] == args.days:
            print(f"{d['tag']:>4} {d['beschäftigung']:>7.0%} {d['stimmung']:>8.1f} " +
                  " ".join(f"{d['preise'][g] / 100:>8.2f}" for g in goods))
    print()
    for f in rep.final["firms"]:
        print(f"{f['name']:<26} Konto {f['balance'] / 100:>10,.2f} €  Arbeit {f.get('labor_capacity')}  "
              f"Rezepte {', '.join(f.get('recipes', []))}")
    print(f"\nGeld im Umlauf {rep.final['money']['circulation'] / 100:,.2f} €, Summe aller Salden "
          f"{rep.final['money']['total']}, Probleme: {rep.problems or 'keine'}")
    return 1 if rep.problems else 0


if __name__ == "__main__":
    sys.exit(main())
