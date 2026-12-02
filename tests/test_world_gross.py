"""Große Welt (config/welt-gross.toml): Konfiguration, Lieferketten, Ereignisse, Stadt-Persönlichkeiten, 30-Tage-Lauf."""

from __future__ import annotations

import math
import random
from datetime import datetime
from pathlib import Path

import pytest

from virtualcompany.city import flavor
from virtualcompany.city.engine import CityEngine
from virtualcompany.city.social import SocialEngine
from virtualcompany.common import persona as pers
from virtualcompany.common.config import load_config
from virtualcompany.master import central_events as ce
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker
from virtualcompany.master.catalog import Catalog
from virtualcompany.master.central import CENTRAL_SPECS
from virtualcompany.simulate import run

ROOT = Path(__file__).resolve().parents[1]
GOODS_PER_DAY_HOURS = {"hunger": 20.5, "freizeit": 20.5}      # nachts steigt der Pegel nur halb so schnell


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "welt-gross.toml")


@pytest.fixture(scope="module")
def catalog(cfg):
    return Catalog(cfg)


# --- Konfiguration ------------------------------------------------------------------------------------------
def test_config_is_valid_and_big(cfg):
    assert len(cfg.cities) == 4
    assert 12 <= len(cfg.firms) <= 14
    assert len({f.node for f in cfg.firms}) == len(cfg.firms)           # jede Firma ein eigener Client-PC
    assert {t for c in cfg.cities for t in c.tags} == {"hauptstadt", "hafen", "berg", "land"}
    names = [c.name for c in cfg.cities]
    assert len(set(names)) == 4 and "Lindenfeld" not in names
    sizes = sorted(c.citizens for c in cfg.cities)
    assert sizes[0] < sizes[-1] and sum(sizes) >= 300                    # unterschiedliche Größen
    for f in cfg.firms:
        assert f.recipes and f.start_capital > 0 and f.labor_per_tick > 0
    # jedes Rezept gehört mindestens einer Firma, jede Firma hat ein anderes Aufgabenfeld
    used = {r for f in cfg.firms for r in f.recipes}
    assert used == set(cfg.recipes)


def test_world_covers_the_chains(cfg):
    products = {r.product for r in cfg.recipes.values()}
    for part in ("getreide", "mehl", "brot", "wurst", "strom", "tshirt", "brennholz", "ziegel", "besteck",
                 "kinokarte", "zeitung", "pommes", "chemikalien"):
        assert part in products, part
    assert len(cfg.needs) >= 8
    for g in cfg.goods.values():
        if g.need:
            assert g.need in cfg.needs


def test_goods_and_recipes_follow_the_catalog(cfg, catalog):
    for gid, g in cfg.goods.items():
        m = catalog.get(gid)
        assert m is not None, f"{gid} fehlt im Materialkatalog"
        lo, hi = catalog.price_band(gid)
        assert lo <= g.base_price <= hi, f"{gid}: Preis außerhalb des Katalog-Preisbands"
    for r in cfg.recipes.values():
        assert set(r.inputs) == set(catalog.get(r.product).inputs), f"{r.id}: andere Vorprodukte als im Katalog"


# --- Lieferketten ----------------------------------------------------------------------------------------------
def _producer(cfg):
    return {r.product: r for r in cfg.recipes.values()}


def test_every_input_has_a_producer_and_no_cycles(cfg):
    prod = _producer(cfg)
    assert len(prod) == len(cfg.recipes), "ein Produkt wird von zwei Rezepten hergestellt"
    for r in cfg.recipes.values():
        for g in r.inputs:
            assert g in prod, f"{r.id}: Vorprodukt {g} wird in der Welt nicht hergestellt"
    state: dict[str, int] = {}

    def visit(g: str, path: tuple[str, ...]) -> None:
        assert state.get(g) != 1, f"Zyklus: {' -> '.join(path + (g,))}"
        if state.get(g) == 2:
            return
        state[g] = 1
        for i in prod[g].inputs:
            visit(i, path + (g,))
        state[g] = 2

    for g in prod:
        visit(g, ())


