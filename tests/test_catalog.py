"""Materialkatalog, Patente, Wettbewerb."""

from pathlib import Path

import pytest

from virtualcompany.common import messages as m
from virtualcompany.common.config import load_config
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.catalog import Catalog, load_materials
from virtualcompany.master.ledger import SYSTEM_STATE
from virtualcompany.master.production import ProductionError

ROOT = Path(__file__).resolve().parents[1]


def send(broker, sender, typ, data):
    broker.publish(m.CH_INBOX, m.make_message(typ, sender, data))


def collect(broker, node):
    box = []
    broker.subscribe(m.ch_reply(node), lambda ch, msg: box.append(msg))
    return box


@pytest.fixture
def full(broker, tmp_path):
    cfg = load_config(ROOT / "config" / "welt-voll.toml")
    w = build_world(cfg, db_path=str(tmp_path / "voll.sqlite"), broker=broker)
    yield w
    w.ledger.close()


def idea(broker, world, firm, **kw):
    box = collect(broker, firm.node)
    send(broker, firm.node, m.T_IDEA, {"account": firm.id, "title": kw.pop("title", "Idee"), **kw})
    return next(x for x in reversed(box) if x["type"] == m.T_RESULT)["data"]


# --- Katalog ---------------------------------------------------------------------
def test_catalog_is_big_and_consistent():
    mats = load_materials()
    assert len(mats) >= 150
    assert len({mat.category for mat in mats.values()}) >= 12
    for mat in mats.values():
        assert mat.price > 0 and mat.unit
        for k in mat.inputs:
            assert k in mats, f"{mat.id}: Vorprodukt {k} fehlt"
    state: dict[str, int] = {}

    def visit(i):
        assert state.get(i) != 1, f"Zyklus bei {i}"
        if state.get(i) == 2:
            return
        state[i] = 1
        for k in mats[i].inputs:
            visit(k)
        state[i] = 2
    for i in mats:
        visit(i)


def test_reference_recipes_are_not_loss_making():
    mats = load_materials()
    for mat in mats.values():
        cost = sum(mats[k].price * q for k, q in mat.inputs.items())
        assert cost <= mat.price * mat.output, mat.id


def test_config_goods_are_in_catalog_and_win(config):
    cat = Catalog(config)
    for g in config.goods.values():
        assert cat.get(g.id).price == g.base_price
    assert cat.get("auto") is not None and not cat.is_active("auto")
    assert cat.search("stahl") and cat.search(category="Energie")


def test_price_band(config):
    cat = Catalog(config)
    lo, hi = cat.price_band("brot")
    assert lo < 250 < hi
    assert cat.in_band("brot", 300) and not cat.in_band("brot", 10_000)
    assert cat.deviation("brot", 275) == pytest.approx(0.1)
    # Rohwaren schwanken stärker als Dienstleistungen
    assert cat.price_band("strom")[1] / 30 > cat.price_band("reparatur")[1] / 3500


def test_new_product_from_catalog_activates_material(full, broker):
    firm = full.config.firms[0]
    assert "kartoffeln" not in full.config.goods
    res = idea(broker, full, firm, kind="new_product", material="kartoffeln")
    assert res["accepted"], res
    assert "kartoffeln" in full.config.goods and "kartoffeln" in full.market.prices()
    rid = res["effect"]["recipe"]
    assert rid in full.production.allowed(firm.id)
    full.production.produce(firm.id, rid, 1, full.tick)
    assert full.ledger.quantity(firm.id, "kartoffeln") > 0


def test_chef_invents_new_material_master_sets_price(full, broker):
    firm = full.config.firms[0]
    before = full.ledger.balance(firm.id)
    res = idea(broker, full, firm, kind="new_material", name="Kartoffelsalat", category="Lebensmittel",
               unit="kg", inputs={"kartoffeln": 10, "speiseoel": 1}, output=5, labor=2, price=1)
    assert res["accepted"], res
    mid = res["effect"]["material"]
    mat = full.catalog.get(mid)
    assert mat.origin == "firma" and mat.proposer == firm.id
    # Preis legt der Master fest: der Wunsch von 1 Cent wird auf mindestens 70 % der Master-Rechnung angehoben
    assert mat.price == res["effect"]["price"] > 1
    assert mid in full.config.goods and full.config.goods[mid].base_price == mat.price
    assert "kartoffeln" in full.config.goods               # Vorprodukte werden mit aufgenommen
    assert res["effect"]["recipe"] in full.production.allowed(firm.id)
    assert full.ledger.balance(firm.id) == before - res["cost"]
    assert full.ledger.check_invariants() == []


def test_new_material_rejections(full, broker):
    firm = full.config.firms[0]
    r = idea(broker, full, firm, kind="new_material", name="Brot", inputs={})
    assert not r["accepted"] and "gibt es schon" in r["reason"]
    r = idea(broker, full, firm, kind="new_material", name="Zauberstaub", inputs={"einhorn": 1})
    assert not r["accepted"] and "einhorn" in r["reason"]
    r = idea(broker, full, firm, kind="new_material", name="", inputs={})
    assert not r["accepted"]
    r = idea(broker, full, firm, kind="new_product", material="gibtsnicht")
    assert not r["accepted"]


def test_catalog_survives_restart(full, broker, tmp_path):
    firm = full.config.firms[0]
    res = idea(broker, full, firm, kind="new_material", name="Sonnenhonig", inputs={}, output=3, labor=1)
    assert res["accepted"]
    mid = res["effect"]["material"]
    full.ledger.close()
    cfg2 = load_config(ROOT / "config" / "welt-voll.toml")
    w2 = build_world(cfg2, db_path=str(tmp_path / "voll.sqlite"), broker=type(broker)())
    assert w2.catalog.get(mid).origin == "firma" and mid in cfg2.goods and mid in w2.market.prices()
    assert res["effect"]["recipe"] in w2.production.allowed(firm.id)
    w2.ledger.close()


