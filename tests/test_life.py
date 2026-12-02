"""Haushalte und Lebenslauf: Alter, Tod, Erbe, Familie, Umzug, Vermögensübersicht."""

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from virtualcompany.city.engine import CityEngine
from virtualcompany.common.config import ConfigError, LifeConfig, load_config, parse_config
from virtualcompany.master.app import create_app
from virtualcompany.master.ledger import LedgerError, Ledger, SYSTEM_BANK
from virtualcompany.simulate import run

ROOT = Path(__file__).resolve().parents[1]
START = datetime(2027, 1, 1, 6)


def make(config, seed=7, **life):
    cfg = replace(config, life=replace(config.life, **life)) if life else config
    e = CityEngine(cfg.cities[0], cfg, seed=seed)
    e.init_wealth(cfg.cities[0].households_capital)
    return e


def check_consistent(e):
    """Strukturelle Regeln: jeder Bürger hat Person und Haushalt, Beziehungen sind gegenseitig."""
    life = e.life
    assert {c.id for c in e.citizens} == set(life.persons)
    seen = []
    for h in life.households.values():
        assert h.members, "leerer Haushalt"
        assert h.balance >= 0
        seen += h.members
        for i in h.members:
            assert life.persons[i].household == h.id
    assert sorted(seen) == sorted(life.persons)
    for p in life.persons.values():
        if p.partner is not None:
            assert life.persons[p.partner].partner == p.id
            assert life.persons[p.partner].household == p.household
    assert all(c.cash >= 0 for c in e.citizens)


def advance(e, days):
    """Tage durchlaufen; gibt (Kündigungen, Erbe an die Stadtkasse) zurück."""
    t, quits, escheat = e.life.today, [], 0
    for d in range(days):
        t += 1
        quits += e.life_day(datetime.fromordinal(t))
        escheat += e.life.take_escheat()
    return quits, escheat


# --- Konfiguration ---------------------------------------------------------------
def test_life_config_defaults(config):
    lc = config.life
    assert lc == LifeConfig() or lc.birth_chance_per_year > 0
    assert lc.retirement_age == 67 and lc.work_age == 18 and 0 < lc.mortality_base < 0.001


def test_life_config_validation():
    base = {"good": [{"id": "x", "base_price": 1}]}
    with pytest.raises(ConfigError):
        parse_config({**base, "life": {"gibtsnicht": 1}})
    with pytest.raises(ConfigError):
        parse_config({**base, "life": {"school_age": 20, "work_age": 18}})
    with pytest.raises(ConfigError):
        parse_config({**base, "life": {"birth_chance_per_year": 2}})
    assert parse_config({**base, "life": {"retirement_age": 65}}).life.retirement_age == 65
    assert parse_config(base).life == LifeConfig()


# --- Start ----------------------------------------------------------------------------
def test_bootstrap_builds_households_and_ages(config):
    e = make(config)
    check_consistent(e)
    st = e.life.stats()
    assert all(st["stages"][s] > 0 for s in ("kind", "schule", "arbeit", "rente"))
    assert st["couples"] > 5 and 1 < st["avg_household"] < 4
    kids = [p for p in e.life.persons.values() if e.life.age(p) < 18]
    assert all(p.parents for p in kids)                       # Kinder haben Eltern im Haushalt
    assert e.wallet_sum() == config.cities[0].households_capital


def test_stages_and_work(config):
    e = make(config)
    life = e.life
    for p in life.persons.values():
        a = life.age(p)
        expect = "kind" if a < 6 else "schule" if a < 18 else "arbeit" if a < 67 else "rente"
        assert life.stage(p.id) == expect
    assert not any(c.employed for c in e.citizens if life.stage(c.id) != "arbeit")
    assert e.employed() and all(life.is_worker(c.id) for c in e.unemployed())
    assert {c.id for c in e.unemployed()} .isdisjoint({c.id for c in life.retirees()})


