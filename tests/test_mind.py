import json
from datetime import datetime

import pytest

from virtualcompany.city.engine import CityEngine
from virtualcompany.city.memory import Memory
from virtualcompany.city.mind import CityMind, Mind, Rumor, decision_score
from virtualcompany.common import persona as pm

NOON = datetime(2027, 1, 1, 12)


@pytest.fixture
def engine(config):
    e = CityEngine(config.cities[0], config, seed=7)
    e.init_wealth(config.cities[0].households_capital)
    return e


class FakeLLM:
    def __init__(self, reply="kuendigen", fail=False):
        self.reply, self.fail, self.calls = reply, fail, []

    def chat(self, messages, json_mode=True):
        self.calls.append(messages)
        if self.fail:
            raise RuntimeError("weg")
        return self.reply


def days(e, n):
    for _ in range(n):
        for _ in range(int(24 * 60 / e.config.minutes_per_tick)):
            e.tick_needs(NOON)
        e.day_reset()


# --- Gedächtnis ---------------------------------------------------------------------------------
def test_memory_fades_and_condenses_into_diary():
    m = Memory()
    for i in range(5):
        m.add(i, "streit", f"Streit {i}", importance=0.2, valence=-0.5)
    m.add(5, "arbeit", "Neue Stelle", importance=0.9, valence=0.6)
    m.consolidate(24 * 60)                       # 60 Tage später
    kinds = [e.kind for e in m.events]
    assert "streit" not in kinds                 # Unwichtiges ist verblasst
    assert any(d.kind == "streit" and d.n == 5 for d in m.diary)
    assert "5× Streit" in m.diary_lines()[0]


def test_memory_is_bounded_and_important_survives():
    m = Memory(max_events=10, max_diary=5)
    m.add(0, "arbeit", "Das Wichtige", importance=1.0)
    for i in range(200):
        m.add(i + 1, "sonst", f"x{i}", importance=0.3)
        m.add(i + 1, "freude", f"y{i}", importance=0.3)
    assert len(m.events) <= 10 + 1
    assert len(m.diary) <= 5
    assert any(e.text == "Das Wichtige" for e in m.events)


def test_recall_prefers_strong_recent():
    m = Memory()
    m.add(0, "sonst", "alt unwichtig", 0.2)
    m.add(100, "sonst", "neu wichtig", 0.8)
    assert m.recall(110, 1)[0].text == "neu wichtig"


# --- Persönlichkeit, Gefühle, Beziehungen ---------------------------------------------------------
def test_minds_differ_and_are_deterministic(engine):
    a = Mind.generate(1, "s", 1.0)
    assert a.to_state() == Mind.generate(1, "s", 1.0).to_state()
    assert len({tuple(Mind.generate(i, "s").traits.values()) for i in range(1, 30)}) > 20
    assert all(0 <= v <= 1 for v in a.traits.values()) and a.goals and a.dreams


def test_events_move_emotions():
    m = Mind(1)
    f0, a0 = m.emotions["freude"], m.emotions["aerger"]
    m.remember(0, "freude", "Geschenk", 0.8, 0.9)
    m.remember(0, "streit", "Krach", 0.8, -0.9)
    assert m.emotions["freude"] > f0 and m.emotions["aerger"] > a0


def test_relations_grow_into_friendship_and_enmity():
    m = Mind(1)
    for t in range(6):
        m.interact(2, t, 0.9, "kollege")
    assert m.relations[2].kind == "freund" and m.relations[2].affection > 45
    for t in range(8):
        m.interact(3, t, -1.0)
    assert m.relations[3].kind == "feind" and m.relations[3].trust < 30
    m.relation(4, "familie").affection = 50
    m.interact(4, 1, -1.0)
    assert m.relations[4].kind == "familie"       # Familie wird nie zum Feind


def test_rumor_belief_depends_on_trust_and_shifts_opinion():
    m = Mind(1)
    m.relation(2, "freund").trust = 95
    r = Rumor("r1", "Die Bäckerei zahlt schlecht", "firma:baeckerei", -1.0, 0.2, source=2)
    assert m.hear_rumor(r, 5)
    assert m.opinions["firma:baeckerei"] < 0
    assert not m.hear_rumor(r, 6)                 # dasselbe Gerücht nicht doppelt
    cold = Mind(3)
    cold.traits["vertraeglichkeit"] = 0.1
    cold.traits["gewissenhaftigkeit"] = 0.9
    assert not cold.hear_rumor(Rumor("r2", "x", "stadt", -1.0, 1.0, source=99), 0)


# --- Engine-Integration -----------------------------------------------------------------------------
def test_engine_runs_days_and_builds_minds(engine):
    days(engine, 3)
    assert len(engine.minds.minds) == len(engine.citizens)
    assert any(m.relations for m in engine.minds.minds.values())
    assert all(len(m.memory.events) <= 40 for m in engine.minds.minds.values())
    assert all(0 <= v <= 100 for m in engine.minds.minds.values() for v in m.emotions.values())