def test_no_loss_making_recipe(cfg):
    for r in cfg.recipes.values():
        value = r.output * cfg.goods[r.product].base_price
        cost = sum(q * cfg.goods[g].base_price for g, q in r.inputs.items())
        assert value > cost, f"{r.id}: Ausstoß ist weniger wert als die Zutaten"
        assert r.labor * cfg.reference_wage <= value - cost, f"{r.id}: Löhne übersteigen die Wertschöpfung"


def _depth(cfg, g: str) -> int:
    r = _producer(cfg)[g]
    return 0 if not r.inputs else 1 + max(_depth(cfg, i) for i in r.inputs)


def test_value_chains_have_intermediate_products(cfg):
    need_goods = [g.id for g in cfg.goods.values() if g.need]
    deep = [g for g in need_goods if _depth(cfg, g) >= 2]
    assert len(need_goods) >= 8 and len(deep) >= 6
    assert _depth(cfg, "brot") == 2                                       # Getreide -> Mehl -> Brot
    assert _depth(cfg, "zeitung") >= 3                                    # Holz/Erdöl -> Papier/Farbe -> Zeitung
    # Handel zwischen Firmen: Vorprodukte kommen überwiegend von anderen Firmen
    owner = {r: f.id for f in cfg.firms for r in f.recipes}
    cross = sum(1 for r in cfg.recipes.values() for g in r.inputs if owner[r.id] != owner[_producer(cfg)[g].id])
    assert cross >= 10


def _required_labor_per_tick(cfg) -> dict[str, float]:
    """Arbeit pro Tick, die jede Firma für die Endnachfrage der Bürger braucht (Zutaten eingerechnet)."""
    citizens = sum(c.citizens for c in cfg.cities)
    prod = _producer(cfg)
    total: dict[str, float] = {}
    for g in cfg.goods.values():
        if g.need:
            n = cfg.needs[g.need]
            hours = GOODS_PER_DAY_HOURS.get(g.need, 24.0)
            total[g.id] = total.get(g.id, 0.0) + citizens * n.rise_per_hour * hours / n.relief_per_unit

    def order(g: str, seen: list[str]) -> None:
        if g in seen:
            return
        for i in prod[g].inputs:
            order(i, seen)
        seen.append(g)

    seq: list[str] = []
    for g in prod:
        order(g, seq)
    for g in reversed(seq):                                               # Endprodukte zuerst, dann ihre Zutaten
        runs = total.get(g, 0.0) / prod[g].output
        for i, q in prod[g].inputs.items():
            total[i] = total.get(i, 0.0) + runs * q
    owner = {r: f.id for f in cfg.firms for r in f.recipes}
    need: dict[str, float] = {}
    for g, r in prod.items():
        need[owner[r.id]] = need.get(owner[r.id], 0.0) + total.get(g, 0.0) / r.output * r.labor / 24
    return need


def test_workers_and_capacity_suffice(cfg):
    need = _required_labor_per_tick(cfg)
    for f in cfg.firms:
        assert f.labor_per_tick >= math.floor(need[f.id]), f"{f.name}: Kapazität reicht nicht für die Nachfrage"
    citizens = sum(c.citizens for c in cfg.cities)
    workers = sum(f.labor_per_tick for f in cfg.firms) * cfg.workers_per_labor
    assert workers <= 0.75 * citizens, "mehr Arbeitsplätze als Menschen im Arbeitsalter"
    assert sum(math.ceil(v) for v in need.values()) * cfg.workers_per_labor >= 0.2 * citizens  # und keine reine Leerlauf-Welt