def test_retirement_ends_job(config):
    e = make(config)
    worker = e.employed()[0]
    p = e.life.persons[worker.id]
    p.birth = e.life.today - 67 * 365 + 1                     # morgen 67
    quits, _ = advance(e, 2)
    assert worker.id in quits and not worker.employed and e.life.stage(worker.id) == "rente"
    assert worker in e.life.retirees()


# --- Tod und Erbe ---------------------------------------------------------------------
def test_deaths_happen_and_money_is_inherited(config):
    e = make(config, mortality_base=0.01, mortality_growth=0.0, partner_chance_per_year=0, birth_chance_per_year=0,
             move_chance_per_year=0, illness_per_year=0)
    total = e.wallet_sum()
    n0 = len(e.citizens)
    _, escheat = advance(e, 365)
    assert 0 < len(e.citizens) < n0 and e.life.counters["deaths"] == n0 - len(e.citizens)
    assert e.wallet_sum() + escheat == total                 # nichts verschwindet
    check_consistent(e)


def test_estate_goes_to_partner_then_children_then_city(config):
    e = make(config, mortality_base=0, infant_mortality=0, illness_per_year=0, move_chance_per_year=0)
    life = e.life
    couple = next(p for p in life.persons.values() if p.partner and life.age(p) > 25 and not life.persons[p.partner].parents)
    mate = life.persons[couple.partner]
    c, cm = e.by_id(couple.id), e.by_id(mate.id)
    c.cash, cm.cash = 5000, 1000
    life._die(couple, "Alter", [])
    assert cm.cash == 6000 and mate.partner is None

    # keine Erben: Haushalt allein, keine Verwandten -> Stadtkasse
    life2 = make(config, inheritance_tax=0.5).life
    loner = next(p for p in life2.persons.values() if p.partner is None and not p.parents
                 and len(life2.households[p.household].members) == 1)
    life2.engine.by_id(loner.id).cash = 1000
    life2.households[loner.household].balance = 500
    life2._die(loner, "Alter", [])
    assert life2.take_escheat() == 1500                       # Haushaltskonto geht mit ins Erbe, kein Erbe


def test_inheritance_tax(config):
    e = make(config, inheritance_tax=0.25, mortality_base=0)
    life = e.life
    p = next(p for p in life.persons.values() if p.partner)
    e.by_id(p.id).cash = 4000
    mate_cash = e.by_id(p.partner).cash
    life._die(p, "Alter", [])
    assert life.escheat == 1000 and e.by_id(p.partner).cash == mate_cash + 3000


def test_orphans_move_in_with_other_household(config):
    e = make(config, mortality_base=0, illness_per_year=0)
    life = e.life
    h = next(h for h in life.households.values() if any(life.age(life.persons[i]) < 18 for i in h.members)
             and len(life._adults(h)) >= 1)
    kids = [i for i in h.members if life.age(life.persons[i]) < 18]
    for a in list(life._adults(h)):
        life._die(life.persons[a], "Unfall", [])
    check_consistent(e)
    assert all(i in life.persons and life.households[life.persons[i].household].members for i in kids)
    assert all(life._adults(life.households[life.persons[i].household]) for i in kids)


# --- Familie ----------------------------------------------------------------------------
def test_births_and_children_grow_up(config):
    e = make(config, birth_chance_per_year=0.8, mortality_base=0, infant_mortality=0, illness_per_year=0,
             move_chance_per_year=0, separation_chance_per_year=0)
    n0 = len(e.citizens)
    advance(e, 365)
    assert e.life.counters["births"] > 3 and len(e.citizens) == n0 + e.life.counters["births"]
    baby = max(e.life.persons.values(), key=lambda p: p.id)
    assert e.life.age(baby) <= 1 and len(baby.parents) == 2 and baby.id in e.life.households[baby.household].members
    assert not e.life.is_worker(baby.id) and not e.by_id(baby.id).employed
    assert e.by_id(baby.id).name.split()[-1] in e.life.households[baby.household].name
    check_consistent(e)
    assert max(len([k for k in e.life._kids_of(p.id)]) for p in e.life.persons.values()) <= 4


