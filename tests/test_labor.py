"""Arbeitsmarkt im Master: Stellen, Bewerber, Verträge, Lohnabrechnung."""

import pytest

from virtualcompany.common import messages as m


def send(broker, sender, typ, data):
    broker.publish(m.CH_INBOX, m.make_message(typ, sender, data))


def collect(broker, node):
    box = []
    broker.subscribe(m.ch_reply(node), lambda ch, msg: box.append(msg))
    return box


def people(n, min_wage=50, skill=1.0):
    return [{"id": i, "min_wage": min_wage, "skill": skill + i / 1000} for i in range(1, n + 1)]


def test_hiring_pays_wages_and_withholds_tax(world, config, broker):
    firm, city = config.firms[0], config.cities[0]
    box = collect(broker, city.node)
    send(broker, firm.node, m.T_JOBS, {"account": firm.id, "slots": 6, "wage": 80})
    send(broker, city.node, m.T_APPLY, {"city": city.id, "people": people(10)})
    world.step()                                   # Einstellung und erste Lohnzahlung im selben Tick
    assert world.labor.employees(firm.id) == 6
    pay = next(x for x in box if x["type"] == m.T_PAYROLL)["data"]
    assert len(pay["employed"]) == 6 and len(pay["paid"]) == 6
    tax = int(80 * config.income_tax)
    assert set(pay["paid"].values()) == {80 - tax} and pay["tax"] == tax * 6
    assert world.ledger.balance(firm.id) == firm.start_capital - 80 * 6
    assert world.ledger.balance(city.id) == city.treasury + tax * 6
    assert world.ledger.check_invariants() == []


def test_workforce_limits_production(world, config, broker):
    firm, city = config.firms[0], config.cities[0]
    box = collect(broker, firm.node)
    send(broker, firm.node, m.T_JOBS, {"account": firm.id, "slots": 6, "wage": 80})
    world.step()                                   # niemand beworben: keine Arbeitskraft
    assert world.production.capacity(firm.id) == 0
    send(broker, firm.node, m.T_PRODUCE, {"account": firm.id, "recipe": "getreide_anbau", "runs": 1})
    assert box[-1]["data"]["ok"] is False and "Arbeitskraft" in box[-1]["data"]["error"]
    send(broker, city.node, m.T_APPLY, {"city": city.id, "people": people(10)})
    world.step()
    assert world.production.capacity(firm.id) == 2        # 6 Beschäftigte = 2 Arbeitseinheiten


def test_unused_labor_accumulates_for_big_runs(world, config, broker):
    firm, city = config.firms[0], config.cities[0]
    box = collect(broker, firm.node)
    send(broker, firm.node, m.T_JOBS, {"account": firm.id, "slots": 3, "wage": 80})   # nur 1 Arbeitseinheit
    send(broker, city.node, m.T_APPLY, {"city": city.id, "people": people(10)})
    world.step()
    send(broker, firm.node, m.T_PRODUCE, {"account": firm.id, "recipe": "getreide_anbau", "runs": 1})   # braucht 2
    assert box[-1]["data"]["ok"] is False
    world.step()
    world.step()
    send(broker, firm.node, m.T_PRODUCE, {"account": firm.id, "recipe": "getreide_anbau", "runs": 1})
    assert box[-1]["data"]["ok"] is True


def test_best_paying_firm_hires_first_and_applicants_need_acceptable_wage(world, config, broker):
    firm, city = config.firms[0], config.cities[0]
    send(broker, firm.node, m.T_JOBS, {"account": firm.id, "slots": 6, "wage": 40})
    send(broker, city.node, m.T_APPLY, {"city": city.id, "people": people(10, min_wage=60)})
    world.step()
    assert world.labor.employees(firm.id) == 0     # Lohn zu niedrig
    send(broker, firm.node, m.T_JOBS, {"account": firm.id, "slots": 6, "wage": 70})
    send(broker, city.node, m.T_APPLY, {"city": city.id, "people": people(10, min_wage=60)})
    world.step()
    assert world.labor.employees(firm.id) == 6


def test_fewer_slots_means_layoffs_and_quitting_frees_people(world, config, broker):
    firm, city = config.firms[0], config.cities[0]
    send(broker, firm.node, m.T_JOBS, {"account": firm.id, "slots": 6, "wage": 80})
    send(broker, city.node, m.T_APPLY, {"city": city.id, "people": people(10)})
    world.step()
    send(broker, firm.node, m.T_JOBS, {"account": firm.id, "slots": 3, "wage": 80})
    world.step()
    assert world.labor.employees(firm.id) == 3
    some = next(iter(world.labor.contracts.values()))
    send(broker, city.node, m.T_QUIT, {"city": city.id, "ids": [some.cid]})
    assert world.labor.employees(firm.id) == 2


def test_firm_without_money_cannot_keep_staff(world, config, broker):
    firm, city = config.firms[0], config.cities[0]
    world.ledger.transfer(firm.id, "system:zentralbank", world.ledger.balance(firm.id))   # Kasse leer
    send(broker, firm.node, m.T_JOBS, {"account": firm.id, "slots": 3, "wage": 80})
    send(broker, city.node, m.T_APPLY, {"city": city.id, "people": people(5)})
    for _ in range(10):
        world.step()
        send(broker, city.node, m.T_APPLY, {"city": city.id, "people": people(5)})
    assert world.labor.stats["unpaid"] > 0
    assert world.ledger.balance(firm.id) == 0 and world.ledger.check_invariants() == []


def test_nodes_may_only_act_for_their_own_accounts(world, config, broker):
    firm, city = config.firms[0], config.cities[0]
    box = collect(broker, "client-evil")
    send(broker, "client-evil", m.T_JOBS, {"account": firm.id, "slots": 6, "wage": 1})
    send(broker, "client-evil", m.T_APPLY, {"city": city.id, "people": people(3)})
    world.step()
    assert world.labor.employees(firm.id) == 0 and world.labor.pool() == 0


def test_contracts_survive_restart(world, config, broker, tmp_path):
    from virtualcompany.master.bootstrap import build_world
    firm, city = config.firms[0], config.cities[0]
    send(broker, firm.node, m.T_JOBS, {"account": firm.id, "slots": 6, "wage": 80})
    send(broker, city.node, m.T_APPLY, {"city": city.id, "people": people(10)})
    world.step()
    world.labor.save()
    world.ledger.close()
    again = build_world(config, db_path=str(tmp_path / "welt.sqlite"), broker=broker)
    assert again.labor.employees(firm.id) == 6
    again.ledger.close()


def test_unemployment_emerges_in_the_full_world(config):
    from pathlib import Path

    from virtualcompany.common.config import load_config
    from virtualcompany.simulate import run
    cfg = load_config(Path(__file__).resolve().parents[1] / "config" / "welt-voll.toml")
    world, _nodes, rep = run(cfg, 24 * 6, seed=4)
    summary = world.snapshot()["labor"]
    assert 0.2 < summary["unemployment"] < 0.8
    assert summary["hired"] > 0 and summary["avg_wage"] > 0
    assert rep.problems == []
