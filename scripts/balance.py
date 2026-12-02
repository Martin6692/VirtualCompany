#!/usr/bin/env python
"""Wirtschaftsbalance: die Welt im Speicher über viele Tage durchrechnen und Kennzahlen protokollieren.

    PYTHONPATH=. python scripts/balance.py --config config/welt-voll.toml --days 120 --every 10 [--seed 1] [--markdown]

Läuft ohne Redis und Netzwerk (wie ``python -m virtualcompany.simulate``), schreibt aber zusätzlich Bank,
Insolvenz, Bevölkerung und Preise gegen den Richtwert mit. Ausgabe: Tabelle auf der Konsole oder mit
``--markdown`` als Markdown (für docs/14-balance.md). Exit-Code 1 bei Verstößen (Ledger-Summe ≠ 0,
Bevölkerung kollabiert oder explodiert, Todesspirale bei Stimmung/Arbeitslosigkeit).
"""

from __future__ import annotations

import argparse
import statistics
import sys
from dataclasses import replace
from typing import Any

from virtualcompany.common.config import load_config
from virtualcompany.engine import attach_engine_nodes
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker


def collect(world, nodes, config) -> dict[str, Any]:
    cities = [st for n in nodes if hasattr(n, "cities") for st in n.cities.values()]
    engines = [c.engine for c in cities]
    pop = sum(len(e.citizens) for e in engines)
    mood = sum(e.stats()["mood"] * len(e.citizens) for e in engines) / max(1, pop)
    workers = employed = 0
    for e in engines:
        for c in e.citizens:
            if e.life.is_worker(c.id):
                workers += 1
                employed += 1 if c.employed else 0
    stats = [e.stats() for e in engines]
    needs = {k: round(sum(st["needs"][k] * st["citizens"] for st in stats) / max(1, pop), 1)
             for k in stats[0]["needs"]} if stats else {}
    life = [st["life"] for st in stats]
    snap = world.snapshot()
    prices = world.market.prices()
    rel = {g: prices[g] / gd.base_price for g, gd in config.goods.items() if g in prices and gd.base_price}
    bank = snap["bank"]
    firm_ids = [f["id"] for f in snap["firms"]]
    firm_money = [world.ledger.balance(f) for f in firm_ids]
    return {
        "tick": snap["tick"], "tag": snap["tick"] // 24,
        "bevoelkerung": pop,
        "beduerfnisse": needs,
        "verzweifelt": sum(st["desperate"] for st in stats),
        "bargeld_median": int(statistics.median(st["cash_median"] for st in stats)) if stats else 0,
        "geburten": sum(l["births"] for l in life), "tode": sum(l["deaths"] for l in life),
        "alter": round(sum(l["avg_age"] * st["citizens"] for l, st in zip(life, stats)) / max(1, pop), 1),
        "stimmung": round(mood, 1),
        "arbeitslos": round(1 - employed / max(1, workers), 3),
        "firmen_summe": sum(firm_money), "firmen_min": min(firm_money, default=0),
        "preis_rel": rel,
        "zins": bank["rate"], "kredite": bank["loan_volume"], "kredite_offen": bank["open_loans"],
        "ausfaelle": bank["defaulted_loans"], "spar": bank["savings_volume"],
        "umlauf": snap["money"]["circulation"], "ledger": snap["money"]["total"],
        "insolvenzen": len(world.insolvency.cases),
        "freie_plaetze": len(world.insolvency.vacant),
        "gruendungen": len(world.insolvency.founders),
        "haushalte": sum(world.ledger.balance(c.id + ":haushalte") for c in config.cities),
        "stadtkassen": sum(world.ledger.balance(c.id) for c in config.cities),
        "zentral": sum(a["balance"] for a in world.ledger.accounts() if a["kind"] == "central"),
        "staat": world.ledger.balance("system:staat"),
        "stellen": sum(o.slots for o in world.labor.openings.values()),
        "beschaeftigte": len(world.labor.contracts),
        "kapazitaet": sum(world.production.facility_capacity(f) for f in firm_ids),
        "firmenkredite": sum(1 for ln in world.bank.loans.values() if ln.borrower in firm_ids)
        if hasattr(world.bank, "loans") and isinstance(world.bank.loans, dict) else 0,
    }