def test_partnerships_and_separation_split_money(config):
    e = make(config, partner_chance_per_year=1.0, separation_chance_per_year=0, mortality_base=0,
             illness_per_year=0, birth_chance_per_year=0, move_chance_per_year=0)
    c0 = e.life.stats()["couples"]
    advance(e, 30)
    assert e.life.stats()["couples"] > c0
    check_consistent(e)
    # Trennung: Haushaltskonto wird geteilt
    couple = next(p for p in e.life.persons.values() if p.partner and p.id < p.partner)
    mate_id = couple.partner
    h = e.life.households[couple.household]
    h.balance = 1001
    total = e.wallet_sum()
    e.life.cfg = replace(e.life.cfg, separation_chance_per_year=1.0, partner_chance_per_year=0)
    advance(e, 1)
    assert e.wallet_sum() == total
    assert e.life.persons[couple.id].partner is None
    assert e.life.persons[couple.id].household != e.life.persons[mate_id].household
    assert e.life.counters["separations"] > 0
    check_consistent(e)


def test_young_adults_leave_home(config):
    e = make(config, mortality_base=0, illness_per_year=0, partner_chance_per_year=0, birth_chance_per_year=0,
             move_chance_per_year=0)
    life = e.life
    teen = next(p for p in life.persons.values() if 12 < life.age(p) < 19 and p.parents)
    teen.birth = life.today - 20 * 365 + 1
    h = life.households[teen.household]
    advance(e, 2)
    assert life.persons[teen.id].household != h.id and life.age(teen) >= 20
    check_consistent(e)


# --- Haushaltsgeld und Summe aller Konten ------------------------------------------------
def test_household_account_funds_children_and_sum_stays_exact(config):
    e = make(config, mortality_base=0, illness_per_year=0, partner_chance_per_year=0, birth_chance_per_year=0,
             move_chance_per_year=0)
    total = e.wallet_sum()
    for c in e.citizens:
        c.cash = 0 if e.life.age(e.life.persons[c.id]) < 18 else 50000
    e.life.households[next(iter(e.life.households))].balance = 0
    e._fix_rounding(total)
    advance(e, 3)
    assert e.life.household_total() > 0
    kids = [c for c in e.citizens if e.life.age(e.life.persons[c.id]) < 18]
    assert any(c.cash > 0 for c in kids)                      # Haushaltskonto stützt die Kinder
    assert e.wallet_sum() == total


