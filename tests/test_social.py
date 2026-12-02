"""Gespräche untereinander: Begegnungen, Gerüchte, Jobtipps, Protokoll, Städte, Speicherstand."""

import json
from dataclasses import replace
from datetime import datetime, timedelta

from virtualcompany.city.social import SocialConfig, SocialEngine
from virtualcompany.common import messages as m
from virtualcompany.engine import attach_engine_nodes
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker

T0 = datetime(2026, 12, 2, 10, 0)


class P:
    def __init__(self, i, name, employer=""):
        self.id, self.name = i, name
        self.employed, self.employer = bool(employer), employer
        self.needs = {"freizeit": 50.0}
        self.memories = []

    def remember(self, text, importance):
        self.memories.append((text, importance))


def town(n=30, jobs=10):
    return [P(i + 1, f"Bürger{i + 1} Familie{i % 6}", "f1" if i < jobs else "") for i in range(n)]


CTX = {"firms": {"f1": {"name": "Bäckerei", "boss": "Frau Brot", "wage": 120, "hiring": True},
                 "f2": {"name": "Hof", "boss": "Herr Korn", "wage": 80, "hiring": True}}}


def run(eng, people, ticks=200, ctx=CTX, start=T0):
    for t in range(ticks):
        eng.step(t, start + timedelta(minutes=30 * t), people, ctx)


def test_meetings_use_all_kinds_and_write_logs():
    eng, people = SocialEngine("s1", "Stadt", seed=1), town()
    run(eng, people)
    kinds = {e["kind"] for p in people for e in eng.ps(p.id).log}
    assert {"nachbar", "kollege", "familie"} <= kinds
    assert eng.stats["talks"] > 100
    assert all(len(eng.ps(p.id).log) <= 30 for p in people)
    assert any(p.memories for p in people)        # Schnittstelle remember wird genutzt


def test_nobody_talks_at_night_and_budget_caps():
    eng, people = SocialEngine("s1", "Stadt", seed=1, config=SocialConfig(max_meetings=3)), town()
    assert eng.step(0, datetime(2026, 12, 2, 2, 0), people, CTX) == 0
    assert eng.step(1, datetime(2026, 12, 2, 12, 0), people, CTX) <= 3


def test_works_without_mind_interface():
    class Bare:
        def __init__(self, i):
            self.id, self.name, self.employed, self.employer = i, f"X{i} Y", False, ""
    eng, people = SocialEngine("s1", "S", seed=2), [Bare(i) for i in range(1, 12)]
    run(eng, people, 100)
    assert eng.stats["talks"] > 0


def test_uses_person_relations_when_present():
    people = town(10)
    for p in people:
        p.relations = {}
    eng = SocialEngine("s1", "S", seed=3)
    run(eng, people, 100)
    assert any(p.relations for p in people) and not any(eng.ps(p.id).rel for p in people)


def test_rumor_spreads_distorts_and_fades():
    eng, people = SocialEngine("s1", "S", seed=4, config=SocialConfig(meet_share=0.3)), town(40)
    r = eng.new_rumor("firm", "f1", "Bäckerei", -1, 1, truth=1.0, origin="Bürger1")
    eng.hear(people[0], r, 1.0)
    run(eng, people, 80)
    assert sum(1 for p in people if eng.ps(p.id).beliefs) > 5
    assert eng.stats["distorted"] > 0
    assert any(x.truth < 1.0 for x in eng.rumors.values())
    for d in range(1, 40):                       # Verblassen
        eng._new_day(eng.day + d, people, {}, 0)
    assert not any(eng.ps(p.id).beliefs for p in people)


def test_rumor_changes_opinion_and_text():
    eng, p = SocialEngine("s1", "S", seed=5), P(1, "A B")
    r = eng.new_rumor("firm", "f2", "Hof", -1, 2)
    eng.hear(p, r, 0.9)
    assert eng.ps(1).opinions["firm:f2"] < 0
    assert "Hof" in r.text() and "schlecht" in r.text()


def test_job_tip_leads_to_application_and_quit():
    eng = SocialEngine("s1", "S", seed=6)
    worker, jobless = P(1, "Ann Arbeit", "f1"), P(2, "Bob Los")
    for _ in range(30):
        eng._tip_talk(0, worker, jobless, "freund", CTX, {"f1": [worker]})
    hint = eng.application_hint(jobless)
    assert hint["prefer"] == "f1" and hint["wage_factor"] < 1.0
    assert eng.stats["tips"] > 0
    eng.ps(1).opinions["firm:f1"] = -0.5          # unzufrieden + Tipp für andere Firma -> Kündigung
    eng.ps(1).leads["f2"] = 0.8
    changed = set()
    for _ in range(20):
        changed |= set(eng.job_changers([worker, jobless], CTX))
    assert changed == {1}


