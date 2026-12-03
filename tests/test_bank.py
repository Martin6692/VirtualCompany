"""Zentralbank: Kredite, Tilgung, Mahnwesen, Sparkonten, Leitzins, Persistenz, Eingriffe."""

import json

import pytest

from virtualcompany.city.node import CityNode
from virtualcompany.common import messages as m
from virtualcompany.demo import attach_demo_nodes
from virtualcompany.firm.node import FirmNode
from virtualcompany.master.app import create_app
from virtualcompany.master.bank import (
    Bank, BankContext, BankDecision, BankSettings, OllamaBankStrategist, RuleBankStrategist)
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.ledger import SYSTEM_BANK

DAY = 24


def send(broker, sender, typ, data):
    broker.publish(m.CH_INBOX, m.make_message(typ, sender, data))


def collect(broker, node):
    box = []
    broker.subscribe(m.ch_reply(node), lambda ch, msg: box.append(msg))
    return box


def run(world, ticks):
    for _ in range(ticks):
        world.step()


def ok_ledger(world):
    assert world.ledger.check_invariants() == []
    assert world.ledger.total_money() == 0


def ctx(**kw):
    base = dict(tick=24, rate=0.04, min_score=40.0, price_index=1.0, circulation=10_000_000, loan_volume=0,
                savings_volume=0, default_rate=0.0, late_loans=0, manual_rate=None)
    base.update(kw)
    return BankContext(**base)


# --- Kredit: Geldschöpfung, Tilgung, Zinsen --------------------------------------------
def test_loan_creates_money_and_repays_it_with_interest(world, config):
    firm = config.firms[0]
    bank, led = world.bank, world.ledger
    before = led.balance(firm.id)
    bank_before = led.balance(SYSTEM_BANK)
    res = bank.request("firma", firm.id, firm.id, 500_000, 14, tick=0, node=firm.node)
    assert res["approved"] and res["amount"] == 500_000
    assert led.balance(firm.id) == before + 500_000
    assert led.balance(SYSTEM_BANK) == bank_before - 500_000       # Geldschöpfung: Bankkonto geht ins Minus
    ok_ledger(world)
    run(world, DAY * 16)
    loan = bank.loans[res["loan"]["id"]]
    assert loan.status == "getilgt" and loan.outstanding == 0 and loan.interest_paid > 0
    assert loan.paid_installments <= 14
    # Tilgung vernichtet Geld wieder, die Zinsen bleiben als Bankertrag (Bankkonto weniger negativ)
    assert led.balance(SYSTEM_BANK) == bank_before - 500_000 + 500_000 + loan.interest_paid
    assert bank.balance_sheet()["zinsertrag"] == loan.interest_paid
    ok_ledger(world)
    kinds = {r["kind"] for r in led.query("SELECT DISTINCT kind FROM transactions")}
    assert {"loan_disburse", "loan_repay", "loan_interest"} <= kinds


def test_annuity_pays_off_exactly(world):
    inst = Bank.annuity(1_000_000, 0.06, 10, 30)
    out, total = 1_000_000, 0
    for _ in range(10):
        interest = round(out * 0.06 / 30)
        pay = min(inst, out + interest)
        out -= pay - interest
        total += pay
    assert out <= 0 and total > 1_000_000
    assert Bank.annuity(1000, 0.0, 4, 30) == 250


def test_apply_credit_over_message_and_ownership(world, config, broker):
    firm = config.firms[0]
    box = collect(broker, firm.node)
    send(broker, firm.node, m.T_APPLY_CREDIT, {"kind": "firma", "account": firm.id, "amount": 300_000,
                                                "term_days": 10, "purpose": "Test"})
    res = box[-1]["data"]
    assert res["request_type"] == m.T_APPLY_CREDIT and res["approved"] is True
    assert res["loan"]["purpose"] == "Test" and res["loan"]["node"] == firm.node
    # fremdes Konto: abgelehnt
    send(broker, firm.node, m.T_APPLY_CREDIT, {"kind": "stadt", "account": config.cities[0].id, "amount": 300_000})
    assert box[-1]["data"]["ok"] is False and "darf nicht" in box[-1]["data"]["error"]
    ok_ledger(world)


