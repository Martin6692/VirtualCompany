"""Insolvenz: Gericht, Abwicklung, Entlassung, freier Platz, Neugründung durch einen Bürger."""

from pathlib import Path

import pytest

from virtualcompany.common import messages as m
from virtualcompany.common.config import load_config
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.ledger import SYSTEM_BANK, SYSTEM_STATE

ROOT = Path(__file__).resolve().parents[1]


def send(broker, sender, typ, data):
    broker.publish(m.CH_INBOX, m.make_message(typ, sender, data))


def collect(broker, node):
    box = []
    broker.subscribe(m.ch_reply(node), lambda ch, msg: box.append(msg))
    return box


def people(n, min_wage=50):
    return [{"id": i, "min_wage": min_wage, "skill": 1.0 + i / 1000} for i in range(1, n + 1)]


@pytest.fixture
def full(broker, tmp_path):
    cfg = load_config(ROOT / "config" / "welt-voll.toml")
    w = build_world(cfg, db_path=str(tmp_path / "voll.sqlite"), broker=broker)
    w.insolvency.check_every = 1
    w.insolvency.grace_checks = 2
    yield w
    w.ledger.close()


def break_firm(world, broker, firm, workers=6, stock=10):
    """Firma stellt ein, verliert dann ihr ganzes Geld und kann die Löhne nicht mehr zahlen."""
    city = world.config.cities[0]
    send(broker, firm.node, m.T_JOBS, {"account": firm.id, "slots": workers, "wage": 80})
    send(broker, city.node, m.T_APPLY, {"city": city.id, "people": people(workers)})
    world.step()
    assert world.labor.employees(firm.id) == workers
    if stock:
        world.ledger.produce(firm.id, {}, {"brot": stock})
    world.ledger.transfer(firm.id, SYSTEM_STATE, world.ledger.balance(firm.id))


def run_until_vacant(world, firm, limit=12):
    for _ in range(limit):
        if firm.id in world.insolvency.vacant:
            return
        world.step()
    raise AssertionError("Verfahren wurde nicht eröffnet")


def test_healthy_firms_are_left_alone(full):
    for _ in range(10):
        full.step()
    assert full.insolvency.vacant == {} and full.insolvency.distress == {}


def test_insolvency_court_winds_up_firm(full, broker):
    f = full.config.firms[1]
    city = full.config.cities[0]
    city_box, firm_box = collect(broker, city.node), collect(broker, f.node)
    break_firm(full, broker, f)
    run_until_vacant(full, f)
    case = full.insolvency.cases[-1]
    assert case["firm"] == f.id and case["dismissed"] == 6 and "zahlungsunfähig" in case["reason"]
    # Beschäftigte entlassen (Arbeitsmarkt), Anmeldung weg, Konto leer
    assert full.labor.employees(f.id) == 0 and f.id not in full.labor.openings
    assert not full.production.is_registered(f.id)
    assert full.ledger.balance(f.id) == 0 and full.ledger.holdings(f.id) == {}
    # Lager ging an den Staat, die Beschäftigten bekamen Rückstände aus der Masse
    assert full.ledger.quantity(SYSTEM_STATE, "brot") == 10
    assert any("Lohnrückstände" in s for s in case["steps"])
    # Platz frei: Rechner pausiert, Firma meldet es, Städte erfahren von der Lücke
    assert full.nodes[f.node].paused
    assert any(x["type"] == m.T_INSOLVENT for x in firm_box)
    vac = [x for x in city_box if x["type"] == m.T_VACANCY][-1]["data"]
    assert vac["slots"][0]["firm"] == f.id and vac["min_capital"] == full.insolvency.min_capital
    # die Entlassenen tauchen im nächsten Lohnlauf nicht mehr als beschäftigt auf
    full.step()
    assert not [x for x in city_box if x["type"] == m.T_PAYROLL][-1]["data"]["employed"]
    assert full.ledger.check_invariants() == []
    # Der Ansicht der Leitstelle ist der freie Platz zu entnehmen
    snap = full.snapshot()
    assert next(x for x in snap["firms"] if x["id"] == f.id)["vacant"] is True
    assert snap["insolvency"]["vacant"][0]["firm"] == f.id