def test_new_goods_are_announced_to_nodes(full, broker):
    firm = full.config.firms[1]
    box = collect(broker, firm.node)
    idea(broker, full, full.config.firms[0], kind="new_product", material="obst")
    ann = [x for x in box if x["type"] == m.T_CATALOG]
    assert ann and any(g["id"] == "obst" for g in ann[-1]["data"]["goods"])


# --- Patente ---------------------------------------------------------------------
def test_patent_blocks_others_but_not_owner(full, broker):
    f1, f2 = full.config.firms[0], full.config.firms[1]
    res = idea(broker, full, f1, kind="new_material", name="Sonnenhonig", inputs={}, output=3, labor=1,
               patent=True)
    assert res["accepted"] and "patent" in res["effect"], res
    mid, rid = res["effect"]["material"], res["effect"]["recipe"]
    full.production.produce(f1.id, rid, 1, full.tick)            # der Inhaber produziert
    r = idea(broker, full, f2, kind="new_product", material=mid)
    assert not r["accepted"] and "Patent" in r["reason"]
    full.production.unlock(f2.id, rid)                           # auch erzwungenes Freischalten hilft nicht
    with pytest.raises(ProductionError, match="Patent"):
        full.production.produce(f2.id, rid, 1, full.tick)
    assert full.patents.get(mid).owner == f1.id


def test_no_patent_everybody_may_produce_and_compete(full, broker):
    f1, f2 = full.config.firms[0], full.config.firms[1]
    for f in (f1, f2):
        assert idea(broker, full, f, kind="new_product", material="kartoffeln")["accepted"]
    rid = full.catalog.recipe_id("kartoffeln")
    for f in (f1, f2):
        full.production.produce(f.id, rid, 1, full.tick)
        assert full.ledger.quantity(f.id, "kartoffeln") > 0
    assert full.production.producers("kartoffeln") == [f1.id, f2.id]
    # beide bieten, der Käufer nimmt zuerst beim günstigeren
    full.market.submit(f1.id, "kartoffeln", "sell", 10, 60, full.tick)
    full.market.submit(f2.id, "kartoffeln", "sell", 10, 45, full.tick)
    full.market.submit("stadt-1", "kartoffeln", "buy", 10, 70, full.tick)
    res = full.market.clear(full.tick + 1)
    assert res.trades and res.trades[0].seller == f2.id
    comp = full.catalog.competition(full.production, full.market.prices())
    assert comp and comp[0]["product"] == "kartoffeln" and comp[0]["producers"] == [f1.id, f2.id]
    assert full.ledger.check_invariants() == []


def test_cannot_patent_product_others_produce(full, broker):
    f1, f2 = full.config.firms[0], full.config.firms[1]
    assert idea(broker, full, f1, kind="new_product", material="kartoffeln")["accepted"]
    r = idea(broker, full, f2, kind="new_product", material="kartoffeln", patent=True)
    assert not r["accepted"] and "andere Firmen" in r["reason"]
    box = collect(broker, f2.node)
    send(broker, f2.node, m.T_PATENT, {"account": f2.id, "action": "file", "product": "mehl"})
    assert box[-1]["data"]["ok"] is False      # firma-1 stellt Mehl schon her


def test_patent_license_and_expiry(full, broker):
    f1, f2 = full.config.firms[0], full.config.firms[1]
    res = idea(broker, full, f1, kind="new_material", name="Sonnenhonig", inputs={}, output=3, labor=1, patent=True)
    mid, rid = res["effect"]["material"], res["effect"]["recipe"]
    box1, box2 = collect(broker, f1.node), collect(broker, f2.node)
    send(broker, f2.node, m.T_PATENT, {"account": f2.id, "action": "license", "product": mid})
    assert box2[-1]["data"]["ok"] is False                       # noch keine Lizenzen angeboten
    send(broker, f1.node, m.T_PATENT, {"account": f1.id, "action": "offer", "product": mid, "fee": 5000})
    assert box1[-1]["data"]["ok"] is True
    full.production.unlock(f2.id, rid)
    b1, b2 = full.ledger.balance(f1.id), full.ledger.balance(f2.id)
    send(broker, f2.node, m.T_PATENT, {"account": f2.id, "action": "license", "product": mid})
    assert box2[-1]["data"]["ok"] is True
    assert full.ledger.balance(f1.id) == b1 + 5000 and full.ledger.balance(f2.id) == b2 - 5000
    full.production.produce(f2.id, rid, 1, full.tick)            # mit Lizenz erlaubt
    full.patents.expire(full.patents.get(mid).expires)           # Ablauf macht das Produkt frei
    assert full.patents.get(mid) is None and full.patents.blocked("firma-3", mid, 10**9) is None
    send(broker, f2.node, m.T_PATENT, {"account": f2.id, "action": "status", "product": mid})
    assert box2[-1]["data"]["patent"] is None


def test_patent_fee_needs_money(full, broker):
    f1 = full.config.firms[0]
    full.ledger.transfer(f1.id, SYSTEM_STATE, full.ledger.balance(f1.id) - 100_000)
    r = idea(broker, full, f1, kind="new_material", name="Sonnenhonig", inputs={}, output=3, labor=1, patent=True)
    assert not r["accepted"] and "zu teuer" in r["reason"]
    assert full.catalog.get("sonnenhonig") is None               # nichts wurde halb eingetragen
