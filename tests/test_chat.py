"""Gespräche mit Personen: Persona, Antworten (Modell und Regeln), Weiterleitung über den Master."""

from datetime import datetime

import pytest

from virtualcompany.city.node import CityNode
from virtualcompany.common import persona as pm
from virtualcompany.common.persona import Persona
from virtualcompany.engine import attach_engine_nodes
from virtualcompany.master.app import create_app
from virtualcompany.master.bootstrap import build_world
from virtualcompany.master.broker import MemoryBroker


class FakeLLM:
    def __init__(self, reply="Ich backe gerade Brot.", fail=False):
        self.reply, self.fail, self.calls = reply, fail, []

    def chat(self, messages, json_mode=True):
        self.calls.append((messages, json_mode))
        if self.fail:
            raise RuntimeError("Ollama nicht erreichbar")
        return self.reply


def person():
    return Persona("b.stadt-1.1", "Anna Berger", "Bürger von Lindenfeld", "Brot essen",
                   ["Mein Geld: 12,00 €."], {"geld": "Ich habe 12,00 €.", "tun": "Ich esse gerade Brot."})


def test_rule_answers_follow_topics():
    p = person()
    assert pm.rule_answer(p, "Was machst du gerade?") == "Ich esse gerade Brot."
    assert "12,00" in pm.rule_answer(p, "Wie viel Geld hast du?")
    assert "Anna Berger" in pm.rule_answer(p, "Blablabla")
    both = pm.rule_answer(p, "Was machst du gerade und wie viel Geld hast du?")
    assert "Brot" in both and "12,00" in both


def test_llm_gets_only_facts_and_plain_text_mode():
    llm = FakeLLM("Mir geht's gut.")
    text, src = pm.answer(person(), "Wie geht's?", [("Hallo", "Hi")], "Montag, 12:00 Uhr", llm)
    assert (text, src) == ("Mir geht's gut.", "modell")
    messages, json_mode = llm.calls[0]
    assert json_mode is False
    flat = " ".join(m["content"] for m in messages)
    assert "Mein Geld: 12,00 €." in flat and "Hallo" in flat and "Erfinde keine Zahlen" in flat


def test_llm_failure_falls_back_to_rules():
    text, src = pm.answer(person(), "Was machst du?", [], "12:00", FakeLLM(fail=True))
    assert src == "regeln" and text == "Ich esse gerade Brot."
    assert pm.answer(person(), "Was machst du?", [], "12:00", None)[1] == "regeln"


def test_answer_is_cleaned_and_limited():
    text, _ = pm.answer(person(), "x", [], "12:00", FakeLLM("a\n\n  b " + "z" * 2000))
    assert "\n" not in text and len(text) <= pm.MAX_ANSWER


@pytest.fixture
def live(config):
    broker = MemoryBroker()
    world = build_world(config, db_path=":memory:", broker=broker)
    nodes = attach_engine_nodes(broker, config, seed=1, answer_async=False)
    world.start()
    for _ in range(30):
        world.step()
    yield world, nodes, broker
    world.ledger.close()


def test_ask_a_citizen_through_the_master(live, config):
    world, _nodes, _b = live
    city, node = config.cities[0], config.cities[0].node
    world.ask(node, f"b.{city.id}.3", "Was machst du gerade?")
    conv = world.conversation(node, f"b.{city.id}.3")
    assert [m["role"] for m in conv["messages"]] == ["user", "agent"] and not conv["pending"]
    assert conv["messages"][1]["text"] and conv["messages"][1]["source"] == "regeln"
    assert conv["messages"][1]["activity"]


def test_ask_the_chef_with_a_model(config):
    broker = MemoryBroker()
    world = build_world(config, db_path=":memory:", broker=broker)
    llm = FakeLLM("Wir backen gerade Brot und sind zufrieden.")
    attach_engine_nodes(broker, config, seed=1, llm=llm, answer_async=False)
    world.start()
    for _ in range(5):
        world.step()
    firm = config.firms[0]
    world.ask(firm.node, "chef", "Wie läuft die Firma?")
    last = world.conversation(firm.node, "chef")["messages"][-1]
    assert last["source"] == "modell" and "Brot" in last["text"]
    facts = llm.calls[-1][0][1]["content"]
    assert firm.name in facts and "Kontostand" in facts


