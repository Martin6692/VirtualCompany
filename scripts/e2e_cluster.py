#!/usr/bin/env python
"""Ende-zu-Ende-Lauf mit echten, getrennten Prozessen über ein echtes redis-server.

    PYTHONPATH=. python scripts/e2e_cluster.py [--minutes 10] [--tps 2] [--keep] [--workdir DIR]

Was gestartet wird (alles auf diesem Rechner, aber als eigene Prozesse mit eigener Redis-Verbindung):

    redis-server                         (freier Port, ohne Persistenz)
    python -m virtualcompany.master      (--broker redis, Lobby, Web auf 127.0.0.1)
    7 x python -m virtualcompany.client  (generisch, je mit eigener, fingierter MAC und eigenem Arbeitsordner)

Ablauf und Prüfungen:

    1. Alle 7 Clients stehen in der Warteschlange (Hardware, MAC), 6 werden per HTTP freigegeben
       (5 Firmen + Stadt-PC), der siebte bleibt ohne Platz ("alle Plätze vergeben").
    2. "Start" per HTTP, die Welt läuft; Ledger-Summe ist in jeder Stichprobe 0.
    3. Stichtag: Savegames entstehen automatisch, alle Rollen liefern ihren Stand.
    4. Client-Absturz (kill -9 einer Firma): Warnung, Rolle pausiert, die Welt läuft weiter, Wiederkehr mit Stand.
    5. Master-Absturz (kill -9) und Neustart: Start vom letzten Stichtag, Clients melden sich wieder, Weiterlauf.
    6. Manueller Spielstand, dann geordnetes Beenden: Endstand wird gesichert, alle Clients löschen ihren
       Arbeitsordner, melden "gelöscht" und beenden sich; der Shutdown-Befehl (touch <Marker>) wird ausgeführt.
    7. Logs aller Prozesse enthalten keinen Traceback.

Exit-Code 0, wenn alle Prüfungen bestehen. ``--minutes`` ist die Dauer des Normalbetriebs (Echtminuten) zwischen den
Störungen; die Störungen selbst kosten zusätzlich ca. 3 Minuten. Der pytest-Test (``RUN_SLOW=1``) fährt eine
kurze, beschleunigte Fassung.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
N_CLIENTS = 7
N_ROLES = 6                      # 5 Firmen + 1 Stadt-PC in config/welt-voll.toml


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Cluster:
    def __init__(self, workdir: Path, minutes: float, tps: float, checkpoint_minutes: float,
                 event_minutes: float, log=print):
        self.dir = workdir
        self.minutes, self.tps = minutes, tps
        self.checkpoint_minutes, self.event_minutes = checkpoint_minutes, event_minutes
        self.log = log
        self.results: list[tuple[str, bool, str]] = []
        self.procs: dict[str, subprocess.Popen] = {}
        self.redis_port, self.web_port = free_port(), free_port()
        self.redis_url = f"redis://127.0.0.1:{self.redis_port}/0"
        self.base = f"http://127.0.0.1:{self.web_port}"
        self.config_path = self.dir / "welt-e2e.toml"
        self.logs = self.dir / "logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONUNBUFFERED="1")
        for k in ("VC_BROKER", "VC_REDIS_URL", "VC_DB", "VC_SAVES_DIR", "VC_BACKUP_PATH", "VC_MACHINE", "VC_MAC"):
            self.env.pop(k, None)
        self.samples: list[dict] = []

    # --- Hilfen ----------------------------------------------------------------
    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append((name, bool(ok), detail))
        self.log(f"  [{'OK ' if ok else 'FEHLER'}] {name}" + (f"  ({detail})" if detail else ""))
        return bool(ok)

    def http(self, method: str, path: str, body: dict | None = None, timeout: float = 20.0):
        data = json.dumps(body if body is not None else {}).encode() if method != "GET" else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {}

    def state(self) -> dict:
        return self.http("GET", "/api/state")[1]

    def wait(self, cond, seconds: float, what: str, every: float = 0.5):
        end = time.time() + seconds
        last = None
        while time.time() < end:
            try:
                last = cond()
                if last:
                    return last
            except Exception:
                pass
            time.sleep(every)
        self.log(f"    Zeitüberschreitung: {what}")
        return None

    def spawn(self, name: str, args: list[str], cwd: Path | None = None) -> subprocess.Popen:
        out = open(self.logs / f"{name}.log", "ab")
        p = subprocess.Popen([sys.executable, *args], cwd=str(cwd or ROOT), env=self.env, stdout=out, stderr=out)
        self.procs[name] = p
        return p

    # --- Aufbau ----------------------------------------------------------------
    def write_config(self) -> None:
        text = (ROOT / "config" / "welt-voll.toml").read_text(encoding="utf-8")
        for old, new in [('url = "redis://127.0.0.1:6379/0"', f'url = "{self.redis_url}"'),
                         ('path = "data/runtime/welt.sqlite"', f'path = "{self.dir / "welt.sqlite"}"'),
                         ('host = "0.0.0.0"', 'host = "127.0.0.1"'), ("port = 8080", f"port = {self.web_port}"),
                         ("ticks_per_second = 2.0", f"ticks_per_second = {self.tps}")]:
            assert old in text, old
            text = text.replace(old, new)
        text += (f'\n[savegame]\ncheckpoint_minutes = {self.checkpoint_minutes}\ncheckpoint_timeout_seconds = 30\n'
                 f'end_timeout_seconds = 60\nkeep_auto = 30\ndir = "{self.dir / "saves"}"\n'
                 f'\n[backup]\npath = "{self.dir / "backup"}"\n'
                 f'\n[central]\nenabled = true\nevent_minutes = {self.event_minutes}\n')
        self.config_path.write_text(text, encoding="utf-8")

    def start_redis(self) -> None:
        if not shutil.which("redis-server"):
            raise SystemExit("redis-server ist nicht installiert")
        (self.dir / "redis").mkdir(exist_ok=True)
        out = open(self.logs / "redis.log", "ab")
        self.procs["redis"] = subprocess.Popen(
            ["redis-server", "--port", str(self.redis_port), "--bind", "127.0.0.1", "--save", "", "--appendonly",
             "no", "--dir", str(self.dir / "redis")], stdout=out, stderr=out)
        sys.path.insert(0, str(ROOT))
        from virtualcompany.master.broker import RedisBroker
        for _ in range(100):
            try:
                RedisBroker(self.redis_url).close()
                return
            except Exception:
                time.sleep(0.1)
        raise SystemExit("redis-server startet nicht")

    def start_master(self, name: str = "master") -> None:
        self.spawn(name, ["-m", "virtualcompany.master", "--config", str(self.config_path), "--broker", "redis",
                          "--host", "127.0.0.1", "--port", str(self.web_port)])
        up = self.wait(lambda: self.http("GET", "/api/state", timeout=2)[0] == 200, 60, "Master antwortet")
        if not up:
            raise SystemExit("Master startet nicht, siehe " + str(self.logs / f"{name}.log"))

    def mac(self, i: int) -> str:
        return f"02:e2:e0:00:00:{i:02x}"

    def machine_id(self, i: int) -> str:
        return "pc-" + self.mac(i).replace(":", "")

    def client_dir(self, i: int) -> Path:
        return self.dir / f"client{i}"

    def shutdown_marker(self, i: int) -> Path:
        return self.dir / f"shutdown-{i}.marker"

    def start_client(self, i: int) -> None:
        d = self.client_dir(i)
        (d / "models").mkdir(parents=True, exist_ok=True)
        (d / "models" / "zwischenspeicher.bin").write_text("x" * 1000)      # soll beim Beenden verschwinden
        (d / "log.txt").write_text(f"Client {i}\n")
        self.spawn(f"client{i}", ["-m", "virtualcompany.client", "--redis", self.redis_url, "--mac", self.mac(i),
                                  "--data-dir", str(d), "--shutdown-cmd", f"touch {self.shutdown_marker(i)}"],
                   cwd=self.dir)

    def kill(self, name: str, sig=signal.SIGKILL) -> None:
        p = self.procs.get(name)
        if p and p.poll() is None:
            p.send_signal(sig)
            p.wait(timeout=15)

    def stop_all(self) -> None:
        for name, p in list(self.procs.items()):
            if p.poll() is None:
                p.terminate()
        for name, p in list(self.procs.items()):
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()

    # --- Beobachten ------------------------------------------------------------
    def sample(self, label: str = "") -> dict:
        s = self.state()
        stats = [(c.get("status") or {}).get("stats") or {} for c in s.get("cities", [])]
        pop = sum(st.get("citizens", 0) for st in stats)
        row = {"t": round(time.time() - self.t0, 1), "label": label, "tick": s.get("tick"), "phase": s.get("phase"),
               "ledger": s.get("money", {}).get("total"), "online": sum(1 for n in s.get("nodes", []) if n.get("online")),
               "firmen": {f["id"]: f["balance"] for f in s.get("firms", [])},
               "buerger": pop,
               "stimmung": round(sum(st.get("mood", 0) * st.get("citizens", 0) for st in stats) / max(1, pop), 1),
               "arbeitslos": (s.get("labor") or {}).get("unemployment")}
        self.samples.append(row)
        return row

    def machine(self, i: int) -> dict | None:
        mid = self.machine_id(i)
        return next((m for m in self.state().get("machines", []) if m["machine"] == mid), None)

    def node_of(self, i: int) -> dict | None:
        m = self.machine(i)
        if not m or not m.get("node"):
            return None
        return next((n for n in self.state().get("nodes", []) if n["id"] == m["node"]), None)

    # --- Der Ablauf ------------------------------------------------------------
    def run(self) -> bool:
        L = self.log
        self.t0 = time.time()
        L(f"Arbeitsordner {self.dir}  (Redis {self.redis_port}, Web {self.web_port})")
        self.write_config()
        self.start_redis()
        self.start_master()
        for i in range(1, N_CLIENTS + 1):
            self.start_client(i)

        L("1. Anmeldung und Freigabe")
        ok = self.wait(lambda: len([m for m in self.state()["machines"] if m["status"] == "waiting"]) == N_CLIENTS,
                       60, "7 Clients in der Warteschlange")
        if not self.check("7 Clients warten auf Freigabe", ok):
            return False
        macs = {m["mac"] for m in self.state()["machines"]}
        hw = [m["hardware"] for m in self.state()["machines"]]
        self.check("eigene MACs und Hardware gemeldet", macs == {self.mac(i) for i in range(1, N_CLIENTS + 1)}
                   and all(h.get("cores") for h in hw), f"{len(macs)} MACs")
        self.check("Welt wartet in der Lobby", self.state()["phase"] == "lobby")
        t_lobby = self.state()["tick"]
        time.sleep(2)
        self.check("Uhr steht in der Lobby", self.state()["tick"] == t_lobby)
        approvals = [self.http("POST", f"/api/machines/{self.machine_id(i)}/approve")
                     for i in range(1, N_CLIENTS + 1)]
        self.check("6 Rollen vergeben", sum(1 for st, b in approvals if st == 200 and b.get("ok")) == N_ROLES,
                   str([b.get("node") or b.get("error") for _st, b in approvals]))
        self.check("siebter Client bekommt keinen Platz", approvals[-1][0] == 409, str(approvals[-1][1]))
        roles = {i: (approvals[i - 1][1].get("node")) for i in range(1, N_ROLES + 1)}
        ok = self.wait(lambda: all(n["online"] for n in self.state()["nodes"]) and len(self.state()["nodes"]) >= N_ROLES,
                       60, "alle Rollen online")
        self.check("alle 6 Rollen online (Knoten gestartet)", ok, str([(n["id"], n["online"]) for n in self.state()["nodes"]]))
        if not ok:
            return False

        L("2. Start und Lauf")
        st, body = self.http("POST", "/api/sim/start")
        self.check("Start per HTTP", st == 200 and body.get("ok"), str(body))
        self.t_start = time.time()
        ok = self.wait(lambda: self.state()["tick"] > t_lobby + 30, 60, "Welt läuft")
        self.check("Ticks laufen", ok)
        s0 = self.sample("start")
        time.sleep(min(30.0, self.minutes * 60 * 0.1))
        s1 = self.sample("lauf")
        self.check("Welt schreitet voran", s1["tick"] > s0["tick"], f"Tick {s0['tick']} -> {s1['tick']}")
        self.check("Ledger-Summe 0", s1["ledger"] == 0)

        L("3. Stichtag")
        ok = self.wait(lambda: any(s["kind"] == "auto" for s in self.http("GET", "/api/saves")[1]),
                       self.checkpoint_minutes * 60 + 60, "erster automatischer Stichtag")
        self.check("automatischer Stichtag legt ein Savegame an", ok)
        saves = self.http("GET", "/api/saves")[1]
        full = saves[0] if saves else {}
        self.check("Savegame enthält alle Rollen", len(full.get("nodes", [])) >= N_ROLES if isinstance(full.get("nodes"), list)
                   else (full.get("nodes") or 0) >= N_ROLES, str(full.get("nodes")))
        self.check("Stichtag nicht offen (keine fehlenden Knoten)", self.state()["checkpoint"]["pending"] == []
                   or self.wait(lambda: self.state()["checkpoint"]["pending"] == [], 40, "Stichtag fertig"))

        L("4. Client-Absturz")
        victim = 2                                         # Firma-2 (Bäckerei)
        vnode = roles[victim]
        tick_before = self.state()["tick"]
        self.kill(f"client{victim}", signal.SIGKILL)
        ok = self.wait(lambda: any("antwortet nicht mehr" in w["text"] and w.get("node") == vnode
                                   for w in self.state()["warnings"]), 90, "Warnung zum abgestürzten Client")
        self.check("Warnung: Client antwortet nicht mehr", ok, vnode)
        n = self.node_of(victim)
        self.check("Rolle als offline/pausiert gemeldet", bool(n) and (not n["online"] or n.get("paused") or n.get("frozen")),
                   str(n))
        t2 = self.state()["tick"]
        time.sleep(5)
        t3 = self.state()["tick"]
        self.check("Welt läuft weiter (Tick steigt)", t3 > t2 and t2 > tick_before, f"{tick_before} -> {t2} -> {t3}")
        self.check("Ledger weiter 0 beim Ausfall", self.sample("ausfall")["ledger"] == 0)
        self.start_client(victim)
        ok = self.wait(lambda: (self.node_of(victim) or {}).get("online") and not any(
            "antwortet nicht mehr" in w["text"] and w.get("node") == vnode for w in self.state()["warnings"]),
            90, "Client wieder da")
        self.check("Client kehrt zurück, Warnung erledigt, Rolle läuft wieder", ok)
        self.check("Rolle wieder dieselbe", (self.machine(victim) or {}).get("node") == vnode)

        L("Normalbetrieb")
        rest = self.t_start + self.minutes * 60 * 0.5 - time.time()
        if rest > 0:
            time.sleep(rest)
        self.sample("halbzeit")

        L("5. Master-Absturz und Neustart")
        self.wait(lambda: self.http("GET", "/api/saves")[1], 5, "Savegame vorhanden")
        saves = self.http("GET", "/api/saves")[1]
        last_save = max(saves, key=lambda s: s["tick"])
        tick_at_crash = self.state()["tick"]
        self.kill("master", signal.SIGKILL)
        time.sleep(1)
        self.start_master("master2")
        s = self.state()
        self.check("Neustart vom letzten Stichtag", s["tick"] >= last_save["tick"] and s["tick"] <= tick_at_crash,
                   f"Stichtag {last_save['tick']}, Absturz {tick_at_crash}, jetzt {s['tick']}")
        self.check("Welt wartet nach Neustart (Lobby/pausiert)", s["phase"] in ("lobby", "paused"), s["phase"])
        ok = self.wait(lambda: sum(1 for m in self.state()["machines"] if m["status"] in ("online", "approved") and m["node"])
                       >= N_ROLES, 90, "Clients melden sich wieder")
        self.check("alle Clients melden sich beim neuen Master (Rollen bleiben)", ok,
                   str([(m["machine"][-2:], m["status"], m["node"]) for m in self.state()["machines"]]))
        t_restart = self.state()["tick"]
        st, body = self.http("POST", "/api/sim/start")
        self.check("Start nach Master-Neustart", st == 200 and body.get("ok"), str(body))
        ok = self.wait(lambda: self.state()["tick"] > t_restart + 30, 90, "Welt läuft nach Neustart")
        self.check("Welt läuft nach Neustart weiter", ok)
        ok = self.wait(lambda: all(n["online"] for n in self.state()["nodes"]), 60, "alle online")
        self.check("alle Rollen online nach Neustart", ok)
        s2 = self.sample("nach-neustart")
        self.check("Ledger-Summe 0 nach Neustart", s2["ledger"] == 0)

        L("Normalbetrieb bis Ende")
        rest = self.t_start + self.minutes * 60 - time.time()
        if rest > 0:
            time.sleep(rest)
        s3 = self.sample("ende")
        self.check("Welt nach dem Lauf in Ordnung", s3["ledger"] == 0 and s3["online"] >= N_ROLES,
                   f"Tick {s3['tick']}, {s3['buerger']} Bürger, Stimmung {s3['stimmung']}")

        L("6. Speichern und geordnetes Beenden")
        st, body = self.http("POST", "/api/saves", {"name": "E2E manuell"}, timeout=60)
        self.check("manueller Spielstand per HTTP", st == 200 and body.get("ok"), str(body.get("error", "")))
        st, body = self.http("POST", "/api/sim/stop")
        self.check("Beenden per HTTP", st == 200 and body.get("ok"), str(body))
        ok = self.wait(lambda: self.state()["phase"] == "ended", 120, "Phase beendet")
        self.check("Master meldet 'beendet'", ok)
        self.check("Endstand gesichert", any(str(s["name"]).startswith("Endstand") for s in self.http("GET", "/api/saves")[1]))

        def all_gone():
            return all(self.procs[f"client{i}"].poll() is not None for i in range(1, N_CLIENTS + 1))
        ok = self.wait(all_gone, 60, "Clients beenden sich")
        self.check("alle 7 Clients haben sich beendet", ok,
                   str({i: self.procs[f"client{i}"].poll() for i in range(1, N_CLIENTS + 1)}))
        self.check("Clients löschten ihren Arbeitsordner", all(not self.client_dir(i).exists() for i in range(1, N_CLIENTS + 1)),
                   str([i for i in range(1, N_CLIENTS + 1) if self.client_dir(i).exists()]))
        self.check("Shutdown-Befehl wurde ausgeführt", all(self.shutdown_marker(i).exists() for i in range(1, N_CLIENTS + 1)))
        self.check("Ledger nach dem Ende 0", self.state()["money"]["total"] == 0)
        self.check("kein offenes Löschen mehr beim Master", not any("Beenden nicht erreichbar" in w["text"]
                                                                  for w in self.state()["warnings"]))
        return True

    def finish(self) -> bool:
        self.stop_all()
        bad = []
        for f in sorted(self.logs.glob("*.log")):
            txt = f.read_text(errors="replace")
            n = txt.count("Traceback (most recent call last)")
            if n:
                bad.append(f"{f.name}: {n}")
        self.check("keine Tracebacks in den Logs", not bad, ", ".join(bad))
        return all(ok for _n, ok, _d in self.results)


def run_e2e(minutes: float = 10.0, tps: float = 2.0, workdir: str | None = None, keep: bool = False,
            checkpoint_minutes: float = 1.0, event_minutes: float = 3.0, log=print) -> tuple[bool, Cluster]:
    base = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="vc-e2e-"))
    base.mkdir(parents=True, exist_ok=True)
    cl = Cluster(base, minutes, tps, checkpoint_minutes, event_minutes, log=log)
    try:
        try:
            cl.run()
        except Exception as e:
            import traceback
            cl.check("Lauf ohne Ausnahme", False, f"{type(e).__name__}: {e}")
            log(traceback.format_exc())
        ok = cl.finish()
    finally:
        cl.stop_all()
    log("\nZusammenfassung der Stichproben:")
    for s in cl.samples:
        log(f"  {s['t']:>7}s {s['label']:<14} Tick {s['tick']}  online {s['online']}  Bürger {s['buerger']}  "
            f"Stimmung {s['stimmung']}  arbeitslos {s['arbeitslos']}  Ledger {s['ledger']}")
    fails = [(n, d) for n, ok_, d in cl.results if not ok_]
    log(f"\n{len(cl.results) - len(fails)} von {len(cl.results)} Prüfungen bestanden. Logs: {cl.logs}")
    for n, d in fails:
        log(f"  FEHLER: {n} {d}")
    if not keep and ok:
        shutil.rmtree(base, ignore_errors=True)
    return ok, cl


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--minutes", type=float, default=10.0, help="Dauer des Normalbetriebs in Echtminuten")
    ap.add_argument("--tps", type=float, default=2.0, help="Ticks pro Sekunde (1 Tick = 1 Weltstunde)")
    ap.add_argument("--checkpoint-minutes", type=float, default=1.0)
    ap.add_argument("--workdir")
    ap.add_argument("--keep", action="store_true", help="Arbeitsordner (Logs, Datenbank) behalten")
    args = ap.parse_args(argv)
    ok, _ = run_e2e(args.minutes, args.tps, args.workdir, args.keep, args.checkpoint_minutes)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
