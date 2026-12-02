import pytest

from virtualcompany.firm.planner import Planner, SalesTracker


@pytest.fixture
def planner(config):
    return Planner(config)


def prices(config):
    return {g: x.base_price for g, x in config.goods.items()}


def test_final_goods(planner):
    assert planner.final_goods(["getreide_anbau", "mehl_mahlen", "brot_backen"]) == ["brot"]
    assert planner.final_goods(["getreide_anbau", "mehl_mahlen"]) == ["mehl"]


def test_plans_full_chain_when_labor_allows(planner, config):
    plan = planner.plan({}, 20, ["getreide_anbau", "mehl_mahlen", "brot_backen"], prices(config),
                        SalesTracker(), tick=1, wage=250)
    assert [r for r, _ in plan.production] == ["getreide_anbau", "mehl_mahlen", "brot_backen"]
    assert plan.labor_planned <= 20 and plan.buy == {}


def test_buys_what_it_cannot_make(planner, config):
    plan = planner.plan({}, 10, ["brot_backen"], prices(config), SalesTracker(), 1, 250)
    assert plan.buy == {"mehl": 8} and plan.production == []
    plan = planner.plan({"mehl": 8}, 10, ["brot_backen"], prices(config), SalesTracker(), 1, 250)
    assert plan.production == [("brot_backen", 1)]


def test_partial_chain_when_labor_is_short(planner, config):
    # Mehl braucht 12 Arbeit (Getreide 8 + Mahlen 4), verfügbar sind 10: erst Getreide, dann Mehl
    cfg_prices = prices(config)
    plan = planner.plan({}, 2, ["getreide_anbau", "mehl_mahlen"], cfg_prices, SalesTracker(), 1, 250)
    assert plan.production == [("getreide_anbau", 1)]
    plan = planner.plan({"getreide": 20}, 1, ["getreide_anbau", "mehl_mahlen"], cfg_prices, SalesTracker(), 1, 250)
    assert plan.production == [("mehl_mahlen", 1)]


def test_stock_target_follows_sales(planner, config):
    sales = SalesTracker()
    for t in range(1, 49):
        sales.record("brot", 40, t)
    plan = planner.plan({"mehl": 1000}, 1000, ["brot_backen"], prices(config), sales, 48, 250)
    runs = sum(n for _, n in plan.production)
    assert runs * 20 >= 40 * 24            # mindestens ein Tag Nachfrage auf Lager


def test_no_production_when_stock_is_full(planner, config):
    plan = planner.plan({"brot": 10_000, "mehl": 100}, 10, ["brot_backen"], prices(config), SalesTracker(), 5, 250)
    assert plan.production == []


def test_unprofitable_recipe_is_skipped(planner, config):
    p = prices(config)
    p["brot"] = 1
    plan = planner.plan({"mehl": 100}, 10, ["brot_backen"], p, SalesTracker(), 5, 250)
    assert plan.production == [] and any("lohnt sich" in n for n in plan.notes)


def test_unit_cost(planner, config):
    # 1 Durchlauf Brot: 8 Mehl à 90 + 2 Arbeit à 250 = 1220 für 20 Brot
    assert planner.unit_cost("brot", ["brot_backen"], prices(config), 250) == pytest.approx(61.0)


def test_reserve_keeps_inputs_for_own_recipes(planner):
    assert planner.reserve("getreide", ["getreide_anbau", "mehl_mahlen"], 6) == 12 * 6
    assert planner.reserve("mehl", ["getreide_anbau", "mehl_mahlen"], 6) == 0


def test_sales_rate_window(config):
    s = SalesTracker()
    s.record("brot", 100, 1)
    assert s.rate("brot", 10) == pytest.approx(10.0)
    assert s.rate("brot", 500) == 0.0
