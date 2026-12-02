#!/usr/bin/env python
"""Master-Vorabprüfung: ist dieser Rechner bereit für einen echten Lauf?

    /opt/virtualcompany/.venv/bin/python scripts/preflight.py [--config /etc/virtualcompany/welt.toml]
                                                              [--ollama] [--json] [--min-free-gb 5]

Prüft (jeweils OK / WARNUNG / FEHLER):
    Python-Version (>= 3.11), Pakete (flask, waitress, redis), Weltkonfiguration und Intranet-Wächter,
    redis-server/valkey und Redis-Verbindung (mit Passwort aus VC_REDIS_URL), Schreibrechte auf Datenbank-,
    Savegame-, Backup- und Modellordner, Backup auf einem zweiten Laufwerk, freier RAM und Plattenplatz,
    Modelldatei und Prüfsumme (wenn [models] file gesetzt ist), optional Ollama.

Exit-Code 0 = kein FEHLER (Warnungen sind erlaubt), 1 = mindestens ein FEHLER.
Die Umgebung (Python, Redis, Platte, RAM ...) steckt in der Klasse ``Env``; die Tests ersetzen sie durch eine
Attrappe. Läuft ohne Internet: geprüft werden nur Intranet-Adressen.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from virtualcompany.common.config import ConfigError, load_config  # noqa: E402
from virtualcompany.common.intranet import NotIntranetError, require_intranet  # noqa: E402

OK, WARN, FAIL = "ok", "warnung", "fehler"
MIN_PYTHON = (3, 11)
MIN_RAM_FREE_GB = 2.0
WARN_RAM_FREE_GB = 4.0


@dataclass
class Result:
    name: str
    level: str
    detail: str = ""


class Env:
    """Alles, was die Prüfung vom Rechner wissen muss. Tests überschreiben die Methoden."""

    def python_version(self) -> tuple[int, int, int]:
        return tuple(sys.version_info[:3])  # type: ignore[return-value]

    def has_module(self, name: str) -> bool:
        return importlib.util.find_spec(name) is not None

    def which(self, cmd: str) -> str | None:
        return shutil.which(cmd)

    def environ(self, key: str, default: str = "") -> str:
        return os.environ.get(key, default)

    def redis_ping(self, url: str) -> tuple[bool, str]:
        try:
            import redis
            redis.Redis.from_url(url, socket_connect_timeout=3, socket_timeout=3).ping()
            return True, "PONG"
        except Exception as e:  # noqa: BLE001 - jede Ursache wird als Text gemeldet
            return False, f"{type(e).__name__}: {e}"

    def ram_free_gb(self) -> float | None:
        try:
            for ln in Path("/proc/meminfo").read_text().splitlines():
                if ln.startswith("MemAvailable:"):
                    return round(int(ln.split()[1]) / 1024 / 1024, 2)
        except (OSError, ValueError, IndexError):
            pass
        return None

    @staticmethod
    def _existing(path: str) -> Path:
        p = Path(path)
        while not p.exists() and p != p.parent:
            p = p.parent
        return p

    def disk_free_gb(self, path: str) -> float | None:
        try:
            return round(shutil.disk_usage(self._existing(path)).free / 1e9, 1)
        except OSError:
            return None

    def device_of(self, path: str) -> int | None:
        try:
            return self._existing(path).stat().st_dev
        except OSError:
            return None

    def writable(self, path: str) -> tuple[bool, str]:
        """Kann ein Ordner (notfalls samt fehlender Eltern) beschrieben werden? Legt nichts Bleibendes an."""
        p = Path(path)
        if p.exists() and not p.is_dir():
            return False, "ist kein Ordner"
        anchor = self._existing(path)
        try:
            with tempfile.NamedTemporaryFile(dir=anchor, prefix=".vc-preflight-"):
                pass
        except OSError as e:
            return False, str(e)
        return True, "" if p.exists() else f"existiert noch nicht, wird angelegt (unter {anchor})"

    def file_info(self, path: str) -> tuple[bool, int]:
        p = Path(path)
        return p.is_file(), (p.stat().st_size if p.is_file() else 0)

    def read_text(self, path: str) -> str:
        return Path(path).read_text()

    def sha256(self, path: str) -> str:
        from virtualcompany.common.modelstore import sha256_file
        return sha256_file(path)

    def http_ok(self, url: str, timeout: float = 4.0) -> tuple[bool, str]:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url, timeout=timeout) as r:
                return 200 <= r.status < 300, f"HTTP {r.status}"
        except (urllib.error.URLError, OSError, ValueError) as e:
            return False, str(getattr(e, "reason", e))


def _mask(url: str) -> str:
    u = urlparse(url)
    return url.replace(f":{u.password}@", ":***@") if u.password else url


def check_python(env: Env) -> list[Result]:
    v = env.python_version()
    txt = ".".join(map(str, v))
    if v[:2] < MIN_PYTHON:
        return [Result("Python", FAIL, f"{txt} ist zu alt, nötig ist >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]} "
                       "(Ubuntu 22.04 hat 3.10: Ubuntu 24.04 oder neuer verwenden)")]
    return [Result("Python", OK, txt)]


def check_modules(env: Env) -> list[Result]:
    missing = [m for m in ("flask", "waitress", "redis") if not env.has_module(m)]
    if missing:
        return [Result("Python-Pakete", FAIL, "fehlen: " + ", ".join(missing)
                       + " (offline: pip install --no-index --find-links wheelhouse -r requirements.txt)")]
    return [Result("Python-Pakete", OK, "flask, waitress, redis")]


def check_config(env: Env, config_path: str, redis_override: str = "", ollama_url: str = ""):
    """Gibt (Ergebnisse, Config oder None) zurück. Der Intranet-Wächter prüft Redis-, Ollama- und Master-Adresse."""
    try:
        cfg = load_config(config_path)
    except (ConfigError, OSError, ValueError) as e:
        return [Result("Konfiguration", FAIL, f"{config_path}: {e}")], None
    out = [Result("Konfiguration", OK, f"{config_path} ({len(cfg.firms)} Firmen, {len(cfg.cities)} Städte)")]
    guards = {"Redis-Adresse": (redis_override or cfg.broker_url) if cfg.broker_type == "redis" else "",
              "Ollama-Adresse": ollama_url or env.environ("VC_OLLAMA_URL"),
              "Master-Adresse (VC_MASTER_URL)": env.environ("VC_MASTER_URL")}
    bad = False
    for what, url in guards.items():
        if not url:
            continue
        try:
            require_intranet(url, what)
        except NotIntranetError as e:
            bad = True
            out.append(Result("Intranet-Wächter", FAIL, str(e).replace(url, _mask(url))))
    if not bad:
        out.append(Result("Intranet-Wächter", OK, "alle Adressen liegen im eigenen Netz"))
    return out, cfg


def check_redis(env: Env, cfg, redis_override: str = "") -> list[Result]:
    out: list[Result] = []
    if not (env.which("redis-server") or env.which("valkey-server")):
        out.append(Result("Redis-Programm", WARN, "weder redis-server noch valkey-server im PATH "
                          "(egal, wenn Redis auf einem anderen Rechner im Intranet läuft)"))
    if cfg.broker_type != "redis":
        return out + [Result("Redis", WARN, f"Broker ist '{cfg.broker_type}': im echten Lauf muss er 'redis' sein")]
    url = redis_override or cfg.broker_url
    ok, msg = env.redis_ping(url)
    if ok:
        return out + [Result("Redis-Verbindung", OK, _mask(url))]
    low = msg.lower()
    hint = ""
    if any(w in low for w in ("auth", "password", "noauth", "wrongpass")):
        hint = " - Passwort stimmt nicht: VC_REDIS_URL bzw. /etc/virtualcompany/env prüfen"
    elif any(w in low for w in ("refused", "timeout", "connect")):
        hint = " - läuft der Dienst? systemctl status redis-server (bzw. valkey-server)"
    return out + [Result("Redis-Verbindung", FAIL, f"{_mask(url)}: {msg}{hint}")]


def check_dirs(env: Env, cfg, min_free_gb: float) -> list[Result]:
    out: list[Result] = []
    db_dir = str(Path(cfg.db_path).parent)
    saves = cfg.saves_dir or str(Path(cfg.db_path).parent / "saves")
    for label, path in (("Datenordner", db_dir), ("Savegames", saves), ("Backup", cfg.backup_path),
                        ("Modelle", cfg.models_dir)):
        ok, msg = env.writable(path)
        out.append(Result(f"Schreibrecht {label}", OK if ok else FAIL, path + (f" ({msg})" if msg else "")))
    d_main, d_backup = env.device_of(db_dir), env.device_of(cfg.backup_path)
    if d_main is not None and d_main == d_backup:
        out.append(Result("Backup auf zweitem Laufwerk", WARN,
                          f"{cfg.backup_path} liegt auf demselben Laufwerk wie die Datenbank: "
                          "ein Plattenausfall nähme beides mit (VC_BACKUP_PATH auf /mnt/backup o. ä. setzen)"))
    else:
        out.append(Result("Backup auf zweitem Laufwerk", OK, cfg.backup_path))
    free = env.disk_free_gb(db_dir)
    if free is None:
        out.append(Result("Plattenplatz", WARN, "nicht ermittelbar"))
    elif free < 1:
        out.append(Result("Plattenplatz", FAIL, f"nur {free} GB frei in {db_dir}"))
    elif free < min_free_gb:
        out.append(Result("Plattenplatz", WARN, f"{free} GB frei in {db_dir} (empfohlen >= {min_free_gb})"))
    else:
        out.append(Result("Plattenplatz", OK, f"{free} GB frei in {db_dir}"))
    bfree = env.disk_free_gb(cfg.backup_path)
    if bfree is not None and bfree < 1:
        out.append(Result("Plattenplatz Backup", FAIL, f"nur {bfree} GB frei in {cfg.backup_path}"))
    return out


def check_ram(env: Env) -> list[Result]:
    gb = env.ram_free_gb()
    if gb is None:
        return [Result("Arbeitsspeicher", WARN, "nicht ermittelbar")]
    if gb < MIN_RAM_FREE_GB:
        return [Result("Arbeitsspeicher", FAIL, f"nur {gb} GB frei (mindestens {MIN_RAM_FREE_GB})")]
    if gb < WARN_RAM_FREE_GB:
        return [Result("Arbeitsspeicher", WARN, f"{gb} GB frei (empfohlen >= {WARN_RAM_FREE_GB})")]
    return [Result("Arbeitsspeicher", OK, f"{gb} GB frei")]


def check_model(env: Env, cfg, verify_hash: bool = True) -> list[Result]:
    if not cfg.model_file:
        return [Result("Modelldatei", WARN, "[models] file ist nicht gesetzt: Clients arbeiten nur mit Regeln, "
                       "solange sie nicht selbst ein Ollama-Modell haben (VC_MODEL)")]
    path = str(Path(cfg.models_dir) / cfg.model_file)
    exists, size = env.file_info(path)
    if not exists:
        return [Result("Modelldatei", FAIL, f"{path} fehlt (Datei auf den Master kopieren)")]
    out = [Result("Modelldatei", OK, f"{path} ({size / 1e9:.2f} GB)")]
    if not cfg.model_name:
        out.append(Result("Modellname", WARN, "[models] name fehlt: der Ollama-Name wird aus dem Dateinamen abgeleitet"))
    side = path + ".sha256"
    if env.file_info(side)[0]:
        try:
            want = env.read_text(side).split()[0].lower()
        except (OSError, IndexError):
            want = ""
        if verify_hash and want:
            got = env.sha256(path)
            out.append(Result("Modell-Prüfsumme", OK if got == want else FAIL,
                              "stimmt mit .sha256 überein" if got == want
                              else f"weicht ab: {got[:12]} statt {want[:12]}"))
    else:
        out.append(Result("Modell-Prüfsumme", WARN, f"{side} fehlt: der Master rechnet sie beim ersten Zugriff "
                          "selbst aus (dauert bei großen Dateien). Besser: sha256sum DATEI > DATEI.sha256"))
    return out


def check_ollama(env: Env, url: str) -> list[Result]:
    try:
        require_intranet(url, "Ollama-Adresse")
    except NotIntranetError as e:
        return [Result("Ollama", FAIL, str(e))]
    ok, msg = env.http_ok(url.rstrip("/") + "/api/tags")
    if ok:
        return [Result("Ollama", OK, url)]
    return [Result("Ollama", WARN, f"{url} nicht erreichbar ({msg}); auf dem Master optional, "
                   "die Clients bringen ihr eigenes Ollama mit")]


def run_checks(env: Env, config_path: str, redis_override: str = "", ollama_url: str = "",
               check_ollama_too: bool = False, min_free_gb: float = 5.0, verify_hash: bool = True) -> list[Result]:
    res = check_python(env) + check_modules(env)
    cfg_res, cfg = check_config(env, config_path, redis_override, ollama_url)
    res += cfg_res
    if cfg is not None:
        res += check_redis(env, cfg, redis_override)
        res += check_dirs(env, cfg, min_free_gb)
        res += check_model(env, cfg, verify_hash)
    res += check_ram(env)
    if check_ollama_too:
        res += check_ollama(env, ollama_url or env.environ("VC_OLLAMA_URL") or "http://127.0.0.1:11434")
    return res


def render(results: list[Result]) -> str:
    sym = {OK: "OK      ", WARN: "WARNUNG ", FAIL: "FEHLER  "}
    lines = [f"[{sym[r.level]}] {r.name}" + (f": {r.detail}" if r.detail else "") for r in results]
    n_fail = sum(r.level == FAIL for r in results)
    n_warn = sum(r.level == WARN for r in results)
    lines += ["", "Ergebnis: " + ("BEREIT" if not n_fail else "NICHT BEREIT")
              + f" ({n_fail} Fehler, {n_warn} Warnungen)"]
    return "\n".join(lines)


def main(argv: list[str] | None = None, env: Env | None = None) -> int:
    default_cfg = "/etc/virtualcompany/welt.toml"
    if not Path(default_cfg).exists():
        default_cfg = str(ROOT / "config" / "welt.toml")
    ap = argparse.ArgumentParser(description="Master-Vorabprüfung für VirtualCompany")
    ap.add_argument("--config", default=os.environ.get("VC_CONFIG", default_cfg))
    ap.add_argument("--redis", default="", help="Redis-Adresse statt der aus Konfiguration/VC_REDIS_URL")
    ap.add_argument("--ollama", action="store_true", help="auch Ollama prüfen (optional)")
    ap.add_argument("--ollama-url", default="")
    ap.add_argument("--min-free-gb", type=float, default=5.0)
    ap.add_argument("--no-hash", action="store_true", help="Modell-Prüfsumme nicht nachrechnen (schneller)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    results = run_checks(env or Env(), args.config, args.redis, args.ollama_url, args.ollama,
                         args.min_free_gb, not args.no_hash)
    print(json.dumps([asdict(r) for r in results], ensure_ascii=False, indent=1) if args.json else render(results))
    return 1 if any(r.level == FAIL for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
