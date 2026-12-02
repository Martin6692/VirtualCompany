"""Verdrahtung: Denk-Planer in den Knoten, Bürger-Entscheidungen ausführen, Master-Empfehlung und Tempo-Regler,
Steuer und Bürgergeld über die Zentralfirmen. Alles mit einem Fake-LLM, ohne Ollama."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from virtualcompany.city.node import CityNode
from virtualcompany.common import messages as m
from virtualcompany.common.config import load_config
from virtualcompany.common.thinkrunner import Job, Thinker
from virtualcompany.engine import attach_engine_nodes
from virtualcompany.master.app import create_app
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker
from virtualcompany.master.labor import LaborMarket

ROOT = Path(__file__).resolve().parents[1]


class FakeLLM:
    """Wählt immer die letzte Option der Liste (die Handlung) und merkt sich, in welchem Thread er lief."""

    def __init__(self, gate: threading.Event | None = None, fail: bool = False, answer: str | None = None):
        self.gate, self.fail, self.answer = gate, fail, answer
        self.threads: list[str] = []

    def chat(self, messages, json_mode=True):
        self.threads.append(threading.current_thread().name)
        if self.gate is not None:
            assert self.gate.wait(5)
        if self.fail:
            raise RuntimeError("Modell weg")
        if self.answer is not None:
            return self.answer
        last = messages[-1]["content"].splitlines()[-1]
        return last.removeprefix("Optionen: ").split(", ")[-1] if last.startswith("Optionen:") else "Satz."


def job(log, value="llm", gate=None, fail=False):
    def run():
        if gate is not None:
            assert gate.wait(5)
        if fail:
            raise RuntimeError("weg")
        return value
    return Job(run, lambda: "regel", lambda v, src: log.append((v, src)))


# --- 1. Denk-Läufer -----------------------------------------------------------------------------------
def test_thinker_runs_model_in_background_and_never_blocks_the_tick():
    log, gate = [], threading.Event()
    t = Thinker(llm_available=True, fixed_budget=2)
    t.begin_hour(0)
    assert t.submit("kredit", "b1", job(log, gate=gate))
    start = time.monotonic()
    t.step()                                     # Modell hängt noch: der Tick wartet nicht
    assert time.monotonic() - start < 1.0 and log == [] and t.pending == 1
    gate.set()
    for _ in range(100):
        t.step()
        if log:
            break
        time.sleep(0.02)
    assert log == [("llm", "modell")] and t.stats["modell"] == 1


def test_thinker_rules_without_model_without_budget_on_error_and_deadline():
    log = []
    t = Thinker(llm_available=False)             # kein Modell: sofort Regel
    t.begin_hour(0)
    t.submit("kredit", "a", job(log))
    t.step()
    assert log == [("regel", "regeln")]
    log.clear()
    t = Thinker(llm_available=True, tokens_per_s=0.0, minutes_per_world_hour=0.0167)   # Budget 0 (schnelle Welt)
    assert t.budget_per_hour == 0
    t.begin_hour(0)
    t.submit("kredit", "a", job(log))
    t.step()
    assert log == [("regel", "regeln")]
    log.clear()
    t = Thinker(llm_available=True, fixed_budget=1, background=False)   # Fehler -> Regel
    t.begin_hour(0)
    t.submit("kredit", "a", job(log, fail=True))
    t.step()
    assert log == [("regel", "regeln")]
    log.clear()
    t.submit("kredit", "b", job(log, value="x"))   # Budget 1: eine pro Stunde, die zweite wartet bis zur Frist
    t.submit("kredit", "c", job(log, value="y"))
    t.begin_hour(1)
    t.step()
    assert len(log) == 1 and t.pending == 1
    t.begin_hour(30)                               # Frist (24 Weltstunden) abgelaufen
    t.step()
    assert len(log) == 2 and log[-1][1] in ("regeln", "modell")
    assert t.submit("einkaufen", "x", job(log)) is False   # Alltag nie über das Modell


def test_speed_change_rescales_budget():
    t = Thinker(llm_available=True, tokens_per_s=10.0, minutes_per_world_hour=1.0)
    before = t.budget_per_hour
    t.set_speed(4.0)                               # langsamere Welt = mehr Denkzeit je Weltstunde
    assert t.budget_per_hour == pytest.approx(before * 4, abs=3) and t.budget_per_hour > before
    t.set_speed("kaputt")
    assert t.budget_per_hour > before


# --- 2. Stadt-Knoten ------------------------------------------------------------------------------------
@pytest.fixture
def full():   # je Test neu: World() stellt config.minutes_per_world_hour auf den Tick-Takt
    return load_config(ROOT / "config" / "welt-voll.toml")


def make_node(cfg, llm=None, background=False, bench=None):
    broker = MemoryBroker()
    sent: list[dict] = []
    broker.subscribe(m.CH_INBOX, lambda _c, msg: sent.append(msg))
    node = CityNode(broker, "stadt-pc", cfg, seed=3, llm=llm, background_thinking=background,
                    bench=bench or {"tokens_per_s": 60.0})
    node.start()
    sent.clear()
    return node, sent


def of(sent, typ):
    return [s["data"] for s in sent if s["type"] == typ]


def decide(node, st, cid, kind, act=True):
    """Anfrage stellen (Schwelle so, dass die Regel handelt bzw. nicht handelt) und Denk-Planer laufen lassen."""
    req = st.engine.minds.request(cid, kind)
    req.threshold = 0.0 if act else 2.0
    st.engine.minds.queue_pending()
    node.think_step()
    return req


def test_node_wires_model_and_budget_into_mind_and_social(full):
    llm = FakeLLM()
    node, _ = make_node(full, llm)
    st = node.cities["stadt-1"]
    assert st.engine.minds.llm is llm and st.engine.minds.thinker is node.thinker
    assert st.engine.minds.think_per_hour == node.thinker.budget_per_hour > 0
    assert st.social.llm is llm and st.social.thinker is node.thinker
    plain, _ = make_node(full, None)
    assert plain.thinker.budget_per_hour == 0                       # ohne Modell nur Regeln
    node.load_state(node.to_state())                                # nach dem Laden eines Standes neu verdrahtet
    assert node.cities["stadt-1"].engine.minds.thinker is node.thinker
    node.on_reset()
    assert node.cities["stadt-1"].engine.minds.thinker is node.thinker


def test_decisions_use_model_in_background_thread_and_rules_without_it(full):
    gate = threading.Event()
    llm = FakeLLM(gate=gate)
    node, sent = make_node(full, llm, background=True)
    st = node.cities["stadt-1"]
    cid = st.engine.citizens[0].id
    req = decide(node, st, cid, "loan", act=False)                  # Regel würde ablehnen, das Modell sagt "kredit"
    for _ in range(100):                                            # das Modell läuft (hängt am Gate) im Denk-Thread
        if llm.threads:
            break
        time.sleep(0.02)
    assert llm.threads == ["denker"]
    assert req in st.engine.minds.pending and of(sent, m.T_APPLY_CREDIT) == []   # Tick wartet nicht auf das Modell
    gate.set()
    for _ in range(200):
        node.think_step()
        if of(sent, m.T_APPLY_CREDIT):
            break
        time.sleep(0.02)
    credit = of(sent, m.T_APPLY_CREDIT)
    assert credit and credit[0]["kind"] == "buerger" and credit[0]["cid"] == cid
    assert llm.threads and set(llm.threads) == {"denker"}
    node.stop()

    rules, sent2 = make_node(full, None)                            # ohne Modell: Regel-Fallback
    st2 = rules.cities["stadt-1"]
    decide(rules, st2, st2.engine.citizens[0].id, "loan", act=False)
    assert of(sent2, m.T_APPLY_CREDIT) == []                        # Regel lehnt ab
    decide(rules, st2, st2.engine.citizens[1].id, "loan", act=True)
    assert len(of(sent2, m.T_APPLY_CREDIT)) == 1


def test_model_failure_falls_back_to_rules(full):
    node, sent = make_node(full, FakeLLM(fail=True))
    st = node.cities["stadt-1"]
    decide(node, st, st.engine.citizens[0].id, "loan", act=True)
    assert len(of(sent, m.T_APPLY_CREDIT)) == 1 and not st.engine.minds.pending


def test_outcome_move_sends_household_to_master(full):
    node, sent = make_node(full, FakeLLM())
    st = node.cities["stadt-1"]
    e = st.engine
    cid = e.citizens[3].id
    hid = e.life.persons[cid].household
    members = list(e.life.households[hid].members)
    n_before = len(e.citizens)
    decide(node, st, cid, "move")
    moves = of(sent, m.T_MOVE)
    assert len(moves) == 1 and moves[0]["to_city"] == "stadt-2" and moves[0]["from_city"] == "stadt-1"
    assert {p["id"] for p in moves[0]["persons"]} == set(members)
    assert len(e.citizens) == n_before - len(members) and all(e.by_id(i) is None for i in members)
    # Master lehnt ab -> alle kommen zurück (bestehender Rücklauf in life.py)
    reply = m.make_message(m.T_RESULT, "master", {"ok": False, "error": "kein PC"}, 0, reply_to=sent[-1]["id"]) \
        if sent[-1]["type"] == m.T_MOVE else None
    if reply is not None:
        node._dispatch_reply("x", reply)
        assert len(e.citizens) == n_before


def test_outcome_child_is_born_to_a_couple(full):
    node, _ = make_node(full, FakeLLM())
    st = node.cities["stadt-1"]
    e = st.engine
    mom = next(p for p in e.life.persons.values()
               if p.sex == "w" and p.partner in e.life.persons
               and e.life.cfg.birth_age_min <= e.life.age(p) <= e.life.cfg.birth_age_max
               and len([k for k in e.life._kids_of(p.id) if k in e.life.persons]) < e.life.cfg.max_children)
    births = e.life.counters["births"]
    n = len(e.citizens)
    decide(node, st, mom.id, "child")
    assert e.life.counters["births"] == births + 1 and len(e.citizens) == n + 1
    kid = max(c.id for c in e.citizens)
    assert e.minds.get(mom.id).relations[kid].kind == "familie"
    # ohne Partner geht es nicht
    single = next(p for p in e.life.persons.values() if p.partner is None)
    assert e.life.request_child(single.id) is None


def test_life_syncs_partners_into_minds(full):
    node, _ = make_node(full, None)
    e = node.cities["stadt-1"].engine
    from datetime import timedelta
    e.life_day(node.sim_time + timedelta(days=1))
    couple = next(p for p in e.life.persons.values() if p.partner in e.life.persons)
    assert e.minds.get(couple.id).relations[couple.partner].kind == "partner"


def test_outcome_found_firm_needs_vacancy_and_money(full):
    node, sent = make_node(full, FakeLLM())
    st = node.cities["stadt-1"]
    c = st.engine.citizens[5]
    c.cash = 10_000_000
    decide(node, st, c.id, "found_firm")
    assert of(sent, m.T_FOUND_FIRM) == []                           # kein freier Platz: nur ein Vermerk
    assert any("Firma gründen" in t for t in st.engine.minds.get(c.id).memory.lines(st.engine.minds.now, 5))
    node.vacancies, node.min_capital = [{"firm": "firma-9"}], 100_000
    c2 = st.engine.citizens[6]
    c2.cash = 10_000_000
    decide(node, st, c2.id, "found_firm")
    found = of(sent, m.T_FOUND_FIRM)
    assert len(found) == 1 and found[0]["citizen"] == c2.id and found[0]["savings"] > 0


def test_outcome_job_change_quits_and_prefers_recommended_firm(full):
    node, sent = make_node(full, FakeLLM())
    st = node.cities["stadt-1"]
    e = st.engine
    st.labor_active = True
    c = e.citizens[2]
    c.employed, c.employer, c.wage = True, "firma-1", 300
    st.firm_ctx = {"firma-1": {"name": "A", "wage": 300}, "firma-2": {"name": "B", "wage": 500},
                   "firma-3": {"name": "C", "wage": 350}}
    decide(node, st, c.id, "job_change")
    assert of(sent, m.T_QUIT)[0]["ids"] == [c.id] and not c.employed
    assert st.prefer[c.id][0] == "firma-2"
    # die nächste Bewerbermeldung trägt die Empfehlung
    sent.clear()
    hh = {"balance": e.wallet_sum(), "holdings": {}, "open_orders": []}
    node._run_city(st, hh, {"balance": 0})
    people = of(sent, m.T_APPLY)[0]["people"]
    assert next(p for p in people if p["id"] == c.id)["prefer"] == "firma-2"


# --- 3. Master ------------------------------------------------------------------------------------------
def test_master_prefers_named_firm_when_matching(full, ledger):
    from virtualcompany.master.production import Production
    cfg = full
    prod = Production(ledger, cfg.recipes)
    for f in cfg.firms[:2]:
        ledger.ensure_account(f.id, f.name, "firm")
        prod.register(f.id, f.labor_per_tick, f.recipes)
    market = LaborMarket(ledger, cfg, prod)
    hi, lo = cfg.firms[0].id, cfg.firms[1].id
    city = cfg.cities[0].id
    market.post_jobs(hi, 1, 400, 1)
    market.post_jobs(lo, 1, 300, 1)
    market.apply(city, [{"id": 1, "min_wage": 100, "skill": 1.0, "prefer": lo},      # will zur schlechter zahlenden
                        {"id": 2, "min_wage": 100, "skill": 0.9}], 1)
    market.step(1)
    by = {c.cid: c.firm for c in market.contracts.values()}
    assert by == {1: lo, 2: hi}                                   # ohne prefer hätte Nr. 1 (geschickter) bei hi begonnen
    # Wunschfirma ohne freie Stelle oder zu geringer Lohn: normale Vermittlung
    market2 = LaborMarket(ledger, cfg, prod)
    market2.post_jobs(hi, 1, 400, 1)
    market2.post_jobs(lo, 1, 90, 1)
    market2.apply(city, [{"id": 1, "min_wage": 100, "skill": 1.0, "prefer": lo}], 1)
    market2.step(1)
    assert {c.cid: c.firm for c in market2.contracts.values()} == {1: hi}


def test_state_and_assignment_carry_max_citizens_recommendation(world):
    hw = {"cores": 8, "tokens_per_s": 12.0, "ram_free_gb": 16.0, "bench_source": "ollama"}
    w = world
    w.registry.touch("pc-aa", "stadtpc", hw, "aa:bb:cc:dd:ee:01")
    w.registry.touch("pc-bb", "ohnemessung", {}, "aa:bb:cc:dd:ee:02")
    from virtualcompany.common.thinkbudget import recommend_max_citizens
    want = recommend_max_citizens(hw, w.minutes_per_world_hour)
    snap = w.snapshot()
    mach = {x["machine"]: x for x in snap["machines"]}
    assert mach["pc-aa"]["max_citizens"] == want >= 1 and mach["pc-bb"]["max_citizens"] is None
    assert snap["think"]["max_citizens"]["pc-aa"] == want
    assert snap["minutes_per_world_hour"] == w.minutes_per_world_hour
    msg = w._assignment_message("pc-aa", w.slots()[0][0])
    assert msg["data"]["max_citizens"] == want and msg["data"]["minutes_per_world_hour"] == w.minutes_per_world_hour
    # langsamere Welt (mehr Echtminuten je Weltstunde) -> mehr Bürger je PC
    w.set_minutes_per_world_hour(10.0)
    assert w.snapshot()["think"]["max_citizens"]["pc-aa"] > want


def test_speed_endpoint_changes_clock_and_node_budget_live(config, broker, tmp_path):
    w = build_world(config, db_path=str(tmp_path / "w.sqlite"), broker=broker)
    client = create_app(w).test_client()
    r = client.post("/api/sim/speed", json={"minutes_per_world_hour": 2.0}).get_json()
    mpt = config.minutes_per_tick
    assert r["ok"] and r["minutes_per_world_hour"] == pytest.approx(2.0, rel=1e-3)
    assert w.ticks_per_second == pytest.approx(1 / (2.0 * mpt), rel=1e-3)      # Tick-Takt folgt dem Regler
    assert w.config.minutes_per_world_hour == pytest.approx(2.0, rel=1e-3)
    assert client.get("/api/state").get_json()["minutes_per_world_hour"] == pytest.approx(2.0, rel=1e-3)
    assert client.post("/api/sim/speed", json={"minutes_per_world_hour": 0}).status_code == 400
    assert client.post("/api/sim/speed", json={}).status_code == 400
    # Knoten bekommen den Wert mit dem Tick und rechnen ihr Budget neu
    node = CityNode(broker, config.cities[0].node, config, seed=3, llm=FakeLLM(), bench={"tokens_per_s": 20.0})
    node.start()
    w.step()
    b2 = node.thinker.budget_per_hour
    client.post("/api/sim/speed", json={"minutes_per_world_hour": 8.0})
    w.step()
    assert node.thinker.minutes_per_world_hour == pytest.approx(8.0, rel=1e-3) and node.thinker.budget_per_hour > b2
    w.ledger.close()


# --- 4. Steuer und Bürgergeld über die Zentralfirmen -----------------------------------------------------
def kinds(world):
    rows = world.ledger.query("SELECT kind, SUM(amount) AS s FROM transactions GROUP BY kind")
    return rows, {r["kind"]: int(r["s"]) for r in rows}


def run_world(cfg, routed, ticks=72):
    broker = MemoryBroker()
    w = build_world(cfg, db_path=":memory:", broker=broker)
    c = w.central
    c.wage_share = c.dividend_share = c.fee_cap = 0.0        # der Rückfluss der Zentralfirmen verändert die Salden (eigener Test)
    if not routed:
        w.labor.tax_router = None
        w.central.enabled = False
    attach_engine_nodes(broker, cfg, seed=5)
    for _ in range(ticks):
        w.step()
    return w


def test_tax_and_benefits_are_booked_via_finanzamt_and_harzbank_without_changing_the_result(full):
    a = run_world(full, routed=True)
    b = run_world(full, routed=False)
    rows, sums = kinds(a)
    _, sums_b = kinds(b)
    # Buchungen laufen durch die Zentralfirmen ...
    assert sums.get("tax", 0) > 0 and sums["tax"] == sums["tax_transfer"]
    assert sums.get("benefit", 0) > 0 and sums["benefit_in"] == sums["benefit"]
    fa, hz = a.central.firms["finanzamt"], a.central.firms["harzbank"]
    assert fa.stats["durchgeleitet"] == sums["tax"] and hz.stats["durchgeleitet"] == sums["benefit"]
    # ... und das Ergebnis der Städte und Firmen bleibt dasselbe wie ohne Umweg
    for c in full.cities:
        assert a.ledger.balance(c.id) == b.ledger.balance(c.id)
        assert a.ledger.balance(c.households_account) == b.ledger.balance(c.households_account)
    for f in full.firms:
        assert a.ledger.balance(f.id) == b.ledger.balance(f.id)
    # Ledger-Invariante: Summe aller Salden = 0, jedes Konto passt zu seinen Buchungen
    for w in (a, b):
        assert w.ledger.check_invariants() == [] and w.ledger.total_money() == 0


def test_ledger_transfer_via_is_atomic_and_keeps_middle_account(ledger):
    ledger.ensure_account("mitte", "Mitte", "central")
    before = ledger.balance("mitte")
    ledger.transfer_via("a", "mitte", "b", 4000, "tax", "tax_transfer", "t")
    assert ledger.balance("mitte") == before and ledger.balance("a") == 6000 and ledger.balance("b") == 14000
    with pytest.raises(Exception):
        ledger.transfer_via("a", "mitte", "b", 10**9)
    assert ledger.balance("a") == 6000 and ledger.balance("mitte") == before
    assert ledger.check_invariants() == [] and ledger.total_money() == 0


# --- 5. Firmen-Knoten --------------------------------------------------------------------------------------
class StubStrategist:
    name = "stub-modell"

    def __init__(self, fail=False):
        self.fail, self.threads = fail, []

    def review(self, ctx):
        from virtualcompany.firm.strategy import Review
        self.threads.append(threading.current_thread().name)
        if self.fail:
            raise RuntimeError("Modell weg")
        return Review(note="vom Modell", source="modell")


def firm_node(cfg, strat, llm, bench):
    from virtualcompany.firm.node import FirmNode
    node = FirmNode(MemoryBroker(), cfg.firms[0], cfg, strategist=strat, llm=llm, bench=bench)
    node.start()
    return node


def wait_review(node):
    for _ in range(200):
        node.think_step()
        if node._review_result is not None:
            return
        time.sleep(0.02)


def test_firm_review_runs_via_thinker_in_background_and_falls_back_to_rules(full):
    from virtualcompany.firm.strategy import FirmContext
    ctx = FirmContext(tick=1, firm_id=full.firms[0].id, firm_name="F", balance=10**6, holdings={}, capacity=5,
                      utilization=0.5, allowed=list(full.firms[0].recipes), prices={}, market={}, sales_rate={},
                      sell_through={}, profit_day=0, wage=300)
    strat = StubStrategist()
    node = firm_node(full, strat, FakeLLM(), {"tokens_per_s": 60.0})
    node._start_review(ctx)
    wait_review(node)
    assert node._review_result.note == "vom Modell" and strat.threads == ["denker"]
    node.stop()
    # Modellfehler: Regel-Rückblick
    node = firm_node(full, StubStrategist(fail=True), FakeLLM(), {"tokens_per_s": 60.0})
    node._start_review(ctx)
    wait_review(node)
    assert node._review_result is not None and node._review_result.source == "regeln"
    node.stop()
    # kein Budget (schnelle Welt): sofort Regel, das Modell wird nicht gefragt
    strat3 = StubStrategist()
    node = firm_node(full, strat3, FakeLLM(), {"tokens_per_s": 0.0})
    node._start_review(ctx)
    node.think_step()
    assert node._review_result is not None and node._review_result.source == "regeln" and strat3.threads == []
