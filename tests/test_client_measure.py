"""Nach dem Laden des Modells zählt die echte Messung, nicht die Schätzung vom Start."""

from virtualcompany import client as mod
from virtualcompany.common.thinkbudget import decisions_per_world_hour
from virtualcompany.master.broker import MemoryBroker


def test_measurement_replaces_the_estimate(monkeypatch):
    c = mod.Client(MemoryBroker(), "pc-a", hardware={"tokens_per_s": 2.4, "bench_source": "fake"})
    assert decisions_per_world_hour(2.4, 1.0) == 0                  # der Fehler: nie ein Modellaufruf
    monkeypatch.setattr(mod, "hardware_info", lambda *a: {"tokens_per_s": 12.0, "bench_source": "ollama"})
    c.measure_model("m")
    assert c.hardware["tokens_per_s"] == 12.0
    monkeypatch.setattr(mod, "hardware_info", lambda *a: {"tokens_per_s": 2.4, "bench_source": "fake"})
    c.measure_model("m")
    assert c.hardware["tokens_per_s"] == 12.0                       # eine Schätzung überschreibt keine Messung