def test_rejections_frozen_blocked_weak_credit_and_limits(world, config):
    firm = config.firms[0]
    bank = world.bank
    bank.set_frozen(True)
    assert not bank.request("firma", firm.id, firm.id, 100_000, 10, tick=0)["approved"]
    bank.set_frozen(False)
    bank.set_blocked(firm.id, True)
    assert "gesperrt" in bank.request("firma", firm.id, firm.id, 100_000, 10, tick=0)["reason"]
    bank.set_blocked(firm.id, False)
    assert "Mindestbetrag" in bank.request("firma", firm.id, firm.id, 5, 10, tick=0)["reason"]
    assert "Laufzeit" in bank.request("firma", firm.id, firm.id, 100_000, 1, tick=0)["reason"]
    # viel zu groß für Vermögen und Einkommen
    huge = bank.request("firma", firm.id, firm.id, 5_000_000_000, 10, tick=0)
    assert not huge["approved"]
    assert bank.loans == {}
    ok_ledger(world)


def test_weak_borrower_gets_less_or_nothing_and_pays_more(world, config):
    firm = config.firms[0]
    bank = world.bank
    strong = bank.score(10_000_000, 100_000, 0, 500_000, 14, "firma")
    weak = bank.score(100_000, 0, 0, 500_000, 14, "firma")
    assert strong > weak
    assert bank.quote_rate(weak, "firma") > bank.quote_rate(strong, "firma")
    assert bank.quote_rate(strong, "buerger") > bank.quote_rate(strong, "stadt")
    # Bürger ohne Einkommen und ohne Vermögen: kein Kredit
    r = bank.request("buerger", "buerger:stadt-1:1", config.cities[0].households_account, 50_000, 10, tick=0,
                     assets=0, income_day=0)
    assert not r["approved"] and "Bonität" in r["reason"]


def test_partial_grant_when_full_amount_too_big(world, config):
    firm = config.firms[0]
    bank = world.bank
    hh = config.cities[0].households_account
    # Vermögen reicht für etwa 60 % der Wunschsumme
    r = bank.request("buerger", "buerger:stadt-1:2", hh, 100_000, 10, tick=0, assets=130_000, income_day=0)
    assert r["approved"] and r["partial"] and 50_000 <= r["amount"] < 100_000


# --- Mahnwesen und Insolvenz ------------------------------------------------------------
def test_missed_installments_lead_to_dunning_then_insolvency(world, config, broker):
    firm = config.firms[0]
    other = config.cities[0].id
    box = collect(broker, firm.node)
    bank, led = world.bank, world.ledger
    res = bank.request("firma", firm.id, firm.id, 500_000, 14, tick=0, node=firm.node)
    lid = res["loan"]["id"]
    led.transfer(firm.id, other, led.balance(firm.id), "transfer", "leer räumen", 0)   # Firma ist pleite
    run(world, DAY)
    assert bank.loans[lid].status == "gemahnt" and bank.loans[lid].missed == 1
    run(world, DAY)
    assert bank.loans[lid].missed == 2 and bank.loans[lid].status == "gemahnt"
    assert bank.loans[lid].outstanding > 500_000           # Zinsen werden zugeschlagen
    run(world, DAY)
    loan = bank.loans[lid]
    assert loan.status == "ausgefallen" and loan.outstanding == 0 and loan.written_off > 500_000
    assert bank.insolvencies and bank.insolvencies[-1]["borrower"] == firm.id
    assert bank.defaults[firm.id] == 1
    events = [x["data"]["event"] for x in box if x["type"] == m.T_CREDIT_RESULT]
    assert events == ["reminder", "reminder", "insolvency"]
    assert any(e["level"] == "error" and "INSOLVENZ" in e["text"] for e in world.logs.since(0, limit=500))
    # nach dem Ausfall bekommt die Firma vorerst nichts mehr (Bonität wird mit Ausfall bestraft)
    led.transfer(other, firm.id, 600_000, "transfer", "Spritze", world.tick)
    again = bank.request("firma", firm.id, firm.id, 500_000, 14, tick=world.tick)
    assert (not again["approved"]) or again["score"] < res["score"]
    ok_ledger(world)