def test_ask_a_worker_and_unknown_people(live, config):
    world, nodes, _b = live
    firm = config.firms[0]
    world.ask(firm.node, "mitarbeiter-1", "Was tust du?")
    assert world.conversation(firm.node, "mitarbeiter-1")["messages"][-1]["role"] == "agent"
    world.ask(firm.node, "gespenst", "Hallo?")
    assert "niemanden" in world.conversation(firm.node, "gespenst")["messages"][-1]["text"]
    world.ask(config.cities[0].node, "b.stadt-1.99999", "Hallo?")
    assert "niemanden" in world.conversation(config.cities[0].node, "b.stadt-1.99999")["messages"][-1]["text"]


def test_ask_validation_and_offline(live, config):
    world, _n, _b = live
    with pytest.raises(ValueError):
        world.ask(config.firms[0].node, "chef", "  ")
    with pytest.raises(ValueError):
        world.ask(config.firms[0].node, "chef", "x" * 600)
    with pytest.raises(KeyError):
        world.ask("gibt-es-nicht", "chef", "Hallo?")
    world.nodes[config.firms[0].node].last_seen = 0
    with pytest.raises(ConnectionError):
        world.ask(config.firms[0].node, "chef", "Hallo?")


def test_node_cannot_answer_for_another_node(live, config):
    from virtualcompany.common import messages as m
    world, _n, broker = live
    firm, city = config.firms[0], config.cities[0]
    world.ask(city.node, f"b.{city.id}.1", "Hallo?")
    world._pending_asks["x1"] = (city.node, f"b.{city.id}.1", 10**12)
    broker.publish(m.CH_INBOX, m.make_message(m.T_ANSWER, firm.node, {"ask_id": "x1", "text": "gefälscht"}))
    texts = [x["text"] for x in world.conversation(city.node, f"b.{city.id}.1")["messages"]]
    assert "gefälscht" not in texts


def test_citizen_activity_follows_the_clock(config):
    from virtualcompany.city.engine import CityEngine
    e = CityEngine(config.cities[0], config, seed=1)
    c = e.citizens[0]
    c.employed, c.employer = True, config.firms[0].id
    assert e.activity(c, datetime(2027, 1, 4, 3)) == "schlafen"
    assert "arbeiten bei" in e.activity(c, datetime(2027, 1, 4, 10))      # Montag
    c.employed = False
    assert e.activity(c, datetime(2027, 1, 4, 10)) == "Arbeit suchen"
    e.clock = 5
    c.doing, c.doing_tick = "Brot essen", 5
    assert e.activity(c, datetime(2027, 1, 4, 10)) == "Brot essen"


def test_http_api_roundtrip(live, config):
    world, _n, _b = live
    client = create_app(world).test_client()
    node = config.cities[0].node
    r = client.post("/api/ask", json={"node": node, "agent": f"b.{config.cities[0].id}.2", "question": "Wie geht es dir?"})
    assert r.status_code == 200 and r.get_json()["ok"]
    conv = client.get(f"/api/chat?node={node}&agent=b.{config.cities[0].id}.2").get_json()
    assert len(conv["messages"]) == 2
    assert client.post("/api/ask", json={"node": "nix", "agent": "chef", "question": "?"}).status_code == 404
    assert client.post("/api/ask", json={"node": node, "agent": "chef"}).status_code == 400


def test_people_cards_are_reported(live, config):
    world, _n, _b = live
    snap = world.snapshot()
    firm = snap["firms"][0]["status"]["people"]
    assert firm[0]["agent"] == "chef" and all(p["activity"] for p in firm)
    city = snap["cities"][0]["status"]["people"]
    assert len(city) == 10 and city[0]["agent"].startswith("b.")
