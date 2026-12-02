"""Allgemeiner Client: ein Rechner meldet sich beim Master und bekommt von dort seine Rolle.

    python -m virtualcompany.client --redis redis://:passwort@10.10.0.1:6379/0

Der Rechner braucht keine eigene Weltkonfiguration und keinen festen Namen. Er meldet sich mit seiner
Kennung und seiner Hardware beim Master, der ihm eine Firma oder den Stadt-Platz zuteilt
(und die Weltkonfiguration mitschickt). Die Zuteilung ist dauerhaft: derselbe Rechner bekommt
nach einem Neustart wieder dieselbe Rolle. Die Leitstelle kann Rechner umsetzen; der Client wechselt
dann von selbst.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

from virtualcompany.common import messages as m
from virtualcompany.common.config import Config, ConfigError, load_config_text
from virtualcompany.common.intranet import NotIntranetError
from virtualcompany.master.broker import Broker, make_broker

log = logging.getLogger("virtualcompany.client")
RETRY_SECONDS = 3.0


def machine_id() -> str:
    """Stabile Kennung dieses Rechners (aus /etc/machine-id oder der Netzwerkkarte)."""
    raw = ""
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            raw = Path(path).read_text().strip()
            break
        except OSError:
            continue
    if not raw:
        raw = f"{uuid.getnode():x}"
    return "pc-" + hashlib.sha1(raw.encode()).hexdigest()[:10]


def hardware_info(model: str | None = None, ollama_url: str | None = None) -> dict[str, Any]:
    """CPU, Kerne, Arbeitsspeicher, Grafikkarte: Grundlage der Hardware-Erfassung.

    Mit ``model`` wird zusätzlich Token/s gegen Ollama gemessen (sonst Schätzung aus den Kernen);
    ``ram_free_gb``, ``tokens_per_s`` und ``bench_source`` kommen aus common/bench.py.
    """
    info: dict[str, Any] = {"os": platform.platform(), "cores": os.cpu_count() or 0}
    try:
        text = Path("/proc/cpuinfo").read_text()
        mm = re.search(r"model name\s*:\s*(.+)", text)
        if mm:
            info["cpu"] = mm.group(1).strip()
    except OSError:
        info["cpu"] = platform.processor()
    try:
        mm = re.search(r"MemTotal:\s+(\d+) kB", Path("/proc/meminfo").read_text())
        if mm:
            info["ram_gb"] = round(int(mm.group(1)) / 1024 / 1024, 1)
    except OSError:
        pass
    if shutil.which("lspci"):
        try:
            out = subprocess.run(["lspci"], capture_output=True, text=True, timeout=5).stdout
            gpus = [ln.split(": ", 1)[-1] for ln in out.splitlines() if re.search(r"VGA|3D|Display", ln)]
            if gpus:
                info["gpu"] = "; ".join(gpus)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        from virtualcompany.common.bench import DEFAULT_URL, run_bench
        b = run_bench(model, ollama_url or DEFAULT_URL, fake=not model)
        info.update(ram_free_gb=b["ram_free_gb"], tokens_per_s=b["tokens_per_s"], bench_source=b["source"])
    except Exception:  # Messung ist nur ein Zusatz, nie ein Grund zum Abbruch
        pass
    return info


class Client:
    def __init__(self, broker: Broker, machine: str, model: str | None = None, ollama_url: str | None = None,
                 memory_dir: str = "data/runtime/gedaechtnis", hardware: dict[str, Any] | None = None):
        self.broker = broker
        self.machine = machine
        self.model = model
        self.ollama_url = ollama_url
        self.memory_dir = memory_dir
        self.hardware = hardware if hardware is not None else hardware_info()
        self.hostname = platform.node()
        self.assignment: dict[str, Any] | None = None
        self.node = None                         # laufender FirmNode / CityNode
        self.node_id: str | None = None
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()

    # --- Verbindung ------------------------------------------------------------
    def connect(self) -> None:
        self.broker.subscribe(m.ch_reply(self.machine), self._on_reply)

    def ask_master(self) -> None:
        self.broker.publish(m.CH_INBOX, m.make_message(
            m.T_ASSIGN, self.machine, {"hostname": self.hostname, "hardware": self.hardware}))

    def _on_reply(self, _ch: str, msg: dict[str, Any]) -> None:
        if msg["type"] != m.T_ASSIGNMENT:
            return
        with self._lock:
            self.assignment = msg["data"]
        self._wake.set()

    # --- Rolle übernehmen ------------------------------------------------------
    def build_node(self, a: dict[str, Any]):
        from virtualcompany.city.node import CityNode
        from virtualcompany.firm.llm import DEFAULT_URL, OllamaClient
        from virtualcompany.firm.memory import FirmMemory
        from virtualcompany.firm.node import FirmNode
        from virtualcompany.firm.strategy import OllamaStrategist, RuleStrategist

        config: Config = load_config_text(a["config"])
        llm = OllamaClient(self.model, self.ollama_url or DEFAULT_URL) if self.model else None
        if a["role"] == "firm":
            firm = next(f for f in config.firms if f.node == a["node"])
            strat = RuleStrategist(config)
            if llm:
                strat = OllamaStrategist(config, client=llm, fallback=strat)
            return FirmNode(self.broker, firm, config, strategist=strat, llm=llm,
                            memory=FirmMemory(os.path.join(self.memory_dir, f"{firm.id}.json")))
        return CityNode(self.broker, a["node"], config, llm=llm)

    def _apply(self, a: dict[str, Any]) -> None:
        if not a.get("ok"):
            log.info("Noch kein Platz: %s", a.get("error") or "unbekannt")
            self._stop_node()
            return
        if self.node_id == a["node"]:
            return
        self._stop_node()
        try:
            self.node = self.build_node(a)
        except (ConfigError, NotIntranetError, StopIteration, KeyError, ValueError) as e:
            log.error("Rolle %s konnte nicht gestartet werden: %s", a.get("node"), e)
            return
        self.node_id = a["node"]
        self.node.start()
        log.info("Rolle übernommen: %s (%s) %s", a["node"], a["role"], ", ".join(a.get("entities", [])))

    def _stop_node(self) -> None:
        if self.node is not None:
            try:
                self.node.stop()
            finally:
                self.node, self.node_id = None, None

    # --- Hauptschleife ---------------------------------------------------------
    def run(self) -> None:
        self.connect()
        while not self._stop.is_set():
            with self._lock:
                a, self.assignment = self.assignment, None
            if a is not None:
                self._apply(a)
            if self.node is None:
                self.ask_master()
            self._wake.wait(RETRY_SECONDS if self.node is None else 30)
            self._wake.clear()
        self._stop_node()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m virtualcompany.client",
                                 description="VirtualCompany Client: Rolle vom Master zugeteilt bekommen")
    ap.add_argument("--redis", default=os.environ.get("VC_REDIS_URL", "redis://127.0.0.1:6379/0"),
                    help="Adresse des Redis auf dem Master (nur Intranet)")
    ap.add_argument("--machine", default=os.environ.get("VC_MACHINE"), help="Kennung dieses Rechners (Standard: automatisch)")
    ap.add_argument("--model", default=os.environ.get("VC_MODEL"), help="Ollama-Modell (Chef-Strategie und Gespräche)")
    ap.add_argument("--ollama-url", default=os.environ.get("VC_OLLAMA_URL"))
    ap.add_argument("--memory-dir", default=os.environ.get("VC_MEMORY_DIR", "data/runtime/gedaechtnis"))
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    try:
        broker = make_broker("redis", args.redis)
    except NotIntranetError as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"Keine Verbindung zum Master-Bus: {e}", file=sys.stderr)
        return 3
    client = Client(broker, args.machine or machine_id(), args.model, args.ollama_url, args.memory_dir,
                    hardware=hardware_info(args.model, args.ollama_url))
    log.info("Rechner %s (%s) meldet sich beim Master", client.machine, client.hostname)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: client.stop())
    client.run()
    broker.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
