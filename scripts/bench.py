#!/usr/bin/env python
"""Messung auf dem Client-PC: Token/s des lokalen Modells und daraus Denkbudget und Bürgerzahl.

    PYTHONPATH=. python scripts/bench.py --model qwen2.5:3b [--runs 3] [--minutes-per-world-hour 1.0]
                                         [--url http://127.0.0.1:11434] [--fake] [--json]

Nutzt ``virtualcompany/common/bench.py`` (Messung) und ``thinkbudget.py`` (Rechenregeln, docs/07). Gibt Werte
für ``[think] budget_per_hour``, ``[think] minutes_per_world_hour`` und ``[llm] citizens_per_city`` aus.
Ohne erreichbares Ollama (oder mit --fake) ist das Ergebnis nur eine Kern-Schätzung und als solche markiert.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from virtualcompany.common.bench import DEFAULT_URL, run_bench  # noqa: E402
from virtualcompany.common.thinkbudget import decisions_per_world_hour, recommend_max_citizens  # noqa: E402


def measure(model: str, url: str, runs: int, fake: bool, timeout: float) -> dict:
    """Mehrere Läufe; der erste ist oft langsamer (Modell wird in den RAM geladen) und zählt nicht."""
    results = [run_bench(model or None, url, fake=fake, timeout=timeout) for _ in range(max(1, runs) + (0 if fake else 1))]
    warm = results[1:] if len(results) > 1 else results
    last = dict(results[-1])
    last["tokens_per_s"] = round(statistics.median(r["tokens_per_s"] for r in warm), 2)
    last["tokens_per_s_runs"] = [r["tokens_per_s"] for r in results]
    return last


def plan(bench: dict, minutes_per_world_hour: float, model_ram_gb: float) -> dict:
    tps = float(bench["tokens_per_s"])
    budget = decisions_per_world_hour(tps, minutes_per_world_hour)
    citizens = recommend_max_citizens(bench, minutes_per_world_hour, model_ram_gb=model_ram_gb)
    return {"decisions_per_world_hour": budget, "max_citizens": citizens}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Token/s messen und Denkbudget ableiten")
    ap.add_argument("--model", default="", help="Ollama-Modellname, z. B. qwen2.5:3b")
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--minutes-per-world-hour", type=float, default=1.0)
    ap.add_argument("--model-ram-gb", type=float, default=3.0, help="RAM, den das Modell belegt (Q4 3B: ca. 3)")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--fake", action="store_true", help="nicht messen, nur aus Kernen schätzen")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    bench = measure(args.model, args.url, args.runs, args.fake, args.timeout)
    result = {**bench, **plan(bench, args.minutes_per_world_hour, args.model_ram_gb),
              "minutes_per_world_hour": args.minutes_per_world_hour}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0
    print(f"CPU: {bench.get('cpu', '?')} ({bench['cores']} Kerne), RAM {bench.get('ram_gb', '?')} GB, "
          f"frei {bench['ram_free_gb']} GB")
    print(f"Token/s: {bench['tokens_per_s']} (Quelle: {bench['source']}; Läufe: {bench['tokens_per_s_runs']})")
    if bench["source"] != "ollama":
        print("ACHTUNG: nicht gemessen, nur geschätzt (Ollama nicht erreichbar oder --fake). Nichts davon übernehmen.")
    print(f"Entscheidungen je Weltstunde bei {args.minutes_per_world_hour} Echtminuten je Weltstunde: "
          f"{result['decisions_per_world_hour']}")
    print(f"Empfohlene Bürger je Stadt-PC: {result['max_citizens']}")
    print()
    print("In die Weltkonfiguration (Vorschlag, nach echter Messung prüfen):")
    print("  [think]")
    print(f"  minutes_per_world_hour = {args.minutes_per_world_hour}")
    print(f"  budget_per_hour = {result['decisions_per_world_hour']}   # oder 0 = jeder Client misst selbst")
    print("  [llm]")
    print(f"  citizens_per_city = {result['max_citizens']}")
    return 0 if bench["source"] == "ollama" or args.fake else 3


if __name__ == "__main__":
    sys.exit(main())