# --- Start und 30-Tage-Lauf -------------------------------------------------------------------------------------
def test_master_starts_and_runs_30_days_stable(cfg):
    world, nodes, rep = run(cfg, 30 * 24, seed=1)
    try:
        assert rep.problems == []
        assert world.ledger.check_invariants() == []
        snap = world.snapshot()
        assert snap["money"]["total"] == 0                                # Ledger-Summe 0
        assert len(rep.days) == 30
        last = rep.days[-1]
        assert last["stimmung"] > 40 and 0.2 < last["beschäftigung"] <= 1.0
        for g, p in last["preise"].items():                               # keine Preisexplosion
            assert 0.2 * cfg.goods[g].base_price <= p <= 5 * cfg.goods[g].base_price, g
        assert all(not f.get("vacant") for f in snap["firms"])            # keine Insolvenz in 30 Tagen
        central = world.central.snapshot(world.tick)
        assert central["enabled"] and len(central["firms"]) == 10
    finally:
        world.ledger.close()


# --- Ereignisse -------------------------------------------------------------------------------------------------
def test_event_catalog_size_and_content():
    assert len(ce.SPECS) >= 30
    names = {s.id: s.name for s in CENTRAL_SPECS}
    senders = {s.firm for s in ce.SPECS.values()}
    assert senders <= set(names) and {"tageshau", "antenne", "o3", "bahn", "sicher"} <= senders
    assert any(s.regional for s in ce.SPECS.values()) and any(not s.regional for s in ce.SPECS.values())
    assert sum(s.regional for s in ce.SPECS.values()) >= 10
    assert any(s.seasons or s.months for s in ce.SPECS.values())
    for s in ce.SPECS.values():
        assert s.weight > 0 and s.duration > 0 and len(s.texts) >= 2
        for text in s.texts:
            assert "{firma}" in text, f"{s.kind}: Absender fehlt im Text"
            if s.regional:
                assert "{stadt}" in text or "{stadt}" in s.title
            title, body = ce.render(s, names[s.firm], "Teststadt")
            assert names[s.firm] in body and "{" not in title + body
        assert set(s.params) <= {"factor", "factors", "needs", "mood", "payout"}
        assert s.params.get("mood", 0) != 0 or s.params.get("factor", 1.0) != 1.0 or s.params.get("needs")


def test_event_texts_are_german_and_varied():
    texts = {t for s in ce.SPECS.values() for t in s.texts}
    assert len(texts) >= 90
    umlauts = sum(1 for t in texts if any(ch in t for ch in "äöüß"))
    assert umlauts >= 15


def test_seasonal_weighting():
    summer, winter = datetime(2027, 7, 10), datetime(2027, 1, 10)
    heat, cold = ce.SPECS["hitzewelle"], ce.SPECS["kaeltewelle_winter"]
    assert heat.season_weight(summer) > 10 * heat.season_weight(winter)
    assert cold.season_weight(winter) > 10 * cold.season_weight(summer)
    xmas = ce.SPECS["weihnachtsmarkt"]
    assert xmas.season_weight(datetime(2027, 12, 5)) > 10 * xmas.season_weight(datetime(2027, 5, 5))
    rng = random.Random(7)
    cities = ["stadt-1"]
    picks = [ce.pick_event(rng, summer, cities, {}).kind for _ in range(600)]
    assert picks.count("kaeltewelle_winter") + picks.count("weihnachtsmarkt") <= 5
    picks_w = [ce.pick_event(rng, winter, cities, {}).kind for _ in range(600)]
    assert picks_w.count("hitzewelle") <= 5 and picks_w.count("kaeltewelle_winter") > 5


def test_regional_events_prefer_matching_cities(cfg):
    tags = {c.id: tuple(c.tags) for c in cfg.cities}
    ids = [c.id for c in cfg.cities]
    hafen = next(c.id for c in cfg.cities if "hafen" in c.tags)
    rng = random.Random(3)
    hits = sum(ce.pick_event(rng, datetime(2027, 11, 1), ids, {}, tags=tags, kind="sturmflut").city == hafen
               for _ in range(300))
    assert hits > 150                                                     # klar bevorzugt, aber nicht ausschließlich
    p = ce.pick_event(rng, None, ids, {"tageshau": "Tageshau"}, {c.id: c.name for c in cfg.cities}, tags, kind="lawine")
    assert p.city in ids and cfg.cities[ids.index(p.city)].name in p.text
    assert p.params()["city"] == p.city and p.params()["source"] == "tageshau"
    assert "city" not in ce.pick_event(rng, None, ids, {}, kind="streik").params()
    assert all(not ce.SPECS[ce.pick_event(rng, None, [], {}).kind].regional for _ in range(50))   # ohne Städte nie regional


