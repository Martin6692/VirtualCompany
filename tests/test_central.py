from __future__ import annotations

from virtualcompany.master.central import CENTRAL_SPECS, Central, RuleChef, account_id


def test_central_accounts_and_invariant(world):
    assert world.central is not None
    for s in CENTRAL_SPECS:
        assert world.ledger.has_account(account_id(s.id))
    assert world.ledger.check_invariants() == []


def test_daily_fee_and_no_event_before_interval(world):
    c = world.central
    before = world.ledger.balance(account_id("o3"))
    for _ in range(24):
        world.step()
    assert world.ledger.balance(account_id("o3")) != before
    assert not world.events.history          # 40 echte Minuten sind nicht vergangen
    assert world.ledger.check_invariants() == []
    assert c.snapshot(world.tick)["firms"][0]["revenue"] > 0


def test_event_interval_with_fake_clock(world):
    now = [0.0]
    c = Central(world.ledger, world.events, [], {}, event_minutes=40, seed=1, clock=lambda: now[0],
                trigger=lambda kind: world.trigger_event(kind))
    c.setup()
    assert c.step(1) is None                  # Takt startet
    now[0] = 39 * 60
    assert c.step(2) is None
    now[0] = 41 * 60
    ev = c.step(3)
    assert ev and ev["kind"] in world.events.types
    assert world.events.history
    assert c.step(4) is None                  # neuer Takt


def test_disabled(world):
    c = Central(world.ledger, world.events, [], {}, enabled=False, event_minutes=0.001, clock=lambda: 1e9)
    assert c.step(1) is None and c.step(24) is None


def test_event_effects_mood_demand_and_broadcast(world):
    seen = []
    world.broker.subscribe("world.event", lambda ch, msg: seen.append(msg))
    ev = world.central.fire(world.tick, "stromausfall")
    assert ev["kind"] == "stromausfall"
    assert world.events.mood(world.tick) < 0
    assert all(f < 1 for f in world.events.demand_factors(world.tick, list(world.config.goods)).values())
    assert world._tick_payload(world.tick)["mood"] < 0
    assert seen and seen[0]["data"]["action"] == "started"


def test_payout_moves_real_money(world):
    city = world.config.cities[0]
    hh = city.households_account
    before = world.ledger.balance(hh)
    world.central.fire(world.tick, "versicherungsfall")
    assert world.ledger.balance(hh) == before + 50_000
    assert world.ledger.check_invariants() == []


def test_llm_fallback_and_use():
    spec = CENTRAL_SPECS[0]
    def broken(_p):
        raise RuntimeError("kein Modell")
    chef = RuleChef(spec, broken)
    assert chef.announce("T", "Beschreibung") == "Beschreibung"
    assert chef.decide_fee(spec.fee, spec.capital) == spec.fee
    assert RuleChef(spec, lambda p: "Netz weg!").announce("T", "d") == "Netz weg!"
    assert RuleChef(spec, lambda p: "99999999").decide_fee(spec.fee, 0) == spec.fee * 2


def test_api_central(world):
    from virtualcompany.master.app import create_app
    client = create_app(world).test_client()
    data = client.get("/api/central").get_json()
    assert data["enabled"] and len(data["firms"]) == 10
