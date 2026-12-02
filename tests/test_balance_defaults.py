"""Kindergeld aus der Stadtkasse und ein kurzer Balance-Rauchtest mit den Vorgaben der Beispielwelt."""

import importlib.util
from dataclasses import replace
from pathlib import Path

import pytest

from virtualcompany.city.engine import CityEngine
from virtualcompany.common.config import ConfigError, load_config, load_config_text

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def full():
    return load_config(ROOT / "config" / "welt-voll.toml")


def _engine(cfg, benefit):
    cfg = replace(cfg, life=replace(cfg.life, child_benefit=benefit))
    e = CityEngine(cfg.cities[0], cfg, seed=3)
    e.init_wealth(cfg.cities[0].households_capital)
    return e


def _kids(e):
    return [c for c in e.citizens if e.life.stage(c.id) in ("kind", "schule")]


def test_child_benefit_pays_children_from_the_treasury(full):
    e = _engine(full, 0.5)
    kids = _kids(e)
    assert kids
    before = {c.id: c.cash for c in e.citizens}
    wallets = e.wallet_sum()
    paid = e.pay_benefits(10**9)
    gained = {c.id: c.cash - before[c.id] for c in e.citizens}
    assert paid > 0 and e.wallet_sum() == wallets + paid            # genau das Ausgezahlte ist im Umlauf angekommen
    assert all(gained[c.id] > 0 for c in kids)
    each = int(full.reference_wage * full.unemployment_benefit / 3)
    assert max(gained[c.id] for c in kids) <= int(each * 0.5) + 1


def test_child_benefit_off_pays_no_children_and_is_limited_by_treasury(full):
    e = _engine(full, 0.0)
    before = {c.id: c.cash for c in _kids(e)}
    e.pay_benefits(10**9)
    assert all(c.cash == before[c.id] for c in _kids(e))
    e2 = _engine(full, 0.5)
    w = e2.wallet_sum()
    assert e2.pay_benefits(7) == 7 and e2.wallet_sum() == w + 7     # nie mehr als in der Kasse ist
    assert e2.pay_benefits(0) == 0


def test_child_benefit_config_validation(full):
    text = (ROOT / "config" / "welt-voll.toml").read_text()
    assert load_config_text(text + "\n[life]\nchild_benefit = 0.2\n").life.child_benefit == 0.2
    with pytest.raises(ConfigError):
        load_config_text(text + "\n[life]\nchild_benefit = 1.5\n")
    assert full.life.child_benefit == 0.5


def test_example_world_is_stable_for_30_days():
    spec = importlib.util.spec_from_file_location("balance", ROOT / "scripts" / "balance.py")
    bal = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bal)
    rows, problems, _ = bal.run(str(ROOT / "config" / "welt-voll.toml"), 30, 10, 1)
    assert not problems
    assert all(r["ledger"] == 0 for r in rows)
    last = rows[-1]
    assert last["stimmung"] > 50 and last["arbeitslos"] < 0.5 and last["verzweifelt"] < 20
    assert not bal.verdicts(rows, problems)


def test_firms_expand_with_credit_when_population_grows():
    """Bei mehr Einwohnern als geplant (Nachfragedruck, viele Bewerber) bauen die Firmen Kapazität aus, auf Kredit."""
    from virtualcompany.engine import attach_engine_nodes
    from virtualcompany.master.bootstrap import build_world
    from virtualcompany.master.broker import MemoryBroker

    cfg = load_config(ROOT / "config" / "welt-voll.toml")
    cfg = replace(cfg, cities=tuple(replace(c, citizens=int(c.citizens * 1.6)) for c in cfg.cities))
    broker = MemoryBroker()
    world = build_world(cfg, db_path=":memory:", broker=broker)
    attach_engine_nodes(broker, cfg, seed=1)
    world.start()
    cap0 = sum(world.production.facility_capacity(f.id) for f in cfg.firms)
    for _ in range(45 * 24):
        world.step()
    cap1 = sum(world.production.facility_capacity(f.id) for f in cfg.firms)
    loans = [ln for ln in world.bank.loans.values() if ln.purpose.startswith("Investition")]
    assert cap1 > cap0 + 4 and loans
    assert world.ledger.check_invariants() == [] and world.ledger.total_money() == 0