def test_regional_event_affects_only_its_city(cfg):
    world = build_world(cfg, db_path=":memory:", broker=MemoryBroker())
    try:
        seen = []
        world.broker.subscribe("world.event", lambda ch, msg: seen.append(msg))
        first, second = cfg.cities[0], cfg.cities[1]
        ev = world.trigger_event("unwetter", {"city": first.id, "title": "Unwetter über Hohenburg", "text": "Test"})
        assert ev["title"] == "Unwetter über Hohenburg" and ev["params"]["city"] == first.id
        goods = list(cfg.goods)
        assert set(world.events.demand_factors(world.tick, goods).values()) == {1.0}          # global unverändert
        assert all(f < 1 for f in world.events.demand_factors(world.tick, goods, first.id).values())
        assert set(world.events.demand_factors(world.tick, goods, second.id).values()) == {1.0}
        payload = world._tick_payload(world.tick)
        assert set(payload["demand_by_city"]) == {first.id} and payload["mood_by_city"][first.id] < 0
        assert payload["mood"] == world.events.mood(world.tick) < 0       # Weltstimmung: regional zur Hälfte
        assert world.events.mood(world.tick, first.id) < world.events.mood(world.tick) < 0
        assert seen and seen[0]["data"]["event"]["params"]["city"] == first.id
    finally:
        world.ledger.close()


def test_branch_effects_use_needs(cfg):
    world = build_world(cfg, db_path=":memory:", broker=MemoryBroker())
    try:
        world.trigger_event("volksfest", {"city": cfg.cities[0].id})
        f = world.events.demand_factors(world.tick, list(cfg.goods), cfg.cities[0].id)
        assert f["kinokarte"] > 1 and f["pommes"] > 1 and f["wurst"] > 1
        assert f["brot"] == 1.0 and f["strom"] == 1.0
    finally:
        world.ledger.close()


def test_central_fires_regional_events_with_sender_and_city_payout(cfg):
    world = build_world(cfg, db_path=":memory:", broker=MemoryBroker())
    try:
        c = world.central
        assert c.city_names[cfg.cities[0].id] == "Hohenburg" and c.city_tags[cfg.cities[1].id] == ("hafen",)
        c.sim_time = lambda tick: datetime(2027, 3, 20)
        hh = {x.id: world.ledger.balance(x.households_account) for x in cfg.cities}
        ev = c.fire(world.tick, "hochwasser")
        city = ev["params"]["city"]
        assert city in hh and cfg.cities[[x.id for x in cfg.cities].index(city)].name in ev["description"]
        assert "Versicherung Sicher-ist-Sicher" in ev["description"]
        gained = {x.id: world.ledger.balance(x.households_account) - hh[x.id] for x in cfg.cities}
        assert gained[city] == 80_000 and sum(gained.values()) == 80_000   # nur die betroffene Stadt bekommt das Geld
        assert world.ledger.check_invariants() == []
        assert c.snapshot(world.tick)["log"][0]["city"] == city
        for _ in range(60):                                                # zufällige Ereignisse: alle laufen durch
            c.fire(world.tick)
        assert world.ledger.check_invariants() == []
    finally:
        world.ledger.close()


# --- Stadt-Persönlichkeiten ---------------------------------------------------------------------------------------
def test_name_lists_and_regional_names():
    assert len(set(pers.FIRST_NAMES)) >= 100 and len(set(pers.LAST_NAMES)) >= 100
    assert all(len(v) >= 10 for v in pers.REGIONAL_LAST_NAMES.values())
    rng = random.Random(1)
    seen = {pers.pick_last_name(rng, ("berg",)) for _ in range(400)}
    assert seen & set(pers.REGIONAL_LAST_NAMES["berg"])
    assert not {pers.pick_last_name(rng, ()) for _ in range(400)} & set(pers.REGIONAL_LAST_NAMES["berg"]) - set(pers.LAST_NAMES)