def test_patents_of_bankrupt_firm_are_released(full, broker):
    f = full.config.firms[1]
    full.ledger.transfer(SYSTEM_STATE, f.id, 500_000)
    full.production.unlock(f.id, "brot_backen")
    # firma-2 stellt als Einzige Brot her -> Patent möglich
    full.patents.file(f.id, "brot", full.tick)
    assert full.patents.get("brot")
    break_firm(full, broker, f)
    run_until_vacant(full, f)
    assert full.patents.get("brot") is None


def test_slot_stays_empty_across_restart(full, broker, tmp_path):
    f = full.config.firms[1]
    break_firm(full, broker, f)
    run_until_vacant(full, f)
    full.ledger.close()
    w2 = build_world(load_config(ROOT / "config" / "welt-voll.toml"), db_path=str(tmp_path / "voll.sqlite"),
                     broker=type(broker)())
    assert f.id in w2.insolvency.vacant and not w2.production.is_registered(f.id)
    assert w2.nodes[f.node].paused
    w2.ledger.close()


def found(broker, city, **kw):
    box = collect(broker, city.node)
    data = {"city": city.id, "citizen": 7, "name": "Müller Brot", "product": "brot",
            "savings": 100_000, "loan": 0, **kw}
    send(broker, city.node, m.T_FOUND_FIRM, data)
    return next(x for x in reversed(box) if x["type"] == m.T_RESULT and x["data"]["request_type"] == m.T_FOUND_FIRM)["data"]


def test_citizen_founds_firm_in_free_slot(full, broker):
    f = full.config.firms[1]
    city = full.config.cities[0]
    break_firm(full, broker, f)
    run_until_vacant(full, f)
    firm_box = collect(broker, f.node)
    control = []
    broker.subscribe(m.ch_control(f.node), lambda ch, msg: control.append(msg["data"]["command"]))
    hh = full.ledger.balance(city.households_account)
    res = found(broker, city)
    assert res["ok"], res
    assert res["firm"] == f.id and res["capital"] == 100_000 and res["recipe"] == "brot_backen"
    assert full.ledger.balance(city.households_account) == hh - 100_000
    assert full.production.is_registered(f.id) and full.production.allowed(f.id) == ["brot_backen"]
    assert f.id not in full.insolvency.vacant and not full.nodes[f.node].paused
    assert control == ["resume", "reset"]
    founded = next(x for x in firm_box if x["type"] == m.T_FOUNDED)["data"]
    assert founded["name"] == "Müller Brot" and founded["founder"] == f"{city.id}/7"
    assert full.snapshot()["firms"][1]["name"] == "Müller Brot"
    # und die neue Firma produziert wieder, sobald sie Zutaten hat
    full.ledger.produce(f.id, {}, {"mehl": 8})
    full.production.produce(f.id, "brot_backen", 1, full.tick)
    assert full.ledger.quantity(f.id, "brot") == 20
    assert full.ledger.check_invariants() == []


def test_founding_rejections(full, broker):
    f = full.config.firms[1]
    city = full.config.cities[0]
    assert "kein freier" in found(broker, city)["error"]          # noch kein Platz frei
    break_firm(full, broker, f)
    run_until_vacant(full, f)
    hh = full.ledger.balance(city.households_account)
    assert "mindestens" in found(broker, city, savings=1000)["error"]
    assert "Katalog" in found(broker, city, product="einhorn")["error"]
    assert "Firmenname" in found(broker, city, name="")["error"]
    assert full.ledger.balance(city.households_account) == hh      # nichts wurde abgebucht
    assert f.id in full.insolvency.vacant


def test_patent_blocks_founding_with_that_product(full, broker):
    f2, f3 = full.config.firms[1], full.config.firms[2]
    city = full.config.cities[0]
    full.ledger.transfer(SYSTEM_STATE, f3.id, 500_000)
    full.production.unlock(f3.id, "brot_backen")
    break_firm(full, broker, f2)
    run_until_vacant(full, f2)
    full.patents.file(f3.id, "brot", full.tick)       # firma-3 patentiert Brot, nachdem firma-2 weg ist
    assert "Patent" in found(broker, city)["error"]