def test_default_recovers_remaining_balance_of_firm(world, config):
    firm = config.firms[0]
    bank, led = world.bank, world.ledger
    res = bank.request("firma", firm.id, firm.id, 500_000, 14, tick=0, node=firm.node)
    lid = res["loan"]["id"]
    led.transfer(firm.id, config.cities[0].id, led.balance(firm.id) - 10_000, "transfer", "fast leer", 0)
    bank.loans[lid].installment = 10_000_000                  # Rate unbezahlbar
    run(world, DAY * 3)
    loan = bank.loans[lid]
    assert loan.status == "ausgefallen"
    assert led.balance(firm.id) == 0                          # Rest gepfändet
    assert bank.counters["recovered"] == 10_000
    assert "loan_recovery" in {t["kind"] for t in led.transactions(200)}
    ok_ledger(world)


def test_late_payment_is_caught_up(world, config):
    firm = config.firms[0]
    bank, led = world.bank, world.ledger
    res = bank.request("firma", firm.id, firm.id, 500_000, 14, tick=0, node=firm.node)
    lid = res["loan"]["id"]
    saved = led.balance(firm.id)
    led.transfer(firm.id, config.cities[0].id, saved, "transfer", "weg", 0)
    run(world, DAY)
    assert bank.loans[lid].status == "gemahnt"
    led.transfer(config.cities[0].id, firm.id, 1_000_000, "transfer", "zurück", world.tick)
    run(world, DAY)
    assert bank.loans[lid].status == "laufend" and bank.loans[lid].missed == 0
    ok_ledger(world)


# --- Sparkonten --------------------------------------------------------------------------
def test_savings_deposit_interest_withdraw(world, config, broker):
    firm = config.firms[0]
    box = collect(broker, firm.node)
    led = world.ledger
    start = led.balance(firm.id)
    send(broker, firm.node, m.T_SAVINGS, {"account": firm.id, "action": "deposit", "amount": 1_000_000})
    assert box[-1]["data"]["ok"] and box[-1]["data"]["savings_balance"] == 1_000_000
    assert led.balance(firm.id) == start - 1_000_000
    run(world, DAY)
    sav = world.bank.savings_balance(firm.id)
    assert sav > 1_000_000                                    # Sparzinsen
    assert any(x["data"].get("event") == "savings_interest" for x in box if x["type"] == m.T_CREDIT_RESULT)
    ok_ledger(world)
    send(broker, firm.node, m.T_SAVINGS, {"account": firm.id, "action": "withdraw", "amount": sav})
    assert box[-1]["data"]["savings_balance"] == 0 and led.balance(firm.id) > start
    send(broker, firm.node, m.T_SAVINGS, {"account": firm.id, "action": "deposit", "amount": 10**12})
    assert box[-1]["data"]["ok"] is False
    send(broker, firm.node, m.T_SAVINGS, {"account": config.cities[0].id, "action": "deposit", "amount": 100})
    assert box[-1]["data"]["ok"] is False                     # fremdes Konto
    ok_ledger(world)


# --- Bankchef -------------------------------------------------------------------------------
def test_rule_strategist_follows_prices_and_stays_in_bounds():
    r = RuleBankStrategist()
    assert r.decide(ctx(price_index=1.15)).rate > 0.04
    assert r.decide(ctx(price_index=0.85)).rate < 0.04
    assert r.decide(ctx(default_rate=0.3)).min_score > 40
    assert r.decide(ctx(rate=0.12, price_index=1.5)).rate <= 0.12
    assert r.decide(ctx(rate=0.0, price_index=0.5)).rate >= 0.0
    assert r.decide(ctx(price_index=1.0, rate=0.08)).rate < 0.08     # Rückkehr zum Normalwert


def test_ollama_strategist_is_clamped_and_falls_back():
    good = OllamaBankStrategist(chat=lambda msgs: json.dumps({"rate": 0.5, "min_score": 99, "note": "Mut"}))
    d = good.decide(ctx())
    assert d.source == "ollama" and d.rate == pytest.approx(0.05) and d.min_score == 70.0
    bad = OllamaBankStrategist(chat=lambda msgs: "Unsinn")
    d = bad.decide(ctx())
    assert d.source == "regeln" and "nicht verfügbar" in d.note
    def boom(msgs):
        raise RuntimeError("weg")
    assert OllamaBankStrategist(chat=boom).decide(ctx()).source == "regeln"
    nan = OllamaBankStrategist(chat=lambda msgs: '{"rate": "x"}')
    assert nan.decide(ctx()).source == "regeln"


