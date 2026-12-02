"""Rückfluss der Zentralfirmen: Löhne und Ausschüttung an die Städte, Geld bleibt im Kreislauf."""

from __future__ import annotations


def _real_plus_central(world):
    led = world.ledger
    real = sum(led.balance(f.id) for f in world.config.firms)
    real += sum(led.balance(c.id) + led.balance(c.households_account) for c in world.config.cities)
    return real + sum(a["balance"] for a in led.accounts() if a["kind"] == "central")


def test_central_money_flows_back_and_stays_in_circulation_over_120_days(world):
    start = _real_plus_central(world)
    houses = [c.households_account for c in world.config.cities]
    hh0 = sum(world.ledger.balance(h) for h in houses)
    for _ in range(120 * 24):
        world.step()
    flows = world.central.snapshot(world.tick)["flows"]
    assert flows["fees_created"] == 0 and flows["wages"] > 0 and flows["fees_from_cities"] > 0
    assert world.ledger.check_invariants() == [] and world.ledger.total_money() == 0
    # Realgeld + Zentralkonten bleiben im Kreislauf: es entsteht nichts und es geht nichts verloren
    assert abs(_real_plus_central(world) - start) <= 0.02 * start
    assert sum(world.ledger.balance(h) for h in houses) > hh0       # die Haushalte haben Löhne und Boni bekommen
    assert world.ledger.balance("system:staat") == 0


def test_central_wages_are_one_bulk_transfer_per_city(world):
    for _ in range(25):
        world.step()
    rows = world.ledger.query("SELECT dst, COUNT(*) AS n FROM transactions WHERE kind = 'central_wage' "
                              "AND src = 'central:o3' GROUP BY dst")
    assert {r["dst"] for r in rows} == {c.households_account for c in world.config.cities}
    assert all(r["n"] == 1 for r in rows)          # eine Sammelüberweisung je Stadt, nicht je Bürger


def test_central_dividend_only_above_reserve(world):
    c = world.central
    c.dividend_share = 0.0
    c._daily(24)
    assert c.flows["dividends"] == 0
    c.dividend_share = 0.5
    c.reserve_days = 10**6                         # Reserve unerreichbar hoch: keine Ausschüttung
    c._daily(48)
    assert c.flows["dividends"] == 0
    c.reserve_days = 0.0
    c._daily(72)
    assert c.flows["dividends"] > 0 and world.ledger.check_invariants() == []


def test_central_fee_source_state_creates_money_like_before(world):
    c = world.central
    c.fee_source = "state"
    c._daily(24)
    assert c.flows["fees_created"] > 0 and world.ledger.balance("system:staat") < 0
