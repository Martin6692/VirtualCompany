from virtualcompany.common import messages as m
from virtualcompany.demo import attach_demo_nodes
from virtualcompany.master.app import create_app
from virtualcompany.master.bootstrap import build_world


def send(broker, sender, typ, data):
    broker.publish(m.CH_INBOX, m.make_message(typ, sender, data))


def collect(broker, node):
    box = []
    broker.subscribe(m.ch_reply(node), lambda ch, msg: box.append(msg))
    return box


def test_setup_gives_start_capital_once(world, config, broker, tmp_path):
    firm = config.firms[0]
    assert world.ledger.balance(firm.id) == firm.start_capital
    assert world.ledger.check_invariants() == []
    # Neustart mit derselben Datenbank: kein zweites Startkapital
    world.ledger.close()
    w2 = build_world(config, db_path=str(tmp_path / "welt.sqlite"), broker=broker)
    assert w2.ledger.balance(firm.id) == firm.start_capital
    w2.ledger.close()


def test_produce_sell_buy_via_messages(world, config, broker):
    firm, city = config.firms[0], config.cities[0]
    fbox, cbox = collect(broker, firm.node), collect(broker, city.node)

    send(broker, firm.node, m.T_PRODUCE, {"account": firm.id, "recipe": "getreide_anbau", "runs": 1})
    assert fbox[-1]["data"]["ok"] is True
    assert world.ledger.quantity(firm.id, "getreide") == 20

    # Ohne Mehl kein Brot
    send(broker, firm.node, m.T_PRODUCE, {"account": firm.id, "recipe": "brot_backen", "runs": 1})
    assert fbox[-1]["data"]["ok"] is False

    send(broker, firm.node, m.T_PRODUCE, {"account": firm.id, "recipe": "mehl_mahlen", "runs": 1})
    send(broker, firm.node, m.T_PRODUCE, {"account": firm.id, "recipe": "brot_backen", "runs": 1})
    assert world.ledger.quantity(firm.id, "brot") == 20

    send(broker, firm.node, m.T_ORDER, {"account": firm.id, "good": "brot", "side": "sell", "qty": 20, "limit": 240})
    send(broker, city.node, m.T_ORDER, {"account": city.households_account, "good": "brot", "side": "buy",
                                        "qty": 15, "limit": 260})
    world.step()
    assert world.ledger.quantity(city.households_account, "brot") == 15
    assert any(x["type"] == m.T_FILL for x in fbox)
    assert any(x["type"] == m.T_ACCOUNTS for x in cbox)
    assert world.ledger.check_invariants() == []


def test_labor_limit(world, config, broker):
    firm = config.firms[0]
    box = collect(broker, firm.node)
    send(broker, firm.node, m.T_PRODUCE, {"account": firm.id, "recipe": "getreide_anbau",
                                          "runs": firm.labor_per_tick})  # braucht 2x so viel
    assert box[-1]["data"]["ok"] is False
    assert "Arbeitskraft" in box[-1]["data"]["error"]


def test_foreign_account_is_forbidden(world, config, broker):
    firm, city = config.firms[0], config.cities[0]
    box = collect(broker, city.node)
    send(broker, city.node, m.T_TRANSFER, {"from": firm.id, "to": city.id, "amount": 100})
    assert box[-1]["data"]["ok"] is False
    assert world.ledger.balance(firm.id) == firm.start_capital


def test_ideas(world, config, broker):
    firm = config.firms[0]
    box = collect(broker, firm.node)
    send(broker, firm.node, m.T_IDEA, {"account": firm.id, "kind": "new_product", "title": "Gold", "recipe": "gold"})
    assert box[-1]["data"]["accepted"] is False
    before = world.production.capacity(firm.id)
    send(broker, firm.node, m.T_IDEA, {"account": firm.id, "kind": "investment", "title": "Zweiter Ofen", "labor": 2})
    assert box[-1]["data"]["accepted"] is True
    assert world.production.capacity(firm.id) == before + 2
    assert world.ledger.balance(firm.id) == firm.start_capital - 2 * config.investment_cost_per_labor
    assert world.ledger.check_invariants() == []


def test_paused_node_is_blocked(world, config, broker):
    firm = config.firms[0]
    box = collect(broker, firm.node)
    world.control_node(firm.node, "pause")
    send(broker, firm.node, m.T_PRODUCE, {"account": firm.id, "recipe": "getreide_anbau"})
    assert box[-1]["data"]["ok"] is False
    world.control_node(firm.node, "resume")
    send(broker, firm.node, m.T_PRODUCE, {"account": firm.id, "recipe": "getreide_anbau"})
    assert box[-1]["data"]["ok"] is True


def test_state_order_event(world):
    ev = world.trigger_event("staatsauftrag")
    assert ev["notes"]
    assert any(o.account == "system:staat" for o in world.market.open_orders())


def test_demo_economy_runs_and_keeps_money_consistent(world, config, broker):
    attach_demo_nodes(broker, config)
    for _ in range(72):
        world.step()
    city = config.cities[0]
    firm = config.firms[0]
    assert world.market.prices()["brot"] > 0
    assert world.ledger.balance(firm.id) != firm.start_capital  # es wurde gehandelt/gezahlt
    assert world.ledger.transactions(5, account=city.households_account)
    assert world.ledger.check_invariants() == []


def test_web_api(world, config):
    client = create_app(world).test_client()
    assert client.get("/").status_code == 200
    assert client.get("/firma/1").status_code == 200
    assert client.get("/stadt/1").status_code == 200
    assert client.get("/firma/99").status_code == 404
    state = client.get("/api/state").get_json()
    assert state["firms"][0]["id"] == config.firms[0].id
    assert client.post("/api/world/step").get_json()["tick"] == 1
    assert client.post("/api/world/start").get_json()["running"] is True
    assert client.post("/api/world/step").status_code == 400
    assert client.post("/api/world/speed", json={"ticks_per_second": 999}).get_json()["ticks_per_second"] == 50
    assert client.post("/api/events", json={"kind": "krise"}).get_json()["ok"] is True
    assert client.post("/api/events", json={"kind": "unbekannt"}).status_code == 400
    assert client.post(f"/api/nodes/{config.firms[0].node}/pause").get_json()["ok"] is True
    assert client.get("/api/view/firm/firma-1").get_json()["entity"]["paused"] is True
    assert client.get("/api/logs").get_json()