def test_loan_fallback_without_bank(full, broker):
    f = full.config.firms[1]
    city = full.config.cities[0]
    break_firm(full, broker, f)
    run_until_vacant(full, f)
    hh = full.ledger.balance(city.households_account)
    full.bank = None
    res = found(broker, city, savings=10_000, loan=60_000)
    assert not res["ok"] and "kein Kredit" in res["error"]
    assert full.ledger.balance(city.households_account) == hh      # Ersparnisse zurückgebucht
    assert f.id in full.insolvency.vacant


class FakeBank:
    """Die schmale Schnittstelle, die master/bank.py liefern soll."""

    def __init__(self, ledger):
        self.ledger = ledger
        self.loans: dict[str, int] = {}

    def step(self, tick):
        return []

    def publish(self, out, tick):
        pass

    def debt(self, account):
        return self.loans.get(account, 0)

    def grant_loan(self, account, amount, *, tick, purpose, borrower):
        self.ledger.transfer(SYSTEM_BANK, account, amount, kind="loan", memo=purpose, tick=tick)
        self.loans[account] = self.loans.get(account, 0) + amount
        return amount

    def settle_on_insolvency(self, account, estate, tick):
        paid = min(estate, self.loans.get(account, 0))
        if paid:
            self.ledger.transfer(account, SYSTEM_BANK, paid, kind="loan", memo="Insolvenz", tick=tick)
        self.loans[account] = 0
        return paid


def test_loan_through_bank_interface(full, broker):
    f = full.config.firms[1]
    city = full.config.cities[0]
    full.bank = FakeBank(full.ledger)
    break_firm(full, broker, f)
    run_until_vacant(full, f)
    res = found(broker, city, savings=40_000, loan=60_000)
    assert res["ok"] and res["loan"] == 60_000 and res["capital"] == 100_000
    assert full.bank.debt(f.id) == 60_000
    # Pleite mit Bankschulden: überschuldet, die Bank wird aus der Masse bedient (Ausfall bleibt bei ihr)
    full.ledger.transfer(f.id, SYSTEM_STATE, full.ledger.balance(f.id) - 100)
    for _ in range(12):
        if f.id in full.insolvency.vacant:
            break
        full.step()
    assert f.id in full.insolvency.vacant
    case = full.insolvency.cases[-1]
    assert "überschuldet" in case["reason"] and any("Bank" in s for s in case["steps"])
    assert full.bank.debt(f.id) == 0
    assert full.ledger.check_invariants() == []


def test_city_node_founds_firm_after_insolvency(broker, tmp_path, monkeypatch):
    """Ende zu Ende: Der Stadt-Knoten bekommt die Lücke gemeldet und ein Bürger gründet."""
    import virtualcompany.city.node as city_node
    from virtualcompany.city.node import CityNode
    cfg = load_config(ROOT / "config" / "welt-voll.toml")
    world = build_world(cfg, db_path=str(tmp_path / "e2e.sqlite"), broker=broker)
    world.insolvency.check_every, world.insolvency.grace_checks = 1, 2
    city = cfg.cities[0]
    node = CityNode(broker, city.node, cfg, seed=3)
    node.start()
    monkeypatch.setattr(city_node, "FOUND_CHANCE", 1.0)
    f = cfg.firms[1]
    break_firm(world, broker, f)
    for _ in range(60):                    # Verfahren, freier Platz und Neugründung (mit Bank sofort im nächsten Takt)
        if f.id in world.insolvency.founders:
            break
        world.step()
    assert f.id not in world.insolvency.vacant and f.id in world.insolvency.founders, "kein Bürger hat gegründet"
    assert world.insolvency.cases, "Insolvenzverfahren fehlt"
    assert world.production.is_registered(f.id) and world.insolvency.founders[f.id].startswith("stadt-")
    assert world.ledger.check_invariants() == []
    world.ledger.close()
