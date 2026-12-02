# Messen und Denk-Planer

Grundlage für alles, was ein KI-Kopf entscheidet (siehe [Grundidee](05-grundidee.md)). Ein kleines, geteiltes Modell läuft auf der CPU jedes Clients; jeder Client denkt nur für seine eigenen Personen. Das ist langsam, also wird gemessen und das Denken **budgetiert**.

## Messung (`virtualcompany/common/bench.py`)

`run_bench(model, url, fake=False, fake_tokens_per_s=None)` liefert:

| Schlüssel | Bedeutung |
|---|---|
| `tokens_per_s` | Erzeugungsgeschwindigkeit des Modells |
| `ram_free_gb` | freier Arbeitsspeicher (MemAvailable) |
| `cores`, `ram_gb`, `cpu` | Hardware |
| `source` | `ollama` (gemessen), `schaetzung` (Ollama nicht erreichbar, ca. 1,2 Token/s je Kern) oder `fake` |

Gemessen wird mit einem kurzen Prompt gegen `/api/generate` (nur Intranet-Adressen, keine Proxys). `hardware_info()` im Client enthält die Werte (`ram_free_gb`, `tokens_per_s`, `bench_source`) und geht damit beim Anmelden an den Master. Im Client-Start (`main`) wird mit `--model` echt gemessen; ohne Modell nur geschätzt.

## Denkbudget (`virtualcompany/common/thinkbudget.py`)

```
Entscheidungen/Weltstunde = Token/s × (Echtminuten je Weltstunde × 60) × Auslastung(0,8) / Token je Entscheidung(120)
```

Beispiel: 6 Token/s, 1 Echtminute je Weltstunde: 6 × 48 / 120 = 2 Entscheidungen. Wird die Welt langsamer gestellt (mehr Echtminuten je Weltstunde), wächst das Budget proportional.

**Empfehlung `max_citizens`** (`recommend_max_citizens(bench, ...)`): Minimum aus
- Denkbudget / 0,02 große Entscheidungen je Bürger und Weltstunde,
- (freier RAM − Modell 3 GB − 1 GB Reserve) / 2 MB je Bürger,
- harte Obergrenze 5000; mindestens 1.

Alle Annahmen sind Parameter und gehören nach der echten Messung auf der Zielhardware nachjustiert.

## Warteschlange und Prioritäten (`ThinkPlanner`)

| Prio | Art (`kind`) | Verhalten |
|---|---|---|
| 0 | `chat_mensch` (Antwort an Martin) | immer zuerst, darf die Chat-Reserve (25 % des Budgets) nutzen, Frist 1 Weltstunde |
| 1 | `jobwechsel`, `umzug`, `kredit`, `kind`, `firmengruendung`, `vertrauen` | große Entscheidungen, Frist 24 Weltstunden |
| 2 | `gespraech`, `gerucht` | Bürger unter sich, Frist 3 Weltstunden |
| 3 | alles andere (Alltag: essen, arbeiten, einkaufen) | nie LLM, nur Regeln |

Ablauf pro Weltstunde in der Engine:

```python
planner.begin_hour(tick)                  # Budget zurücksetzen
planner.submit("kredit", buerger_id, payload)   # None bei Alltag -> Regel direkt nehmen
for r in planner.run(llm_fn, rule_fn):    # r.source == "llm" | "regel", r.reason
    ...
planner.decide_now("chat_mensch", "martin", llm_fn, rule_fn)   # Sofortantwort
```

**Rückfall auf Regeln:** Ist das Budget erschöpft, bleibt die Aufgabe in der Schlange und wird in einer späteren Stunde bedient; ist ihre Frist abgelaufen (`zu_lange_gewartet`), ohne Modell (`budget`), bei Modellfehler (`llm_fehler`) oder bei Alltag (`alltag`) entscheidet die Regelfunktion. Die Welt steht also nie wegen des Modells still. `planner.stats` zählt `llm` und `regel`.

## Konfiguration (`config/welt.toml`)