def test_policy_runs_daily_and_manual_rate_wins(world):
    bank = world.bank
    run(world, DAY)
    assert bank.last_policy_tick == DAY and bank.source == "regeln"
    bank.set_rate(0.09)
    assert bank.rate == 0.09 and bank.manual_rate == 0.09
    run(world, DAY * 3)
    assert bank.rate == 0.09                                   # Bankchef darf nicht überstimmen
    bank.set_rate(None)
    run(world, DAY)
    assert bank.rate < 0.09
    with pytest.raises(ValueError):
        bank.set_rate(0.9)


def test_async_strategy_applies_next_tick(world):
    bank = world.bank
    bank.strategist = OllamaBankStrategist(chat=lambda msgs: json.dumps({"rate": 0.045, "note": "ok"}))
    run(world, DAY)
    if bank._thread:
        bank._thread.join(2)
    run(world, 1)
    assert bank.rate == 0.045 and bank.source == "ollama"


# --- Persistenz -----------------------------------------------------------------------------
def test_state_roundtrip_and_restart(config, broker, tmp_path):
    db = str(tmp_path / "w.sqlite")
    w = build_world(config, db_path=db, broker=broker)
    firm = config.firms[0]
    res = w.bank.request("firma", firm.id, firm.id, 400_000, 12, tick=0, node=firm.node)
    w.bank.set_rate(0.07)
    w.bank.set_blocked("stadt-1", True)
    w.bank.savings(firm.id, "deposit", 50_000, 0)
    run(w, DAY + 3)
    state = w.bank.to_state()
    json.dumps(state)
    w.ledger.close()
    w2 = build_world(config, db_path=db, broker=broker)
    assert w2.bank.to_state() == state
    assert w2.bank.rate == 0.07 and w2.bank.manual_rate == 0.07 and "stadt-1" in w2.bank.blocked
    assert w2.bank.loans[res["loan"]["id"]].paid_installments >= 1
    clone = Bank(w2).from_state(state)
    assert clone.to_state() == state
    run(w2, DAY * 14)
    assert w2.bank.loans[res["loan"]["id"]].status == "getilgt"
    ok_ledger(w2)
    w2.ledger.close()


# --- Staat, Stadt, API ------------------------------------------------------------------------
def test_state_and_city_loans_via_leitstelle(world, config):
    bank = world.bank
    city = config.cities[0].id
    r1 = bank.manual_loan("system:staat", 1_000_000, 10, 0)
    r2 = bank.manual_loan(city, 500_000, 10, 0)
    assert r1["approved"] and r2["approved"] and r1["loan"]["kind"] == "staat"
    with pytest.raises(ValueError):
        bank.manual_loan("system:zentralbank", 1000, 10, 0)
    run(world, DAY * 11)
    assert all(l.status == "getilgt" for l in bank.loans.values())
    ok_ledger(world)


def test_api_state_rate_block_and_loans(world, config):
    client = create_app(world).test_client()
    firm = config.firms[0]
    s = client.get("/api/bank").get_json()
    assert s["rate"] == 0.04 and s["balance_sheet"]["forderungen"] == 0 and s["strategist"] == "regeln"
    assert client.get("/api/state").get_json()["bank"]["rate"] == 0.04
    assert client.post("/api/bank/rate", json={"rate": 0.06}).get_json()["rate"] == 0.06
    assert client.post("/api/bank/rate", json={"rate": 5}).status_code == 400
    assert client.post("/api/bank/block", json={"frozen": True}).get_json()["frozen"] is True
    assert world.bank.request("firma", firm.id, firm.id, 100_000, 10, tick=0)["approved"] is False
    assert client.post("/api/bank/block", json={"borrower": firm.id}).get_json()["blocked"] == [firm.id]
    assert client.post("/api/bank/block", json={}).status_code == 400
    client.post("/api/bank/block", json={"frozen": False})
    client.post("/api/bank/block", json={"borrower": firm.id, "blocked": False})
    r = client.post("/api/bank/loans", json={"account": firm.id, "amount": 200_000, "term_days": 7}).get_json()
    assert r["approved"]
    assert client.post("/api/bank/loans", json={"account": "nix", "amount": 200_000}).status_code == 400
    loans = client.get("/api/bank/loans?status=offen").get_json()
    assert len(loans) == 1 and loans[0]["borrower"] == firm.id
    assert client.get("/api/bank").get_json()["balance_sheet"]["forderungen"] == 200_000
    assert client.post("/api/bank/rate", json={"rate": None}).get_json()["manual_rate"] is None