def stress_config(config):
    """Dünnes Startkapital bei zwei Firmen: sie sollen unter Druck geraten (Insolvenz und Neugründung testen)."""
    firms = tuple(replace(f, start_capital=min(f.start_capital, 150_000)) if i >= len(config.firms) - 2 else f
                  for i, f in enumerate(config.firms))
    return replace(config, firms=firms)


STRESS_EVENTS = {5: "krise", 30: "krise", 31: "krise", 60: "krise"}      # Tag -> Ereignis


def run(config_path: str, days: int, every: int, seed: int, stress: bool = False
        ) -> tuple[list[dict[str, Any]], list[str], Any]:
    config = load_config(config_path)
    if stress:
        config = stress_config(config)
    broker = MemoryBroker()
    world = build_world(config, db_path=":memory:", broker=broker)
    nodes = attach_engine_nodes(broker, config, seed=seed)
    world.start()
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    rows.append(collect(world, nodes, config))
    events = {d * 24: k for d, k in STRESS_EVENTS.items()} if stress else {}
    for t in range(1, days * 24 + 1):
        if t in events and events[t] in config.event_types:
            world.trigger_event(events[t])
        world.step()
        if t % (every * 24) == 0 or t == days * 24:
            rows.append(collect(world, nodes, config))
            r = rows[-1]
            print(f"  Tag {r['tag']}: Einw. {r['bevoelkerung']}, Stimmung {r['stimmung']}, arbeitslos "
                  f"{r['arbeitslos']:.0%}, Insolv. {r['insolvenzen']}", file=sys.stderr, flush=True)
        bad = world.ledger.check_invariants()
        if bad:
            problems.append(f"Tick {t}: {bad}")
            break
    return rows, problems, (world, nodes, config)


