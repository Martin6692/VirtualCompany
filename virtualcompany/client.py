"""Allgemeiner Client: ein Rechner meldet sich beim Master und bekommt von dort seine Rolle.

    python -m virtualcompany.client --redis redis://:passwort@10.10.0.1:6379/0

Der Rechner braucht keine eigene Weltkonfiguration und keinen festen Namen. Er meldet sich mit der
MAC-Adresse seiner Netzwerkkarte (Kennung "pc-<mac>") und seiner Hardware beim Master und WARTET, bis die
Leitstelle ihn freigibt. Erst dann bekommt er Rolle (Firma oder Stadt), Weltkonfiguration, seinen Spielstand
und das KI-Modell vom Master. Die Rolle bleibt dauerhaft; die Leitstelle kann Rechner umsetzen, der Client
wechselt dann von selbst.

Am Ende befiehlt der Master "löschen und herunterfahren": Der Client löscht ALLE lokalen Daten (Modell,
Zwischenspeicher, Logs im Arbeitsverzeichnis, weitere eingestellte Pfade) und fährt den Rechner herunter
(Standard `systemctl poweroff`, einstellbar). Dafür muss der Dienst mit der Berechtigung zum Herunterfahren
laufen (root, siehe deploy/client/virtualcompany-client.service).
"""

from __future__ import annotations

import argparse
import logging
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from virtualcompany.common import messages as m
from virtualcompany.common.config import Config, ConfigError, load_config_text
from virtualcompany.common.identity import mac_address, mac_from_machine_id, machine_id, normalize_mac  # noqa: F401
from virtualcompany.common.intranet import NotIntranetError, require_intranet
from virtualcompany.common.modelstore import ModelError, fetch_model, import_model
from virtualcompany.master.broker import Broker, make_broker

log = logging.getLogger("virtualcompany.client")
RETRY_SECONDS = 3.0          # wartender Client fragt so oft nach seiner Freigabe
BEAT_SECONDS = 10.0          # Lebenszeichen an den Master
DEFAULT_DATA_DIR = "data/runtime/client"
DEFAULT_SHUTDOWN = "systemctl poweroff"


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


def safe_remove(path: str | os.PathLike) -> list[str]:
    """Eine Datei oder einen Ordner restlos löschen. Endet der Pfad auf '/*', wird nur der Inhalt gelöscht.
    Zu allgemeine Pfade (/, Home, Arbeitsverzeichnis und seine Eltern, oberste Ebene) werden verweigert.
    Gibt die Fehler als Liste zurück (leer = alles gelöscht)."""
    raw = str(path)
    only_children = raw.endswith("/*")
    p = Path(raw[:-2] if only_children else raw).expanduser()
    target = p.resolve() if not p.is_symlink() else p.absolute()
    cwd = Path.cwd().resolve()
    if len(target.parts) < 3 or target == Path.home().resolve() or target == cwd or target in cwd.parents:
        return [f"{raw}: zu allgemeiner Pfad, nicht gelöscht"]
    if not os.path.lexists(target):
        return []
    errors: list[str] = []

    def kill(item: Path) -> None:
        try:
            if item.is_symlink() or item.is_file():
                item.unlink()
            elif item.is_dir():
                shutil.rmtree(item)
        except OSError as e:
            errors.append(f"{item}: {e}")

    if only_children and target.is_dir():
        for child in list(target.iterdir()):
            kill(child)
    else:
        kill(target)
    return errors


def default_shutdown(command: str) -> None:
    """Rechner herunterfahren (Standard: systemctl poweroff)."""
    log.warning("Fahre herunter: %s", command)
    subprocess.run(shlex.split(command), check=False, timeout=60)