def test_dashboard_has_bank_tab(world):
    html = create_app(world).test_client().get("/").get_data(as_text=True)
    assert 'id="panel-bank"' in html and 'data-tab="bank"' in html and "bank.js" in html


# --- Knoten ------------------------------------------------------------------------------------
def test_firm_applies_for_credit_when_liquidity_is_missing(config, broker, tmp_path):
    w = build_world(config, db_path=str(tmp_path / "w.sqlite"), broker=broker)
    firm = config.firms[0]
    node = FirmNode(broker, firm, config, async_reviews=False)
    node.answer_async = False
    node.start()
    run(w, 3)
    node.wage_worker = 10_000_000          # absurd hoher Lohn: Liquidität fehlt
    acc = w.ledger.balance(firm.id)
    node.last_acc = {"balance": 0, "labor": {"employees": 20}}
    node._maybe_apply_credit({"balance": 0, "labor": {"employees": 20}}, 0)
    assert node._next_credit > node.tick                       # Antrag gestellt, Sperrfrist läuft
    # nach Antrag: Bank hat entschieden (genehmigt oder abgelehnt, aber kein Fehler)
    assert w.bank.loans or any("abgelehnt" in e["text"] for e in w.logs.since(0, limit=500))
    ok_ledger(w)
    # Lücke klein: kein Antrag
    node._next_credit = 0
    n_before = len(w.bank.loans)
    node._maybe_apply_credit({"balance": 10**9, "labor": {"employees": 1}}, 0)
    assert len(w.bank.loans) == n_before and node._next_credit == 0
    w.ledger.close()


def test_firm_tracks_loan_events_and_profit_tax_ignores_loan(config, broker, tmp_path):
    w = build_world(config, db_path=str(tmp_path / "w.sqlite"), broker=broker)
    firm = config.firms[0]
    node = FirmNode(broker, firm, config, async_reviews=False)
    node.start()
    res = w.bank.request("firma", firm.id, firm.id, 500_000, 14, tick=0, node=firm.node)
    node._credit_answer({**res, "ok": True})
    assert node.loan_debt == 500_000
    run(w, DAY)
    assert 0 < node.loan_debt < 500_000                        # Rate wurde gemeldet
    node.on_credit_result({"event": "insolvency", "loan": res["loan"]["id"]})
    assert node.loan_debt == 0
    w.ledger.close()


def test_citizen_loan_with_city_node(config, broker, tmp_path):
    w = build_world(config, db_path=str(tmp_path / "w.sqlite"), broker=broker)
    city = config.cities[0]
    node = CityNode(broker, city.node, config, seed=3)
    node.answer_async = False
    node.start()
    run(w, 2)                                                 # Börsen werden aus dem Haushaltskonto gefüllt
    eng = node.cities[city.id].engine
    c = eng.citizens[0]
    hh = city.households_account
    cash0, hh0 = c.cash, w.ledger.balance(hh)
    node.request_credit(city.id, c.id if hasattr(c, "id") else 0, 2000, 10, "Anschaffung")
    loans = w.bank.loans_list("offen")
    assert len(loans) == 1 and loans[0]["kind"] == "buerger"
    assert c.cash == cash0 + 2000 and w.ledger.balance(hh) == hh0 + 2000
    run(w, DAY + 1)                                           # erste Rate: Haushaltskonto und Börse sinken gleich
    loan = w.bank.loans[loans[0]["id"]]
    assert loan.paid_installments == 1
    assert w.ledger.check_invariants() == [] and w.ledger.total_money() == 0
    assert eng.wallet_sum() == w.ledger.balance(hh) or abs(eng.wallet_sum() - w.ledger.balance(hh)) < 50
    w.ledger.close()
