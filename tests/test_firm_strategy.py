import json

import pytest

from virtualcompany.firm.memory import FirmMemory
from virtualcompany.firm.strategy import FirmContext, OllamaStrategist, RuleStrategist


def ctx(config, **kw):
    base = dict(tick=48, firm_id="firma-1", firm_name="Test", balance=2_000_000, holdings={}, capacity=6,
                utilization=0.5, allowed=["brot_backen"], prices={g: x.base_price for g, x in config.goods.items()},
                market={}, sales_rate={"brot": 10.0}, sell_through={"brot": 0.5}, profit_day=1000, wage=250)
    base.update(kw)
    return FirmContext(**base)


def test_rules_invest_when_full_and_selling(config):
    r = RuleStrategist(config).review(ctx(config, utilization=0.95, sell_through={"brot": 1.0}, applicants=30, wage=160))
    assert any(i["kind"] == "investment" for i in r.ideas)
    assert r.price_bias["brot"] > 1.0


def test_rules_do_not_invest_without_profit(config):
    r = RuleStrategist(config).review(ctx(config, utilization=0.95, sell_through={"brot": 1.0}, profit_day=-500))
    assert not any(i["kind"] == "investment" for i in r.ideas)
    assert "Verluste" in " ".join(r.goals) or not r.ideas


def test_rules_never_propose_what_they_cannot_afford(config):
    r = RuleStrategist(config).review(ctx(config, balance=50_000))
    assert r.ideas == []


def test_rules_cut_prices_for_unsold_goods(config):
    r = RuleStrategist(config).review(ctx(config, sell_through={"brot": 0.1}))
    assert r.price_bias["brot"] < 1.0


def test_rules_expand_capacity_when_a_recipe_does_not_fit_in_a_tick(config):
    r = RuleStrategist(config).review(ctx(config, capacity=1))
    assert r.ideas[0]["kind"] == "investment" and r.ideas[0]["labor"] == 1


def test_rules_look_for_new_product_with_unmet_demand(config):
    market = {"strom": {"best_bid": 40, "best_ask": None, "last_price": 30, "volume": 0}}
    prices = {g: x.base_price for g, x in config.goods.items()} | {"kinokarte": 10, "kleidung": 10}
    r = RuleStrategist(config).review(ctx(config, market=market, balance=10_000_000, prices=prices))
    assert any(i.get("recipe") == "strom_erzeugen" for i in r.ideas)


# --- Sprachmodell ---

def llm(reply):
    calls = []

    def chat(messages):
        calls.append(messages)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)
    chat.calls = calls
    return chat


def test_llm_ideas_are_vetted_and_clamped(config):
    reply = {"note": "Lage gut", "goals": ["Marktanteil"], "price_bias": {"brot": 9.0, "unsinn": 2.0},
             "ideas": [{"kind": "new_product", "recipe": "strom_erzeugen", "title": "Strom"},
                       {"kind": "new_product", "recipe": "gibt_es_nicht", "title": "Phantasie"},
                       {"kind": "investment", "labor": 500, "title": "Größenwahn"},
                       {"kind": "hack", "title": "böse"},
                       {"kind": "note", "title": "Beobachtung"}]}
    chat = llm(reply)
    r = OllamaStrategist(config, chat=chat).review(ctx(config, balance=10_000_000))
    kinds = [(i["kind"], i.get("recipe")) for i in r.ideas]
    assert ("new_product", "strom_erzeugen") in kinds and ("note", None) in kinds
    assert not any(k[1] == "gibt_es_nicht" or k[0] in ("hack",) for k in kinds)
    assert all(i.get("labor", 1) <= 20 for i in r.ideas)
    assert r.price_bias["brot"] == 1.25 and "unsinn" not in r.price_bias
    assert r.source == "ollama" and r.note == "Lage gut" and r.goals == ["Marktanteil"]
    assert "gibt_es_nicht" not in chat.calls[0][1]["content"]       # Prompt enthält nur den Katalog


@pytest.mark.parametrize("reply", ["kein json", "[1,2,3]", Exception("Ollama nicht erreichbar")])
def test_llm_failure_falls_back_to_rules(config, reply):
    from virtualcompany.firm.llm import LLMError
    if isinstance(reply, Exception):
        reply = LLMError(str(reply))
    r = OllamaStrategist(config, chat=llm(reply)).review(ctx(config, utilization=0.95, sell_through={"brot": 1.0}, applicants=30, wage=160))
    assert r.ideas and r.note        # Regel-Antwort ist da