class Client:
    def __init__(self, broker: Broker, machine: str, model: str | None = None, ollama_url: str | None = None,
                 hardware: dict[str, Any] | None = None, mac: str | None = None,
                 data_dir: str | os.PathLike = DEFAULT_DATA_DIR, shutdown_cmd: str = DEFAULT_SHUTDOWN,
                 shutdown_fn: Callable[[], None] | None = None, wipe_paths: tuple[str, ...] | list[str] = (),
                 master_url: str | None = None, master_host: str | None = None, model_import_cmd: str = "",
                 fetcher: Callable[..., Path] | None = None, importer: Callable[..., bool] | None = None):
        self.broker = broker
        self.machine = machine
        self.mac = mac if mac is not None else (mac_from_machine_id(machine) or mac_address())
        self.model = model
        self.ollama_url = ollama_url
        self.data_dir = Path(data_dir)
        self.wipe_paths = tuple(wipe_paths)
        self.shutdown_fn = shutdown_fn or (lambda: default_shutdown(shutdown_cmd))
        self.master_url = master_url
        self.master_host = master_host
        self.model_import_cmd = model_import_cmd
        self.fetcher = fetcher or fetch_model
        self.importer = importer or import_model
        self.hardware = hardware if hardware is not None else hardware_info()
        self.hostname = platform.node()
        self.assignment: dict[str, Any] | None = None
        self.node = None                         # laufender FirmNode / CityNode
        self.node_id: str | None = None
        self.wiped = False                       # alles gelöscht, Rechner fährt herunter
        self._wipe_cmd: dict[str, Any] | None = None
        self._notes: list[tuple[str, str]] = []  # Meldungen an den Master, sobald der Knoten läuft
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()

    @property
    def model_dir(self) -> Path:
        return self.data_dir / "models"

    # --- Verbindung ------------------------------------------------------------
    def connect(self) -> None:
        self.broker.subscribe(m.ch_reply(self.machine), self._on_reply)

    def ask_master(self, beat: bool = False) -> None:
        """Beim Master melden: neu (wartet auf Freigabe), nach einem Neustart oder als Lebenszeichen."""
        self.broker.publish(m.CH_INBOX, m.make_message(
            m.T_ASSIGN, self.machine, {"hostname": self.hostname, "hardware": self.hardware, "mac": self.mac,
                                       "beat": beat, "node": self.node_id}))

    def _on_reply(self, _ch: str, msg: dict[str, Any]) -> None:
        with self._lock:
            if msg["type"] == m.T_ASSIGNMENT:
                self.assignment = msg["data"]
            elif msg["type"] == m.T_WIPE:
                self._wipe_cmd = msg["data"]
            else:
                return
        self._wake.set()

    # --- Rolle übernehmen ------------------------------------------------------
    def build_node(self, a: dict[str, Any], use_state: bool = True):
        from virtualcompany.city.node import CityNode
        from virtualcompany.firm.llm import DEFAULT_URL, OllamaClient
        from virtualcompany.firm.memory import FirmMemory
        from virtualcompany.firm.node import FirmNode
        from virtualcompany.firm.strategy import OllamaStrategist, RuleStrategist

        config: Config = load_config_text(a["config"])
        llm = OllamaClient(self.model, self.ollama_url or DEFAULT_URL) if self.model else None
        state = (a.get("state") or None) if use_state else None
        if a["role"] == "firm":
            firm = next(f for f in config.firms if f.node == a["node"])
            strat = RuleStrategist(config)
            if llm:
                strat = OllamaStrategist(config, client=llm, fallback=strat)
            # Das Gedächtnis des Chefs kommt aus dem Master (state), nicht aus einer lokalen Datei.
            return FirmNode(self.broker, firm, config, strategist=strat, llm=llm, memory=FirmMemory(None),
                            state=state, bench=self.hardware)
        return CityNode(self.broker, a["node"], config, llm=llm, state=state, bench=self.hardware)

    def ensure_model(self, a: dict[str, Any]) -> None:
        """Das KI-Modell des Masters holen (HTTP im Intranet, Prüfsumme) und bei Ollama anmelden."""
        entry = a.get("model")
        if not entry:
            return
        base = self.master_url or (f"http://{self.master_host}:{a.get('web_port', 8080)}" if self.master_host else "")
        if not base:
            return
        try:
            path = self.fetcher(base, entry, self.model_dir)
            name = str(entry.get("name") or Path(path).stem)
            self.importer(path, name, self.model_import_cmd)
            if not self.model:
                self.model = name
            log.info("Modell %s vom Master geholt", entry.get("file"))
            self.measure_model(name)
        except (ModelError, NotIntranetError, OSError, subprocess.SubprocessError) as e:
            log.error("Modell vom Master nicht verfügbar: %s", e)
            self._notes.append(("warning", f"Modell {entry.get('file')} konnte nicht geholt werden: {e}"))

    def measure_model(self, name: str) -> None:
        """Tempo mit dem geladenen Modell nachmessen. Beim Start gibt es nur eine Schätzung (das Modell fehlt
        noch); die ist so vorsichtig, dass das Denkbudget auf 0 abrunden kann und nie ein Modell gefragt wird."""
        info = hardware_info(name, self.ollama_url)
        if info.get("bench_source") == "ollama":
            self.hardware.update(info)
            log.info("Gemessen mit %s: %s Token/s", name, info.get("tokens_per_s"))
        else:
            log.warning("Tempo mit %s nicht messbar, es bleibt bei der Schätzung", name)

    def _apply(self, a: dict[str, Any]) -> None:
        if not a.get("ok"):
            log.info("Noch kein Platz: %s", a.get("error") or "unbekannt")
            self._stop_node()
            return
        if self.node_id == a["node"]:
            return
        self._stop_node()
        self.ensure_model(a)
        try:
            try:
                self.node = self.build_node(a)
            except (ValueError, KeyError, TypeError) as e:
                if not a.get("state"):
                    raise
                log.error("Gespeicherter Stand unbrauchbar (%s) – starte neu", e)
                self._notes.append(("error", f"Gespeicherter Stand unbrauchbar ({e}), Knoten startet neu"))
                self.node = self.build_node(a, use_state=False)
        except (ConfigError, NotIntranetError, StopIteration, KeyError, ValueError) as e:
            log.error("Rolle %s konnte nicht gestartet werden: %s", a.get("node"), e)
            return
        self.node_id = a["node"]
        self.node.start()
        self._check_capacity(a)
        for level, text in self._notes:
            self.node.log(text, level=level)
        self._notes.clear()
        log.info("Rolle übernommen: %s (%s) %s%s", a["node"], a["role"], ", ".join(a.get("entities", [])),
                 " (Stand vom Master)" if a.get("state") else "")

    def _check_capacity(self, a: dict[str, Any]) -> None:
        """Der Master empfiehlt aus den Messwerten dieses PCs eine Höchstzahl Bürger: zu viele melden."""
        limit = a.get("max_citizens")
        cities = getattr(self.node, "cities", None)
        if not limit or not cities:
            return
        total = sum(st.city.citizens for st in cities.values())
        if total > int(limit):
            self.node.log(f"{total} Bürger auf diesem PC, empfohlen sind höchstens {limit} "
                          "(Rechenleistung/Arbeitsspeicher laut Messung)", level="warn")

    def _stop_node(self) -> None:
        if self.node is not None:
            try:
                self.node.stop()
            finally:
                self.node, self.node_id = None, None

    # --- Beenden: alles löschen, herunterfahren ----------------------------------
    def wipe_local(self) -> list[str]:
        """ALLE lokalen Daten löschen: Arbeitsordner (Modell, Zwischenspeicher, Logs) und eingestellte Pfade."""
        errors: list[str] = []
        for path in (self.data_dir, *self.wipe_paths):
            errors += safe_remove(path)
        return errors

    def wipe_and_shutdown(self, cmd: dict[str, Any] | None = None) -> None:
        """Befehl des Masters am Ende der Simulation: Knoten stoppen, alles löschen, Master informieren,
        herunterfahren."""
        log.warning("Der Master beendet die Simulation (%s): lösche alle lokalen Daten", (cmd or {}).get("reason", ""))
        self._stop_node()
        errors = self.wipe_local()
        if errors:
            log.error("Nicht alles gelöscht: %s", "; ".join(errors))
        try:
            self.broker.publish(m.CH_INBOX, m.make_message(m.T_WIPED, self.machine, {
                "machine": self.machine, "ok": not errors, "errors": errors[:10]}))
        except Exception:
            log.exception("Master nicht erreichbar, um das Löschen zu melden")
        self.wiped = True
        self._stop.set()
        if (cmd or {}).get("shutdown", True):
            self.shutdown_fn()

    # --- Hauptschleife ---------------------------------------------------------
    def step(self) -> None:
        """Ein Durchlauf der Hauptschleife (auch von Tests benutzt)."""
        self._wake.clear()
        with self._lock:
            a, self.assignment = self.assignment, None
            wipe, self._wipe_cmd = self._wipe_cmd, None
        if wipe is not None:
            self.wipe_and_shutdown(wipe)
            return
        if a is not None:
            self._apply(a)
        # Auf eine Absage nicht sofort wieder fragen: die Antwort weckt die Schleife, und sie liefe ohne Pause im Kreis.
        if a is None or a.get("ok"):
            self.ask_master(beat=self.node is not None)

    def run(self) -> None:
        self.connect()
        while not self._stop.is_set():
            self.step()
            if self._stop.is_set():
                break
            self._wake.wait(RETRY_SECONDS if self.node is None else BEAT_SECONDS)
        self._stop_node()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()