def verdicts(rows: list[dict[str, Any]], problems: list[str]) -> list[str]:
    out = list(problems)
    first, last = rows[0], rows[-1]
    if any(r["ledger"] != 0 for r in rows):
        out.append("Ledger-Summe war nicht 0")
    if last["bevoelkerung"] < 0.6 * first["bevoelkerung"]:
        out.append(f"Bevölkerung eingebrochen: {first['bevoelkerung']} -> {last['bevoelkerung']}")
    if last["bevoelkerung"] > 2.0 * first["bevoelkerung"]:
        out.append(f"Bevölkerung explodiert: {first['bevoelkerung']} -> {last['bevoelkerung']}")
    tail = rows[len(rows) // 2:]
    if statistics.mean(r["stimmung"] for r in tail) < 40:
        out.append("Stimmung dauerhaft unter 40 (Todesspirale)")
    if statistics.mean(r["arbeitslos"] for r in tail) > 0.5:
        out.append("Arbeitslosigkeit dauerhaft über 50 %")
    real = lambda r: r["firmen_summe"] + r["haushalte"] + r["stadtkassen"]     # ohne Zentralfirmen-Konten
    if real(last) > 3 * max(1, real(first)):
        out.append("Realgeld (Firmen, Haushalte, Städte) explodiert (> 3-fach)")
    if real(last) < 0.4 * real(first):
        out.append("Realgeld (Firmen, Haushalte, Städte) bricht ein (< 40 %)")
    circ = lambda r: real(r) + r["zentral"]                                    # Realgeld plus Zentralkonten
    if abs(circ(last) - circ(first)) > 0.15 * max(1, circ(first)):
        out.append(f"Realgeld plus Zentralkonten nicht im Kreislauf: {circ(first) / 100:,.0f} -> {circ(last) / 100:,.0f} €")
    for g in last["preis_rel"]:
        if not 0.2 <= last["preis_rel"][g] <= 5.0:
            out.append(f"Preis {g} außerhalb 0,2..5 x Richtwert: {last['preis_rel'][g]:.2f}")
    return out


def table(rows: list[dict[str, Any]], goods: list[str], markdown: bool) -> str:
    head = ["Tag", "Einw.", "Stimmung", "Arbeitsl.", "Firmen € Summe", "Firmen € min", "Zins", "Kredite €",
            "Ausf.", "Insolv.", "Neugr.", "frei", "Real €", "Zentral €", "Ledger", "Kap.", "Stellen", "Firmenkr."] + [f"{g[:7]} x" for g in goods]
    lines = []
    for r in rows:
        lines.append([str(r["tag"]), str(r["bevoelkerung"]), f"{r['stimmung']:.1f}", f"{r['arbeitslos']:.0%}",
                      f"{r['firmen_summe'] / 100:,.0f}", f"{r['firmen_min'] / 100:,.0f}", f"{r['zins']:.1%}",
                      f"{r['kredite'] / 100:,.0f}", str(r["ausfaelle"]), str(r["insolvenzen"]), str(r["gruendungen"]),
                      str(r["freie_plaetze"]),
                      f"{(r['firmen_summe'] + r['haushalte'] + r['stadtkassen']) / 100:,.0f}",
                      f"{r['zentral'] / 100:,.0f}", str(r["ledger"]), str(r["kapazitaet"]), str(r["stellen"]),
                      str(r["firmenkredite"])] +
                     [f"{r['preis_rel'].get(g, 0):.2f}" for g in goods])
    if markdown:
        out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
        out += ["| " + " | ".join(l) + " |" for l in lines]
        return "\n".join(out)
    w = [max(len(head[i]), *(len(l[i]) for l in lines)) for i in range(len(head))]
    fmt = lambda cols: "  ".join(c.rjust(w[i]) for i, c in enumerate(cols))
    return "\n".join([fmt(head)] + [fmt(l) for l in lines])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", default="config/welt-voll.toml")
    ap.add_argument("--days", type=int, default=120)
    ap.add_argument("--every", type=int, default=10)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--markdown", action="store_true")
    ap.add_argument("--stress", action="store_true",
                    help="Stresslauf: zwei Firmen mit dünnem Startkapital und Wirtschaftskrisen (Insolvenz/Neugründung)")
    args = ap.parse_args(argv)
    rows, problems, (world, _nodes, config) = run(args.config, args.days, args.every, args.seed, args.stress)
    print(table(rows, list(config.goods), args.markdown))
    print()
    snap = world.snapshot()
    for f in snap["firms"]:
        print(f"{f['name']:<26} Konto {f['balance'] / 100:>10,.2f} €")
    print("Bedürfnispegel (0 = satt, 100 = Not) am Ende:", rows[-1]["beduerfnisse"],
          "| verzweifelt:", rows[-1]["verzweifelt"], "| Geburten/Tode:", rows[-1]["geburten"], rows[-1]["tode"],
          "| Alter:", rows[-1]["alter"], "| Bargeld-Median:", rows[-1]["bargeld_median"])
    firm_loans = [ln for ln in world.bank.loans.values() if ln.account in {f["id"] for f in snap["firms"]}]
    if firm_loans:
        by_purpose: dict[str, list[int]] = {}
        for ln in firm_loans:
            by_purpose.setdefault(ln.purpose.split(":")[0] or "?", []).append(ln.principal)
        print("Firmenkredite:", ", ".join(f"{k} {len(v)}x (zus. {sum(v) / 100:,.0f} €)" for k, v in by_purpose.items()),
              "| Status:", {st: sum(1 for ln in firm_loans if ln.status == st) for st in {ln.status for ln in firm_loans}})
    for c in world.insolvency.cases:
        print(f"Insolvenz: {c.get('firm_name') or c.get('name') or c.get('firm')} (Tick {c.get('tick')}) "
              f"{c.get('reason', '')}")
    bad = verdicts(rows, problems)
    print("\nBefund:", "; ".join(bad) if bad else "stabil (keine Verstöße)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
