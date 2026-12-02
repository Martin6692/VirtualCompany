from __future__ import annotations

import pytest

from virtualcompany.client import hardware_info
from virtualcompany.common import bench
from virtualcompany.common.config import ConfigError, load_config_text
from virtualcompany.common.intranet import NotIntranetError
from virtualcompany.common.thinkbudget import (P_BIG, P_CHAT_HUMAN, ThinkPlanner, decisions_per_world_hour,
                                               priority_of, recommend_max_citizens)

LLM = lambda t: f"llm:{t.kind}:{t.who}"   # noqa: E731
RULE = lambda t: f"regel:{t.kind}:{t.who}"  # noqa: E731


def test_bench_fake_and_system():
    b = bench.run_bench(fake=True, fake_tokens_per_s=7.5)
    assert b["tokens_per_s"] == 7.5 and b["source"] == "fake"
    assert b["ram_free_gb"] >= 0 and b["cores"] >= 1


def test_bench_without_ollama_falls_back_to_estimate():
    b = bench.run_bench("nichtda", "http://127.0.0.1:9", timeout=1)
    assert b["source"] == "schaetzung" and b["tokens_per_s"] > 0
    with pytest.raises(NotIntranetError):
        bench.bench_ollama("x", "http://example.com:11434")


def test_budget_scales_with_speed_and_world_clock():
    assert decisions_per_world_hour(10, 1.0, 120, 1.0) == 5
    assert decisions_per_world_hour(10, 2.0, 120, 1.0) == 10   # langsamere Welt = mehr Budget
    assert decisions_per_world_hour(0) == 0


def test_recommend_max_citizens_limited_by_thinking_and_ram():
    slow = recommend_max_citizens({"tokens_per_s": 3, "ram_free_gb": 14})
    fast = recommend_max_citizens({"tokens_per_s": 30, "ram_free_gb": 14})
    assert 1 <= slow < fast
    tiny_ram = recommend_max_citizens({"tokens_per_s": 300, "ram_free_gb": 4.5})
    assert tiny_ram < fast
    assert recommend_max_citizens({"tokens_per_s": 0, "ram_free_gb": 0}) == 1


def test_priorities():
    assert priority_of("chat_mensch") == P_CHAT_HUMAN
    for k in ("jobwechsel", "umzug", "kredit", "kind", "firmengruendung", "vertrauen"):
        assert priority_of(k) == P_BIG
    assert priority_of("einkaufen") > P_BIG
    assert ThinkPlanner(5).submit("einkaufen", "b1") is None  # Alltag = Regeln


def test_queue_order_chat_first_then_big():
    p = ThinkPlanner(10, chat_reserve=0)
    p.begin_hour(0)
    p.submit("gespraech", "a")
    p.submit("kredit", "b")
    p.submit("chat_mensch", "martin")
    out = p.run(LLM, RULE)
    assert [r.task.kind for r in out] == ["chat_mensch", "kredit", "gespraech"]
    assert all(r.source == "llm" for r in out)


def test_budget_exhausted_falls_back_after_deadline_and_chat_reserve():
    p = ThinkPlanner(4, chat_reserve=0.25)  # 1 Platz nur für Chat
    p.begin_hour(0)
    for i in range(5):
        p.submit("umzug", f"b{i}")
    out = p.run(LLM, RULE)
    assert sum(r.source == "llm" for r in out) == 3 and p.pending == 2  # Rest wartet
    assert p.decide_now("chat_mensch", "martin", LLM, RULE).source == "llm"  # Reserve
    assert p.decide_now("chat_mensch", "martin", LLM, RULE).source == "regel"  # nun leer
    p.begin_hour(24)  # Frist (24 h) erreicht, Budget wieder da, aber Wartende zuerst
    out = p.run(LLM, RULE)
    assert p.pending == 0 and len(out) == 2 and all(r.source == "llm" for r in out)


def test_waiting_task_expires_to_rule():
    p = ThinkPlanner(0)
    p.begin_hour(0)
    p.submit("kind", "b1")
    assert p.run(LLM, RULE) == [] and p.pending == 1
    p.begin_hour(24)
    out = p.run(LLM, RULE)
    assert out and out[0].source == "regel" and out[0].reason == "zu_lange_gewartet"


def test_no_llm_and_llm_errors_use_rules():
    p = ThinkPlanner(5)
    p.begin_hour(0)
    p.submit("kredit", "b")
    assert p.run(None, RULE)[0].reason == "budget"

    def boom(_t):
        raise RuntimeError("Ollama weg")
    r = p.decide_now("chat_mensch", "martin", boom, RULE)
    assert r.source == "regel" and r.reason == "llm_fehler"
    assert p.decide_now("einkaufen", "b", LLM, RULE).reason == "alltag"


def test_config_keys_and_defaults(config):
    assert config.model and config.citizens_per_city == 0
    assert config.think_budget_per_hour == 0 and config.minutes_per_world_hour == 1.0
    c = load_config_text(_strip_tables(config.raw_text) + '\n[llm]\nmodel = "x:1b"\ncitizens_per_city = 42\n'
                         '[think]\nbudget_per_hour = 9\nminutes_per_world_hour = 2.5\n')
    assert c.model == "x:1b" and c.think_budget_per_hour == 9 and c.minutes_per_world_hour == 2.5
    assert all(ci.citizens == 42 for ci in c.cities)
    with pytest.raises(ConfigError):
        load_config_text(_strip_tables(config.raw_text) + "\n[think]\nminutes_per_world_hour = 0\n")


def _strip_tables(text: str) -> str:
    """Entfernt [llm]/[think] aus dem Text, damit Tests sie neu setzen können."""
    out, skip = [], False
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("["):
            skip = s in ("[llm]", "[think]")
        if not skip:
            out.append(ln)
    return "\n".join(out)


def test_hardware_info_has_measurements():
    hw = hardware_info()
    assert hw["tokens_per_s"] > 0 and "ram_free_gb" in hw and hw["bench_source"] == "fake"
