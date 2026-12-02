from datetime import datetime

import pytest

from virtualcompany.city.engine import CityEngine


@pytest.fixture
def engine(config):
    e = CityEngine(config.cities[0], config, seed=7)
    e.init_wealth(config.cities[0].households_capital)
    return e


NOON = datetime(2027, 1, 1, 12)
NIGHT = datetime(2027, 1, 1, 2)
PRICES = {"brot": 250, "strom": 30, "kleidung": 2500, "kinokarte": 900}


def test_wealth_distributed_exactly(engine, config):
    assert engine.wallet_sum() == config.cities[0].households_capital
    assert all(c.cash >= 0 for c in engine.citizens)
    assert len({c.cash for c in engine.citizens}) > 50      # nicht alle gleich


def test_citizens_differ(engine):
    assert len({c.thrift for c in engine.citizens}) > 20
    assert len({c.name for c in engine.citizens}) > 20


def test_needs_rise_and_are_capped(engine):
    for _ in range(100):
        engine.tick_needs(NOON)
    assert all(0 <= v <= 100 for c in engine.citizens for v in c.needs.values())
    assert max(c.needs["hunger"] for c in engine.citizens) == 100


def test_nobody_shops_at_night(engine):
    for _ in range(10):
        engine.tick_needs(NOON)
    assert engine.plan(PRICES, {}, NIGHT, 10**9) == []
    assert engine.plan(PRICES, {}, NOON, 10**9) != []


def test_hungry_citizens_bid_for_bread_within_budget(engine):
    for _ in range(10):
        engine.tick_needs(NOON)
    batches = engine.plan(PRICES, {}, NOON, 10**9)
    bread = [b for b in batches if b.good == "brot"]
    assert bread
    for b in bread:
        for d in b.demands:
            assert d.qty * d.limit <= d.citizen.cash          # kein Bürger bietet mehr, als er hat
            assert b.limit <= d.limit                         # Gruppenlimit = niedrigstes Limit


def test_plan_respects_household_funds(engine):
    for _ in range(10):
        engine.tick_needs(NOON)
    free = 20_000
    batches = engine.plan(PRICES, {}, NOON, free)
    assert sum(b.qty * b.limit for b in batches) <= free


def test_fill_moves_goods_and_money_to_citizens(engine):
    for _ in range(10):
        engine.tick_needs(NOON)
    batch = next(b for b in engine.plan(PRICES, {}, NOON, 10**9) if b.good == "brot")
    before = engine.wallet_sum()
    got = engine.apply_fill(batch, batch.qty, 200)
    assert got == batch.qty
    assert engine.wallet_sum() == before - got * 200
    assert sum(c.stock.get("brot", 0) for c in engine.citizens) == got


def test_consume_relieves_needs(engine):
    c = engine.citizens[0]
    c.needs["hunger"] = 80.0
    c.stock["brot"] = 3
    used = engine.consume()
    assert used.get("brot", 0) >= 1
    assert c.needs["hunger"] < 80.0
    assert c.stock["brot"] < 3


def test_crisis_makes_citizens_buy_less(engine):
    for _ in range(14):
        engine.tick_needs(NOON)
    normal = sum(b.qty for b in engine.plan(PRICES, {}, NOON, 10**9))
    crisis = sum(b.qty for b in engine.plan(PRICES, {g: 0.6 for g in PRICES}, NOON, 10**9))
    boom = sum(b.qty for b in engine.plan(PRICES, {g: 1.4 for g in PRICES}, NOON, 10**9))
    assert crisis < normal <= boom


def test_wages_are_taxed_and_paid_to_the_employed(engine, config):
    before = engine.wallet_sum()
    tax, net = engine.distribute_wages(10_000)
    assert tax == int(10_000 * config.income_tax)
    assert net == 10_000 - tax
    assert engine.wallet_sum() == before + net
    assert 0 < len(engine.employed()) <= len(engine.citizens)


def test_jobs_follow_wage_income(config):
    e = CityEngine(config.cities[0], config, seed=1)
    e.init_wealth(1000)
    for _ in range(200):
        e.distribute_wages(config.reference_wage * 5)       # nur 5 Arbeitseinheiten
    low = len(e.employed())
    for _ in range(200):
        e.distribute_wages(config.reference_wage * 20)
    assert len(e.employed()) > low


def test_unemployed_get_benefit_limited_by_treasury(engine):
    engine.distribute_wages(0)
    assert engine.unemployed()
    paid = engine.pay_benefits(10**9)
    assert paid > 0
    assert engine.pay_benefits(0) == 0
    assert engine.pay_benefits(100) <= 100


def test_goods_reconcile_never_exceed_household_stock(engine):
    engine.citizens[0].stock["brot"] = 5
    engine.citizens[1].stock["brot"] = 5
    engine.reconcile_goods({"brot": 6})
    assert sum(c.stock.get("brot", 0) for c in engine.citizens) == 6


def test_scale_wallets_matches_account(engine):
    engine.scale_wallets(1_000_000)
    assert engine.wallet_sum() == 1_000_000


def test_stats_shape(engine):
    s = engine.stats()
    assert s["citizens"] == 100 and 0 <= s["mood"] <= 100 and set(s["needs"]) == {"hunger", "energie", "kleidung", "freizeit"}