def test_job_loss_is_remembered_and_changes_opinion(engine):
    c = engine.citizens[0]
    firm = engine.config.firms[0].id
    engine.set_employment({}, {})
    engine.minds.on_day()                         # erste Beobachtung: ohne Arbeit
    engine.set_employment({c.id: firm}, {c.id: engine.config.reference_wage // 3})
    engine.minds.on_day()
    engine.set_employment({}, {})
    engine.minds.on_day()
    texts = [e.text for e in engine.minds.get(c.id).memory.events]
    assert any("Neue Stelle" in t for t in texts) and any("verloren" in t for t in texts)
    assert f"firma:{firm}" in engine.minds.get(c.id).opinions


def test_persona_uses_memory_feelings_relations(engine):
    c = engine.citizens[0]
    mm = engine.minds
    mm.get(c.id).remember(mm.now, "freude", "Ich habe im Lotto gewonnen", 0.9, 0.9)
    mm.relate(c.id, engine.citizens[1].id, "partner")
    p = engine.persona(c, NOON, "Lindenfeld")
    assert any("Lotto" in f for f in p.facts)
    assert any(engine.citizens[1].name in f for f in p.facts)
    assert "Lotto" in pm.rule_answer(p, "Woran erinnerst du dich?")
    assert engine.citizens[1].name in pm.rule_answer(p, "Wer ist dein Partner?")
    assert "fühle" in pm.rule_answer(p, "Wie fühlst du dich?")
    assert "Lotto" in "\n".join(m["content"] for m in pm.llm_prompt(p, "Was ist passiert?", [], "Montag"))


# --- Entscheidungen ---------------------------------------------------------------------------------
def test_decision_request_has_compact_prompt_and_fallback(engine):
    c = engine.citizens[0]
    req = engine.minds.request(c.id, "loan")
    msgs = req.llm_prompt()
    assert msgs[0]["role"] == "system" and "kredit" in msgs[1]["content"]
    assert len(msgs[1]["content"]) < 900
    assert req.fallback in req.options


def test_rule_fallback_without_llm_resolves_everything(engine):
    c = engine.citizens[0]
    engine.minds.request(c.id, "found_firm")
    engine.minds.on_tick(NOON)                    # kein Modell: Regel entscheidet sofort
    assert not engine.minds.pending
    assert engine.minds.outcomes and engine.minds.outcomes[0].source == "regeln"


def test_llm_budget_and_fallback(engine):
    mm = engine.minds
    ids = [c.id for c in engine.citizens[:4]]
    for i in ids:
        mm.request(i, "job_change")
    llm = FakeLLM("Ich würde kuendigen")
    used = mm.think(llm, budget=2)
    assert used == 2 and len(llm.calls) == 2
    assert len(mm.pending) == 2                   # Rest wartet auf Budget
    assert [o.source for o in mm.outcomes] == ["modell", "modell"]
    mm.engine.clock += 24 * 60 // engine.config.minutes_per_tick * 3      # 3 Tage später: Wartezeit vorbei
    mm.think(llm, budget=0)
    assert not mm.pending and mm.outcomes[-1].source == "regeln"
    assert all(o.choice in ("bleiben", "kuendigen") for o in mm.outcomes)


def test_llm_garbage_or_error_falls_back(engine):
    mm = engine.minds
    mm.request(engine.citizens[0].id, "loan")
    mm.think(FakeLLM("keine Ahnung blabla"), budget=1)
    assert mm.outcomes[0].source == "regeln"
    mm.request(engine.citizens[1].id, "loan")
    mm.think(FakeLLM(fail=True), budget=1)
    assert mm.outcomes[1].source == "regeln"


def test_scores_follow_personality(engine):
    sit = {"employed": True, "employer": "f", "wage_rel": 1.0, "poor": False, "desperate": False,
           "cash_days": 100, "mood": 60}
    happy, angry = Mind(1), Mind(2)
    angry.opinions["firma:f"] = -0.8
    angry.emotions["aerger"] = 80
    assert decision_score("job_change", angry, sit) > 0.6 > decision_score("job_change", happy, sit)
    assert decision_score("child", happy, sit) == 0.0           # ohne Partner kein Kinderwunsch
    happy.relations[9] = type(happy.relation(9, "partner"))("partner", 90, 90)
    happy.values["familie"] = 0.9
    assert decision_score("child", happy, sit) > 0.65


def test_quit_decision_reaches_node_hook(engine):
    c = engine.citizens[0]
    engine.set_employment({c.id: engine.config.firms[0].id}, {c.id: 100})
    req = engine.minds.request(c.id, "job_change")
    engine.minds.resolve(req, "kuendigen")
    assert engine.minds.quitters() == [c.id]
    assert not c.employed and engine.minds.quitters() == []


def test_trust_request_with_subject(engine):
    a, b = engine.citizens[0], engine.citizens[1]
    engine.minds.relate(a.id, b.id, "freund", 60, 90)
    req = engine.minds.ask_trust(a.id, b.id, "Die Bank geht pleite", 0.6)
    assert b.name in req.question and req.fallback == "vertrauen"


# --- Serialisierung ---------------------------------------------------------------------------------
def test_state_roundtrip_is_json_and_lossless(engine, config):
    days(engine, 3)
    engine.minds.request(engine.citizens[0].id, "loan")
    engine.minds.llm = FakeLLM()
    state = json.loads(json.dumps(engine.minds.to_state()))
    fresh = CityEngine(config.cities[0], config, seed=7)
    fresh.minds.from_state(state)
    assert json.loads(json.dumps(fresh.minds.to_state())) == state
    assert len(fresh.minds.pending) == len(engine.minds.pending)