```toml
[llm]
model = "qwen2.5:3b"       # gemeinsames Modell (Client-Option --model / VC_MODEL hat Vorrang)
citizens_per_city = 0      # 0 = Werte aus [[city]]; sonst für jede Stadt dieser Wert

[think]
budget_per_hour = 0        # 0 = aus Messung ableiten (ThinkPlanner.from_bench)
minutes_per_world_hour = 1.0
```

Im `Config`-Objekt: `model`, `citizens_per_city`, `think_budget_per_hour`, `minutes_per_world_hour`.

## Verdrahtung in den Knoten (`common/thinkrunner.py`)

`Thinker` ist der Betriebsmantel um den `ThinkPlanner`; jeder Knoten (`NodeBase.thinker`) hat einen. Er läuft nach jedem Tick (`think_step()`):

1. Im Tick-Thread: `begin_hour` (Stundenwechsel der Weltzeit), Aufträge einreihen (`submit`), `planner.run`. Wer darf, wird an einen **Hintergrund-Thread** („denker“) gegeben; der Tick wartet nie auf das Modell.
2. Im nächsten Tick werden fertige Antworten übernommen (`Job.apply(wert, "modell")`). Ohne Modell, ohne Budget (`0` bei schneller Welt), bei Fristablauf, bei Modellfehler oder unbrauchbarer Antwort gilt `Job.fallback()` (Regel, `apply(wert, "regeln")`).
3. Ein `Job` besteht aus `run` (Modellaufruf, Hintergrund), `fallback` (Regel) und `apply` (Übernahme, Tick-Thread).

Angeschlossen sind: **Bürger-Geist** (`CityMind.thinker`: jede `DecisionRequest` wird als `jobwechsel`/`umzug`/`kredit`/`kind`/`firmengruendung`/`vertrauen` eingereiht; `CityMind.llm` und `think_per_hour` setzt der Knoten), **Gespräche** (`SocialEngine.thinker`: der Modellsatz ersetzt später die Vorlage im Protokoll, Art `gespraech`) und der **Chef-Rückblick** (`FirmNode`, Art `rueckblick`, Fallback `RuleStrategist`). Der Chat mit Menschen läuft weiter eigen (`persona.answer`) und nutzt keinen Budgetanteil des Läufers (deshalb dort `chat_reserve = 0`).

Budget: `[think] budget_per_hour` aus der Konfiguration, sonst aus der Messung des PCs (`bench`, vom Client durchgereicht; ohne Messung 4 Token/s) und `minutes_per_world_hour`. Der Master schickt `minutes_per_world_hour` in jeder Tick-Nachricht mit; die Knoten rechnen ihr Budget bei Änderung neu (`Thinker.set_speed`).

## Master: Empfehlung und Tempo-Regler

- `World.recommended_max_citizens(hardware)` ruft `recommend_max_citizens` mit den gemeldeten Werten (`tokens_per_s`, `ram_free_gb`); ohne Messung `None`. Sie steht in `/api/state` (`machines[].max_citizens`, `think.max_citizens` je Rechner) und in der Zuteilung (`assignment.max_citizens`, außerdem `minutes_per_world_hour`). Der Client meldet im Log, wenn seine Städte mehr Bürger haben als empfohlen.
- `POST /api/sim/speed {"minutes_per_world_hour": 2.0}` stellt die Echtminuten je Weltstunde live ein. Der Tick-Takt folgt (`ticks_per_second = 1 / (minutes_per_tick * Wert)`, Grenzen 0,001 bis 50 Ticks/s), die Schleife prüft das Tempo alle 0,25 s. `POST /api/world/speed` (Ticks/s) bleibt und rechnet den Wert umgekehrt. `Config.minutes_per_world_hour` folgt dem Takt (der TOML-Wert gilt nur, bis ein Master läuft); `/api/state.minutes_per_world_hour` zeigt ihn.

## Noch offen
- Leitstellen-Oberfläche für Regler und Messwerte (nur das Backend steht).
- Echte Messung auf der Zielhardware und Modellwahl stehen aus.
- Bei sehr schneller Welt (Budget 0) denkt das Modell nie; das ist gewollt, die Welt läuft per Regeln.
