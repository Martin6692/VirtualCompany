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

## Noch nicht verdrahtet
- Stadt-/Firmen-Engine ruft den Planer noch nicht auf (Hooks: `begin_hour` je Tick, `submit` bei großen Entscheidungen).
- Master empfiehlt `max_citizens` noch nicht aus den gemeldeten Messwerten (`recommend_max_citizens` ist vorbereitet).
- Leitstellen-Regler für `minutes_per_world_hour` und Messwerte-Anzeige fehlen noch.
- Echte Messung auf der Zielhardware und Modellwahl stehen aus.
