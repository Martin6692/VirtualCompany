"""Hardware-Messung: Kerne, Arbeitsspeicher und Token/s des lokalen Sprachmodells.

Liefert die Kennzahlen ``tokens_per_s`` und ``ram_free_gb``, aus denen der
Denk-Planer (thinkbudget.py) Budget und Bürgerzahl ableitet. Ist Ollama nicht
erreichbar (oder ausdrücklich ``fake=True``), wird aus der Kernzahl eine
grobe Schätzung gemacht; ``source`` sagt, woher der Wert stammt.
Reines Intranet: die Ollama-Adresse wird vom Intranet-Wächter geprüft.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from virtualcompany.common.intranet import require_intranet

DEFAULT_URL = "http://127.0.0.1:11434"
BENCH_PROMPT = "Zähle auf Deutsch fünf Gründe auf, warum ein Bäcker früh aufsteht."
# Schätzwert je Kern, wenn nicht gemessen werden kann (kleines 3B-Modell, 4-bit, CPU)
FAKE_TOKENS_PER_CORE = 1.2


def _meminfo_gb(key: str) -> float | None:
    try:
        mm = re.search(rf"{key}:\s+(\d+) kB", Path("/proc/meminfo").read_text())
        if mm:
            return round(int(mm.group(1)) / 1024 / 1024, 2)
    except OSError:
        pass
    return None


def measure_system() -> dict[str, Any]:
    """CPU, Kerne, RAM gesamt und frei (MemAvailable) in GB."""
    info: dict[str, Any] = {"cores": os.cpu_count() or 1}
    try:
        mm = re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())
        if mm:
            info["cpu"] = mm.group(1).strip()
    except OSError:
        pass
    total, free = _meminfo_gb("MemTotal"), _meminfo_gb("MemAvailable")
    if total is not None:
        info["ram_gb"] = total
    info["ram_free_gb"] = free if free is not None else (total or 0.0)
    return info


def bench_ollama(model: str, url: str = DEFAULT_URL, timeout: float = 60.0,
                 num_predict: int = 64) -> float | None:
    """Token/s gegen Ollama messen; None, wenn nicht erreichbar oder unbrauchbare Antwort."""
    url = require_intranet(url.rstrip("/"), "Ollama-Adresse")
    payload = {"model": model, "prompt": BENCH_PROMPT, "stream": False,
               "options": {"num_predict": num_predict, "temperature": 0.0}}
    req = urllib.request.Request(f"{url}/api/generate", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
        count, ns = int(data["eval_count"]), int(data["eval_duration"])
    except (urllib.error.URLError, TimeoutError, OSError, KeyError, ValueError, TypeError):
        return None
    if count <= 0 or ns <= 0:
        return None
    return round(count / (ns / 1e9), 2)


def run_bench(model: str | None = None, url: str = DEFAULT_URL, fake: bool = False,
              fake_tokens_per_s: float | None = None, timeout: float = 60.0) -> dict[str, Any]:
    """Gesamtmessung. Schlüssel: tokens_per_s, ram_free_gb, cores, ram_gb,
    source ('ollama' | 'schaetzung' | 'fake'), model."""
    sysinfo = measure_system()
    tps: float | None = None
    source = "fake"
    if fake_tokens_per_s is not None:
        tps = float(fake_tokens_per_s)
    elif not fake:
        source = "schaetzung"
        if model:
            tps = bench_ollama(model, url, timeout)
            if tps is not None:
                source = "ollama"
    if tps is None:
        tps = round(sysinfo["cores"] * FAKE_TOKENS_PER_CORE, 2)
    return {**sysinfo, "tokens_per_s": tps, "source": source, "model": model or ""}