def test_cities_get_their_own_names_streets_and_jobs(cfg):
    engines = {c.name: CityEngine(c, cfg, seed=5) for c in cfg.cities}
    mountain = {e.citizens[i].name.split()[-1] for e in [engines["Silberstein"]] for i in range(len(e.citizens))}
    assert mountain & set(pers.REGIONAL_LAST_NAMES["berg"])
    st, qu = pers.home_of("stadt-2", 4, ("hafen",))
    assert st.split()[0] in " ".join(pers.STREETS["hafen"]) and qu in pers.QUARTERS["hafen"]
    assert pers.home_of("stadt-2", 4, ("hafen",)) == (st, qu)             # stabil
    assert pers.occupation_of("x", 1, ["brot"]) in pers.OCCUPATIONS["brot"]
    assert pers.occupation_of("x", 1, ["unbekannt"]) in pers.DEFAULT_OCCUPATIONS
    eng = engines["Hohenburg"]
    worker = next(c for c in eng.citizens if True)
    worker.employed, worker.employer = True, "firma-3"
    p = eng.persona(worker, datetime(2027, 1, 5, 12), "Hohenburg")
    assert any("Viertel" in f for f in p.facts) and "wohne" in p.topics["wohnen"] and "Spaß" in p.topics["hobby"]
    assert "Bäcker" in p.topics["arbeit"] or any(b in p.topics["arbeit"] for b in pers.OCCUPATIONS["brot"])
    assert pers.rule_answer(p, "In welchem Viertel wohnst du?").startswith("Ich wohne")


def test_conversation_templates_are_many_and_well_formed():
    new = (len(flavor.SMALLTALK_ANY) + sum(map(len, flavor.SMALLTALK_SEASON.values()))
           + sum(map(len, flavor.SMALLTALK_CHARACTER.values())) + len(flavor.GOSSIP)
           + sum(map(len, flavor.PRIVATE.values())) + len(flavor.QUARREL_REASONS))
    assert new >= 40 + 12
    variables = {"a": "Anna", "b": "Ben", "stadt": "Hohenburg", "strasse": "Kaiserallee 3", "viertel": "Altstadt",
                 "strasse_b": "Fischerweg 9", "viertel_b": "Hafenviertel"}
    pools = [flavor.SMALLTALK_ANY, flavor.GOSSIP, flavor.QUARREL_REASONS,
             *flavor.SMALLTALK_SEASON.values(), *flavor.SMALLTALK_CHARACTER.values(), *flavor.PRIVATE.values()]
    for pool in pools:
        for t in pool:
            out = t.format(**variables)
            assert "{" not in out
    assert set(flavor.SMALLTALK_SEASON) == {"winter", "fruehling", "sommer", "herbst"}
    assert set(flavor.SMALLTALK_CHARACTER) >= {"hauptstadt", "hafen", "berg", "land", "generic"}


def test_social_uses_streets_and_character():
    class P:
        def __init__(self, i):
            self.id, self.name, self.employed, self.employer = i, f"Bürger{i} Familie{i % 5}", False, ""
            self.needs = {"freizeit": 50.0}

    people = [P(i + 1) for i in range(30)]
    eng = SocialEngine("stadt-3", "Silberstein", seed=2, tags=("berg",))
    texts = set()
    for t in range(1200):
        now = datetime(2027, 1, 4, 12) if t < 600 else datetime(2027, 7, 4, 12)
        eng.step(t, now, people, {})
    for p in people:
        texts |= {e["text"] for e in eng.ps(p.id).log}
    assert any(x in " ".join(texts) for x in pers.STREETS["berg"]) or any(q in " ".join(texts) for q in pers.QUARTERS["berg"])
    assert all("{" not in t for t in texts)
    assert len(texts) > 30                                                # echte Vielfalt
    assert eng._season() == "sommer"