def test_memory_roundtrip(tmp_path):
    path = tmp_path / "mem" / "firma-1.json"
    m = FirmMemory(path)
    m.note("Brot läuft gut", 24)
    m.lesson("Idee abgelehnt", 30)
    m.set_goals(["Gewinn", "Kosten"])
    m.set_price_bias({"brot": 1.1})
    m.save()
    again = FirmMemory(path)
    assert again.goals == ["Gewinn", "Kosten"] and again.price_bias == {"brot": 1.1}
    assert again.recent("notes") == ["Brot läuft gut"]
    path.write_text("{kaputt")
    assert FirmMemory(path).goals == []         # kaputte Datei: leer starten, nicht abstürzen


def test_rules_invest_on_credit_when_the_cash_should_stay_liquid_and_payback_is_good(config):
    from dataclasses import replace
    cfg = replace(config, investment_cost_per_labor=150_000)
    base = dict(utilization=0.95, sell_through={"brot": 1.0}, applicants=30, wage=160)
    r = RuleStrategist(cfg).review(ctx(cfg, balance=2_000_000, **base))      # 1.500 € auf 20.000 €: auf Kredit
    inv = [i for i in r.ideas if i["kind"] == "investment"]
    assert inv and inv[0].get("credit") is True
    rich = RuleStrategist(cfg).review(ctx(cfg, balance=50_000_000, **base))  # reichlich Geld: bar
    inv = [i for i in rich.ideas if i["kind"] == "investment"]
    assert inv and not inv[0].get("credit")


def test_rules_do_not_expand_while_positions_are_unfilled_or_loss_making(config):
    from dataclasses import replace
    cfg = replace(config, investment_cost_per_labor=150_000)
    base = dict(utilization=0.95, sell_through={"brot": 1.0}, applicants=30, wage=160, balance=2_000_000, capacity=6)
    wpl = cfg.workers_per_labor
    ok = RuleStrategist(cfg).review(ctx(cfg, slots=6 * wpl, employees=6 * wpl, **base))
    assert any(i["kind"] == "investment" for i in ok.ideas)
    unstaffed = RuleStrategist(cfg).review(ctx(cfg, slots=6 * wpl, employees=2 * wpl, **base))
    assert not any(i["kind"] == "investment" for i in unstaffed.ideas)
    loss = RuleStrategist(cfg).review(ctx(cfg, slots=6 * wpl, employees=6 * wpl, profit_day=-1, **base))
    assert not any(i["kind"] == "investment" for i in loss.ideas)


def test_rules_see_demand_pressure_from_thin_stock(config):
    from dataclasses import replace
    cfg = replace(config, investment_cost_per_labor=150_000)
    base = dict(utilization=0.9, sell_through={"brot": 0.2}, applicants=30, wage=160, balance=2_000_000,
                sales_rate={"brot": 10.0})
    full = RuleStrategist(cfg).review(ctx(cfg, holdings={"brot": 500}, **base))
    thin = RuleStrategist(cfg).review(ctx(cfg, holdings={"brot": 20}, **base))
    assert not any(i["kind"] == "investment" for i in full.ideas)
    assert any(i["kind"] == "investment" for i in thin.ideas)


def test_rules_do_not_borrow_without_staff_or_with_too_much_debt(config):
    base = dict(utilization=0.95, sell_through={"brot": 1.0}, wage=160, balance=2_000_000)
    no_staff = RuleStrategist(config).review(ctx(config, applicants=0, **base))
    assert not any(i["kind"] == "investment" for i in no_staff.ideas)
    indebted = RuleStrategist(config).review(ctx(config, applicants=30, debt=5_000_000, **base))
    assert not any(i["kind"] == "investment" for i in indebted.ideas)


def test_payback_needs_positive_margin(config):
    s = RuleStrategist(config)
    assert s.payback_days(ctx(config, wage=10_000)) == float("inf")
    assert s.payback_days(ctx(config, wage=100)) < s.payback_days(ctx(config, wage=200))