def main(argv: list[str] | None = None) -> int:
    env = os.environ.get
    ap = argparse.ArgumentParser(prog="python -m virtualcompany.client",
                                 description="VirtualCompany Client: Rolle vom Master zugeteilt bekommen")
    ap.add_argument("--redis", default=env("VC_REDIS_URL", "redis://127.0.0.1:6379/0"),
                    help="Adresse des Redis auf dem Master (nur Intranet)")
    ap.add_argument("--machine", default=env("VC_MACHINE"),
                    help="Kennung dieses Rechners (Standard: pc-<MAC-Adresse>)")
    ap.add_argument("--mac", default=env("VC_MAC"),
                    help="MAC-Adresse statt der echten Netzwerkkarte (nur für Tests: mehrere Clients auf einem Rechner)")
    ap.add_argument("--model", default=env("VC_MODEL"), help="Ollama-Modell (Standard: das des Masters)")
    ap.add_argument("--ollama-url", default=env("VC_OLLAMA_URL"))
    ap.add_argument("--master-url", default=env("VC_MASTER_URL"),
                    help="Web-Adresse des Masters für den Modell-Download (Standard: Host von --redis, Port vom Master)")
    ap.add_argument("--data-dir", default=env("VC_DATA_DIR", DEFAULT_DATA_DIR),
                    help="Arbeitsordner (Modell, Zwischenspeicher, Logs): wird beim Beenden gelöscht")
    ap.add_argument("--wipe-path", action="append", default=[],
                    help="weiterer Pfad, der beim Beenden gelöscht wird (z. B. Ollama-Modelle); mehrfach möglich. "
                         "Umgebungsvariable VC_WIPE_PATHS: durch ':' getrennt")
    ap.add_argument("--shutdown-cmd", default=env("VC_SHUTDOWN_CMD", DEFAULT_SHUTDOWN),
                    help="Befehl zum Herunterfahren nach dem Löschen")
    ap.add_argument("--model-import-cmd", default=env("VC_MODEL_IMPORT_CMD", ""),
                    help="Befehl, der ein geholtes Modell anmeldet ({name}, {modelfile}, {path}); Standard: ollama create")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    wipe_paths = [p for p in (env("VC_WIPE_PATHS", "").split(":")) if p] + list(args.wipe_path)
    try:
        if args.master_url:
            require_intranet(args.master_url, "Master-Adresse")
        broker = make_broker("redis", args.redis)
    except NotIntranetError as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"Keine Verbindung zum Master-Bus: {e}", file=sys.stderr)
        return 3
    mac = normalize_mac(args.mac) if args.mac else mac_address()
    if args.mac and not mac:
        print(f"Fehler: --mac '{args.mac}' ist keine MAC-Adresse", file=sys.stderr)
        return 2
    client = Client(broker, args.machine or machine_id(mac), args.model, args.ollama_url, mac=mac,
                    data_dir=args.data_dir, shutdown_cmd=args.shutdown_cmd, wipe_paths=wipe_paths,
                    master_url=args.master_url, master_host=urlparse(args.redis).hostname,
                    model_import_cmd=args.model_import_cmd,
                    hardware=hardware_info(args.model, args.ollama_url))
    log.info("Rechner %s (%s, MAC %s) meldet sich beim Master und wartet auf die Freigabe",
             client.machine, client.hostname, client.mac)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: client.stop())
    client.run()
    broker.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