def test_important_talks_use_llm_with_budget_and_fallback():
    class LLM:
        calls = 0

        def chat(self, messages, json_mode=True):
            LLM.calls += 1
            assert json_mode is False
            return "Ein dramatischer Streit."

    eng, people = SocialEngine("s1", "S", seed=7, config=SocialConfig(llm_per_day=3), llm=LLM()), town()
    run(eng, people, 40)
    assert 0 < LLM.calls <= 3
    assert any(e["source"] == "modell" for p in people for e in eng.ps(p.id).log)

    class Broken:
        def chat(self, *a, **k):
            raise RuntimeError("aus")

    eng2 = SocialEngine("s1", "S", seed=7, llm=Broken())
    run(eng2, town(), 40)
    assert eng2.stats["talks"] > 0 and eng2.stats["llm"] == 0


def test_quarrel_hurts_and_friendship_grows():
    eng, a, b = SocialEngine("s1", "S", seed=8), P(1, "A X"), P(2, "B Y")
    eng._finish(1, T0, a, b, "nachbar", "streit", "Streit", "regeln", -0.18, 0.7)
    assert eng.affinity(a, b) < 0 and eng.mood_bonus(1) < 0
    for _ in range(12):
        eng._finish(1, T0, a, b, "freund", "privat", "nett", "regeln", 0.06, 0.3)
    assert eng.affinity(a, b) > 0


def test_summary_for_chat_answer():
    eng, a, b = SocialEngine("s1", "S", seed=9), P(1, "Anna Berger"), P(2, "Ben Jung")
    assert "niemandem" in eng.talk_summary(1)
    eng._finish(1, T0, a, b, "nachbar", "gerücht", "Gerücht erzählt", "regeln", 0.02, 0.2)
    s = eng.talk_summary(1)
    assert "Ben Jung" in s and "Gerücht" in s
    assert eng.talk_facts(1)[0].startswith("Gespräch")


def test_cross_city_gossip_roundtrip():
    a = SocialEngine("s1", "A", seed=10, config=SocialConfig(meet_share=0.4, travel_chance=1.0))
    b = SocialEngine("s2", "B", seed=11)
    pa, pb = town(30), town(10)
    r = a.new_rumor("firm", "f1", "Bäckerei", -1, 3, hops=1)
    a.hear(pa[0], r, 1.0)
    run(a, pa, 60)
    items = a.take_outbox()
    assert items and items[0]["from_city"] == "s1"
    assert b.receive_gossip(json.loads(json.dumps(items)), pb, 5, T0) >= 1
    assert any(e["kind"] == "ferne" for p in pb for e in b.ps(p.id).log)
    assert a.receive_gossip(items, pa, 5, T0) == 0      # eigene Gerüchte kommen nicht zurück


def test_state_roundtrip():
    eng, people = SocialEngine("s1", "S", seed=12), town()
    run(eng, people, 60)
    state = json.loads(json.dumps(eng.to_state()))
    eng2 = SocialEngine("s1", "S", seed=99)
    eng2.from_state(state)
    assert eng2.to_state() == eng.to_state()
    # gleicher Zufallsstand: beide laufen identisch weiter
    p1, p2 = town(), town()
    later = T0 + timedelta(days=2)
    run(eng, p1, 20, start=later)
    run(eng2, p2, 20, start=later)
    assert eng.to_state() == eng2.to_state()


def test_master_forwards_gossip_between_cities(config):
    c0 = config.cities[0]
    config = replace(config, cities=tuple(config.cities) + (replace(c0, id="stadt-2", name="Zweitstadt"),))
    broker = MemoryBroker()
    world = build_world(config, db_path=":memory:", broker=broker)
    attach_engine_nodes(broker, config, seed=1, answer_async=False)
    got = []
    cities = config.cities
    src = cities[0]
    for c in cities[1:]:
        broker.subscribe(m.ch_reply(c.node),
                         lambda _ch, msg: got.append(msg) if msg["type"] == m.T_GOSSIP else None)
    world.start()
    world.step()
    item = {"rumor": {"id": 1, "subject": "firm", "subject_id": "x", "subject_name": "X", "sign": -1,
                      "intensity": 2, "truth": 1.0}, "from_name": "Anna"}
    broker.publish(m.CH_INBOX, m.make_message(m.T_GOSSIP, src.node, {"from_city": src.id, "items": [item]}))
    assert got and all(g["data"]["from_city"] == src.id for g in got)
    assert {g["data"]["to_city"] for g in got} >= {c.id for c in cities[1:]}
    world.ledger.close()


def test_city_node_answers_what_was_talked_about(config):
    broker = MemoryBroker()
    world = build_world(config, db_path=":memory:", broker=broker)
    nodes = attach_engine_nodes(broker, config, seed=1, answer_async=False)
    world.start()
    city = config.cities[0]
    for _ in range(150):
        world.step()
    node = next(n for n in (nodes.values() if isinstance(nodes, dict) else nodes)
                if city.id in getattr(n, "cities", {}))
    st = node.cities[city.id]
    assert st.social.stats["talks"] > 0
    pid = next(c.id for c in st.engine.citizens if st.social.recent(c.id))
    world.ask(city.node, f"b.{city.id}.{pid}", "Worüber hast du zuletzt gesprochen?")
    text = world.conversation(city.node, f"b.{city.id}.{pid}")["messages"][-1]["text"]
    assert "Zuletzt habe ich mit" in text
    node.restore_social(json.loads(json.dumps(node.social_state())))
    world.ledger.close()
