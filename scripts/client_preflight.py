#!/usr/bin/env python
"""Client-Vorabprüfung: kann dieser Rechner dem Master beitreten?

    /opt/virtualcompany/.venv/bin/python scripts/client_preflight.py [--redis URL] [--master-url URL]
                                                                     [--data-dir DIR] [--model-file DATEI]

Liest dieselben Umgebungsvariablen wie der Client-Dienst (VC_REDIS_URL, VC_MASTER_URL, VC_DATA_DIR,
VC_OLLAMA_URL, VC_SHUTDOWN_CMD). Prüft: MAC-Adresse lesbar (Kennung für die Freigabe), Intranet-Wächter,
Master erreichbar (Redis und Web), Platz und RAM, Rechte zum Herunterfahren (root), Ollama und das Modell:
stimmt eine schon vorhandene Modelldatei mit der Prüfsumme des Masters überein? Fehlt sie, reicht der Platz?

Exit-Code 0 = kein FEHLER, 1 = mindestens ein FEHLER. Tests ersetzen ``Env`` durch eine Attrappe.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import socket
import sys
import urllib.error
import urllib.request
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.preflight import FAIL, OK, WARN, Result, _mask, render  # noqa: E402
from scripts.preflight import Env as _BaseEnv  # noqa: E402
from virtualcompany.common.identity import mac_address, normalize_mac  # noqa: E402
from virtualcompany.common.intranet import NotIntranetError, require_intranet  # noqa: E402

MIN_FREE_GB = 2.0           # Reserve zusätzlich zur Modellgröße
MIN_RAM_FREE_GB = 4.0       # Modell (ca. 2-3 GB) plus System im RAM-Overlay


class Env(_BaseEnv):
    def mac(self) -> str:
        try:
            return mac_address()
        except Exception:  # noqa: BLE001
            return ""

    def is_root(self) -> bool:
        return hasattr(os, "geteuid") and os.geteuid() == 0

    def tcp_ok(self, host: str, port: int, timeout: float = 3.0) -> tuple[bool, str]:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True, ""
        except OSError as e:
            return False, str(e)

    def http_json(self, url: str, timeout: float = 5.0):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url, timeout=timeout) as r:
                return json.loads(r.read()), ""
        except (urllib.error.URLError, OSError, ValueError) as e:
            return None, str(getattr(e, "reason", e))


def run_checks(env: Env, redis_url: str, master_url: str = "", data_dir: str = "", ollama_url: str = "",
               shutdown_cmd: str = "systemctl poweroff", model_file: str = "") -> list[Result]:
    out: list[Result] = []
    mac = normalize_mac(env.mac())
    if not mac:
        out.append(Result("MAC-Adresse", FAIL, "keine Netzwerkkarte lesbar (/sys/class/net): "
                          "ohne MAC kann die Leitstelle den Rechner nicht freigeben"))
    elif mac.startswith("02:"):
        out.append(Result("MAC-Adresse", WARN, f"{mac} ist eine Ersatzkennung (keine echte Karte gefunden)"))
    else:
        out.append(Result("MAC-Adresse", OK, f"{mac} (Kennung pc-{mac.replace(':', '')}): in der Leitstelle freigeben"))

    host, port = urlparse(redis_url).hostname or "", urlparse(redis_url).port or 6379
    if not master_url and host:
        master_url = f"http://{host}:8080"
    guard_ok = True
    for what, url in (("Redis-Adresse", redis_url), ("Master-Adresse", master_url), ("Ollama-Adresse", ollama_url)):
        if not url:
            continue
        try:
            require_intranet(url, what)
        except NotIntranetError as e:
            guard_ok = False
            out.append(Result("Intranet-Wächter", FAIL, str(e).replace(url, _mask(url))))
    if guard_ok:
        out.append(Result("Intranet-Wächter", OK, "alle Adressen liegen im eigenen Netz"))
    if not host:
        out.append(Result("Master erreichbar", FAIL, "VC_REDIS_URL fehlt oder enthält keinen Rechnernamen"))
    if not guard_ok or not host:
        return out + _local_checks(env, data_dir, ollama_url, shutdown_cmd, None, model_file)

    ok, msg = env.tcp_ok(host, port)
    if not ok:
        out.append(Result("Master erreichbar (Redis)", FAIL, f"{host}:{port}: {msg} - Kabel, Firewall (ufw) und "
                          "Redis-bind auf dem Master prüfen"))
    else:
        rok, rmsg = env.redis_ping(redis_url)
        out.append(Result("Master erreichbar (Redis)", OK if rok else FAIL,
                          f"{host}:{port}" if rok else f"Port offen, aber {rmsg} - Passwort in client.env?"))
    catalog, cerr = env.http_json(master_url.rstrip("/") + "/api/models")
    if catalog is None:
        out.append(Result("Master erreichbar (Web)", FAIL, f"{master_url}: {cerr}"))
    else:
        out.append(Result("Master erreichbar (Web)", OK, f"{master_url} ({len(catalog)} Modell(e) im Katalog)"))
    return out + _local_checks(env, data_dir, ollama_url, shutdown_cmd, catalog, model_file)


def _local_checks(env: Env, data_dir: str, ollama_url: str, shutdown_cmd: str, catalog,
                  model_file: str) -> list[Result]:
    out: list[Result] = []
    data_dir = data_dir or os.environ.get("VC_DATA_DIR", "/var/lib/virtualcompany-client")
    entry = None
    if catalog:
        entry = next((e for e in catalog if e.get("file") == model_file), None) if model_file else catalog[0]
    need_gb = (entry["size"] / 1e9 if entry else 0.0) + MIN_FREE_GB
    free = env.disk_free_gb(data_dir)
    wok, wmsg = env.writable(data_dir)
    if not wok:
        out.append(Result("Arbeitsordner", FAIL, f"{data_dir}: {wmsg}"))
    elif free is None:
        out.append(Result("Platz im Arbeitsordner", WARN, "nicht ermittelbar"))
    elif free < need_gb:
        out.append(Result("Platz im Arbeitsordner", FAIL, f"{free} GB frei in {data_dir}, gebraucht ca. "
                          f"{need_gb:.1f} GB (Modell + Reserve). Diskless: liegt der Ordner im RAM, braucht es "
                          "entsprechend mehr RAM"))
    else:
        out.append(Result("Platz im Arbeitsordner", OK, f"{free} GB frei in {data_dir} (gebraucht ca. {need_gb:.1f} GB)"))
    gb = env.ram_free_gb()
    if gb is None:
        out.append(Result("Arbeitsspeicher", WARN, "nicht ermittelbar"))
    elif gb < MIN_RAM_FREE_GB:
        out.append(Result("Arbeitsspeicher", WARN, f"{gb} GB frei (empfohlen >= {MIN_RAM_FREE_GB} für Modell + System)"))
    else:
        out.append(Result("Arbeitsspeicher", OK, f"{gb} GB frei"))

    if entry:
        local = str(Path(data_dir) / "models" / entry["file"])
        exists, size = env.file_info(local)
        if not exists:
            out.append(Result("Modell lokal", OK, f"{entry['file']} noch nicht geholt "
                              "(kommt nach der Freigabe vom Master)"))
        elif size != entry["size"]:
            out.append(Result("Modell lokal", FAIL, f"{local}: {size} statt {entry['size']} Bytes "
                              "(Abbruch beim Download?) - Datei löschen, der Client holt neu"))
        else:
            got = env.sha256(local)
            same = got == entry["sha256"]
            out.append(Result("Modell-Prüfsumme", OK if same else FAIL,
                              "stimmt mit dem Master überein" if same
                              else f"weicht ab ({got[:12]} statt {entry['sha256'][:12]}) - Datei löschen"))
    elif catalog is not None:
        out.append(Result("Modell im Katalog", WARN, "der Master bietet kein Modell an ([models] dir/file): "
                          "nur Regelbetrieb"))

    if not env.which("ollama"):
        out.append(Result("Ollama-Programm", WARN, "`ollama` nicht im PATH: ohne Ollama kein Sprachmodell "
                          "(Regelbetrieb)"))
    else:
        url = ollama_url or "http://127.0.0.1:11434"
        ok, msg = env.http_ok(url.rstrip("/") + "/api/tags")
        out.append(Result("Ollama", OK if ok else WARN, url if ok else f"{url}: {msg} (systemctl status ollama)"))

    exe = (shlex.split(shutdown_cmd) or [""])[0]
    if not env.which(exe):
        out.append(Result("Shutdown-Befehl", FAIL, f"'{exe}' nicht gefunden"))
    elif not env.is_root():
        out.append(Result("Shutdown-Befehl", WARN, f"'{shutdown_cmd}' braucht root: der Dienst muss als root laufen"))
    else:
        out.append(Result("Shutdown-Befehl", OK, f"{shutdown_cmd} (läuft als root)"))
    return out


def main(argv: list[str] | None = None, env: Env | None = None) -> int:
    e = os.environ.get
    ap = argparse.ArgumentParser(description="Client-Vorabprüfung für VirtualCompany")
    ap.add_argument("--redis", default=e("VC_REDIS_URL", ""))
    ap.add_argument("--master-url", default=e("VC_MASTER_URL", ""))
    ap.add_argument("--data-dir", default=e("VC_DATA_DIR", ""))
    ap.add_argument("--ollama-url", default=e("VC_OLLAMA_URL", ""))
    ap.add_argument("--shutdown-cmd", default=e("VC_SHUTDOWN_CMD", "systemctl poweroff"))
    ap.add_argument("--model-file", default="", help="Modelldatei im Katalog (Standard: die erste)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    results = run_checks(env or Env(), args.redis, args.master_url, args.data_dir, args.ollama_url,
                         args.shutdown_cmd, args.model_file)
    print(json.dumps([asdict(r) for r in results], ensure_ascii=False, indent=1) if args.json else render(results))
    return 1 if any(r.level == FAIL for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