def test_scale_wallets_keeps_household_accounts(config):
    e = make(config)
    advance(e, 5)
    hh = e.life.household_total()
    e.scale_wallets(e.wallet_sum() + 12345)
    assert e.wallet_sum() == config.cities[0].households_capital + 12345 and e.life.household_total() == hh
    e.scale_wallets(hh // 2)                                  # weniger als die Haushaltskonten allein
    assert e.wallet_sum() == hh // 2 and all(h.balance >= 0 for h in e.life.households.values())


def test_money_is_conserved_over_years(config):
    e = make(config, birth_chance_per_year=0.3, partner_chance_per_year=0.5, separation_chance_per_year=0.1, housing_capacity=0, birth_unemployment_limit=0,
             mortality_base=0.0005, inheritance_tax=0.1, move_chance_per_year=0)
    total, escheat = e.wallet_sum(), 0
    for year in range(3):
        _, esc = advance(e, 365)
        escheat += esc
        assert e.wallet_sum() + escheat == total
        check_consistent(e)
    assert e.life.counters["births"] > 10 and e.life.counters["deaths"] > 5


# --- Zustand ---------------------------------------------------------------------------------
def test_state_roundtrip_and_determinism(config):
    e = make(config, birth_chance_per_year=0.3, mortality_base=0.0005)
    advance(e, 200)
    state = json.loads(json.dumps(e.to_state()))              # muss JSON-fähig sein
    twin = CityEngine.restore(e.city, e.config, state)
    assert twin.to_state() == e.to_state()
    advance(e, 100)
    advance(twin, 100)
    assert twin.to_state() == e.to_state()
    check_consistent(twin)


# --- Zentralbank-Sicht (Ledger) ----------------------------------------------------------------
def make_ledger(e):
    led = Ledger(":memory:")
    led.ensure_account(SYSTEM_BANK, "Zentralbank", "system", allow_negative=True)
    led.ensure_account("s:haushalte", "H", "households")
    led.transfer(SYSTEM_BANK, "s:haushalte", e.wallet_sum())
    return led


def test_ledger_wealth_view(config):
    e = make(config)
    led = make_ledger(e)
    advance(e, 20)
    rows = [{**r, "id": r["id"]} for r in e.life.snapshot_rows()]
    led.sub_replace("s:haushalte", rows, e.wallet_sum())
    assert led.sub_check() == [] and led.check_invariants() == []
    assert sum(r["balance"] for r in led.sub_accounts("s:haushalte")) == led.balance("s:haushalte")
    ov = led.wealth_overview("s:haushalte", top=3)
    assert ov["total"] == led.balance("s:haushalte") and ov["households"] == len(e.life.households)
    assert ov["in_pockets"] + ov["in_household_accounts"] == ov["total"] and len(ov["richest_families"]) == 3
    fam = ov["richest_families"][0]
    fw = led.family_wealth(fam["id"])
    assert fw["total"] == fam["total"] == fw["account"] + fw["pockets"] and fw["members"]
    person = led.person_wealth(fw["members"][0]["id"])
    assert person["household"] == fam["id"]
    with pytest.raises(LedgerError):
        led.sub_replace("s:haushalte", rows, e.wallet_sum() + 1)      # Summe muss stimmen
    with pytest.raises(LedgerError):
        led.person_wealth("s:p99999")


# --- Umzug ----------------------------------------------------------------------------------------
def test_emigrate_immigrate_roundtrip(config):
    e = make(config)
    other = make(config, seed=8)
    other.life.households.clear(), other.life.persons.clear(), other.citizens.clear(), other._index.clear()
    h = next(h for h in e.life.households.values() if len(h.members) >= 2)
    h.balance = 777
    total, n0 = e.wallet_sum(), len(e.citizens)
    payload = e.life.emigrate(h.id, "stadt-x")
    json.dumps(payload)
    assert e.wallet_sum() + payload["amount"] == total and len(e.citizens) == n0 - len(payload["persons"])
    check_consistent(e)
    ids = other.life.immigrate(payload)
    assert len(ids) == len(payload["persons"]) and other.wallet_sum() == payload["amount"]
    check_consistent(other)
    partners = [p for p in other.life.persons.values() if p.partner]
    assert len(partners) == sum(1 for d in payload["persons"] if d["partner"] is not None)


def test_move_needs_a_running_pc(config, world):
    """Der Master nimmt Umzüge nur an, wenn die Zielstadt einen laufenden Stadt-PC hat."""
    from virtualcompany.common import messages as m
    from virtualcompany.master.world import NodeInfo
    cfg = world.config
    src, dst = cfg.cities[0], replace(cfg.cities[0], id="stadt-9", name="Neustadt", node="pc-9")
    world.config = replace(cfg, cities=cfg.cities + (dst,))
    world.owners[dst.id], world.owners[dst.households_account] = dst.node, dst.node
    world.ledger.ensure_account(dst.id, "N", "city")
    world.ledger.ensure_account(dst.households_account, "NH", "households")
    world.nodes[dst.node] = NodeInfo(dst.node, role="city")            # nie gemeldet: kein PC
    node = world.nodes[src.node]
    got = []
    world.broker.subscribe(m.ch_reply(dst.node), lambda _c, msg: got.append(msg))
    payload = {"from_city": src.id, "to_city": dst.id, "amount": 1000, "household": {"id": 1, "name": "F", "balance": 0},
               "persons": []}
    assert world.handle(node, m.T_MOVE, payload)["ok"] is False and not got
    import time
    world.nodes[dst.node].last_seen = time.time()
    before = world.ledger.balance(src.households_account)
    assert world.handle(node, m.T_MOVE, payload)["ok"] is True
    assert got and got[0]["type"] == m.T_MIGRANT and got[0]["data"]["city"] == dst.id
    assert world.ledger.balance(dst.households_account) == 1000
    assert world.ledger.balance(src.households_account) == before - 1000
    with pytest.raises(PermissionError):                                  # fremde Stadt
        world.handle(world.nodes[dst.node], m.T_MOVE, payload)
    assert world.ledger.check_invariants() == []


# --- Ganze Welt: Umzug, Vermögensmeldung, API ---------------------------------------------------------
@pytest.fixture(scope="module")
def life_world():
    full = load_config(ROOT / "config" / "welt-voll.toml")
    full = replace(full, life=replace(full.life, move_chance_per_year=0.9, birth_chance_per_year=0.4,
                                      mortality_base=0.0005))
    return run(full, 24 * 20, seed=2)


def test_world_money_stays_zero_with_life(life_world):
    world, _nodes, report = life_world
    assert report.problems == [] and world.ledger.check_invariants() == []
    assert world.ledger.total_money() == 0


def test_citizens_move_between_cities_through_the_master(life_world):
    world, nodes, _ = life_world
    cities = [st for n in nodes if hasattr(n, "cities") for st in n.cities.values()]
    moved_in = sum(st.engine.life.counters["moves_in"] for st in cities)
    moved_out = sum(st.engine.life.counters["moves_out"] for st in cities)
    assert moved_in > 0 and moved_in == moved_out
    assert any("ziehen von" in e["text"] for e in world.logs.since(0, limit=500))
    for st in cities:
        check_consistent(st.engine)


def test_wealth_view_matches_ledger_and_api(life_world):
    world, nodes, _ = life_world
    assert world.ledger.sub_check() == []
    client = create_app(world).test_client()
    ov = client.get("/api/wealth").get_json()
    assert ov["persons"] > 100 and ov["households"] > 30 and ov["richest_families"]
    city = world.config.cities[0]
    one = client.get(f"/api/wealth?city={city.id}&top=2").get_json()
    assert one["parent"] == city.households_account and len(one["richest_persons"]) == 2
    fam = client.get(f"/api/wealth/{ov['richest_families'][0]['id']}").get_json()
    assert fam["total"] == ov["richest_families"][0]["total"] and fam["members"]
    pid = fam["members"][0]["id"]
    assert client.get(f"/api/wealth/{pid}").get_json()["id"] == pid
    assert client.get("/api/wealth/stadt-1:h99999").status_code == 404
    assert client.get("/api/wealth?city=nirgends").status_code == 404


def test_dead_and_children_do_not_apply_for_jobs(life_world):
    _, nodes, _ = life_world
    for st in (st for n in nodes if hasattr(n, "cities") for st in n.cities.values()):
        e = st.engine
        ids = {a["id"] for a in e.applicants()}
        assert ids <= {c.id for c in e.citizens if e.life.is_worker(c.id)}


# --- Geburtenrate dämpft sich (Arbeitslosigkeit, Wohnraum) ---------------------------------------------------
def test_birth_damping_by_unemployment_and_housing(config):
    e = make(config, housing_capacity=0, birth_unemployment_limit=0.3)
    workers = [c for c in e.citizens if e.life.is_worker(c.id)]
    assert len(workers) >= 10
    for c in workers:
        c.employed = True
    assert e.life.birth_damping() == 1.0
    for c in workers[:int(len(workers) * 0.2)]:         # 20 % arbeitslos: gedämpft
        c.employed = False
    assert 0 < e.life.birth_damping() < 1
    for c in workers:
        c.employed = False                               # alle arbeitslos: keine Geburten
    assert e.life.birth_damping() == 0.0
    e2 = make(config, housing_capacity=1.0, birth_unemployment_limit=0)
    assert e2.life.birth_damping() == 0.0                # Stadt voll (Einwohner >= Wohnraum)
    e3 = make(config, housing_capacity=3.0, birth_unemployment_limit=0)
    assert e3.life.birth_damping() == 1.0
