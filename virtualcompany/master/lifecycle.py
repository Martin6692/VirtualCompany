"""Lebenszyklus der Simulation: Phasen, gemeinsamer Stichtag, Savegames, geordnetes Beenden, Wächter.

Phasen der Welt:
    lobby    Die Uhr steht. Der Master ist allein oder Clients melden sich und warten auf ihre Freigabe.
    running  Die Welt läuft.
    paused   Von Hand angehalten.
    ending   Der Master holt den Endstand, befiehlt allen Clients "löschen und herunterfahren".
    ended    Fertig.

Stichtag (Checkpoint): Alle `checkpoint_minutes` Echt-Minuten nennt der Master einen Tick N. Während der
Stichtag läuft, steht die Uhr (Barriere). Jeder Knoten schickt seinen Zustand; die Nachricht kommt auf demselben
Kanal wie die Kontenmeldung von Tick N, also erst nachdem der Knoten alles zu Tick N erledigt und seine Aufträge
gesendet hat. Haben alle geantwortet, kopiert der Master die Datenbank (Ledger + Knotenstände) als EIN
Savegame. Fehlt jemand (Zeitüberschreitung), zählt dieser Stichtag nicht. Rollen ohne laufenden Client sind
eingefroren: Sie nehmen nicht teil, ihr letzter vollständiger Stand bleibt in der Datenbank.

Dieses Modul ist ein Mixin für `World` (siehe world.py).
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from virtualcompany.common import messages as m

log = logging.getLogger(__name__)

PHASES = ("lobby", "running", "paused", "ending", "ended")


class CheckpointError(Exception):
    """Der Stichtag ist nicht zustande gekommen (Begründung im Text)."""


@dataclass
class Barrier:
    id: str
    tick: int
    kind: str
    name: str
    final: bool
    started: float
    timeout: float
    expected: set[str]
    received: dict[str, dict[str, Any]] = field(default_factory=dict)
    done: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Any] | None = None
    error: str | None = None

    @property
    def pending(self) -> list[str]:
        return sorted(self.expected - set(self.received))


class LifecycleMixin:
    # Wird von World gesetzt: phase, freeze_missing, warnings, registry, saves, backup, _lock, _step_lock,
    # _barrier, last_checkpoint, _next_checkpoint, broker, ledger, nodes, config, tick, logs

    # --- Phasen ----------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self.phase == "running"

    @running.setter
    def running(self, value: bool) -> None:
        if value:
            self.start()
        elif self.phase == "running":
            self.phase = "paused"

    def start(self) -> None:
        """Die Uhr läuft (aus Lobby, Pause oder nach dem Ende)."""
        with self._lock:
            if self.phase == "ending":
                raise ValueError("Die Simulation wird gerade beendet")
            if self.phase == "running":
                return
            self.phase = "running"
            self._reset_checkpoint_timer()
            self.logs.add("master", "Welt läuft", tick=self.tick)
        self._push_states(only_unsynced=True)

    def start_sim(self) -> None:
        """Start durch die Leitstelle. Rollen, deren Client noch fehlt, bleiben eingefroren, bis er kommt."""
        self.freeze_missing = True
        self.start()

    def pause(self) -> None:
        with self._lock:
            if self.phase == "running":
                self.phase = "paused"
                self.logs.add("master", "Welt pausiert", tick=self.tick)

    # --- Warnungen -------------------------------------------------------------
    def warn(self, level: str, text: str, node: str | None = None, key: str | None = None) -> None:
        item = self.warnings.add(level, text, node=node, key=key)
        if item is not None:
            self.logs.add("master", f"Warnung: {text}", level="error" if level == "error" else "warning",
                          tick=self.tick)

    # --- Eingefrorene Rollen ---------------------------------------------------
    def frozen_nodes(self, now: float | None = None) -> set[str]:
        """Rollen ohne laufenden Client. Ihre Welt steht still, bis der Client zurück ist."""
        if not self.freeze_missing:
            return set()
        now = time.time() if now is None else now
        return {n for n, _ in self.slots() if not (self.nodes.get(n) and self.nodes[n].online(now))}

    def _frozen_accounts(self, frozen: set[str]) -> set[str]:
        out: set[str] = set()
        for f in self.config.firms:
            if f.node in frozen:
                out.add(f.id)
        for c in self.config.cities:
            if c.node in frozen:
                out.update((c.id, c.households_account))
        return out

    # --- Stand der Knoten (Tabelle node_states) --------------------------------
    def node_state(self, node: str) -> dict[str, Any] | None:
        rows = self.ledger.query("SELECT state FROM node_states WHERE node = ?", (node,))
        if not rows:
            return None
        try:
            return json.loads(rows[0]["state"])
        except ValueError:
            return None

    def _store_state(self, node: str, tick: int, ts: float, state: dict[str, Any]) -> None:
        self.ledger.execute(
            "INSERT INTO node_states(node, tick, ts, state) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(node) DO UPDATE SET tick = excluded.tick, ts = excluded.ts, state = excluded.state",
            (node, tick, ts, json.dumps(state, ensure_ascii=False, separators=(",", ":"))))

    def _push_state(self, node: str) -> None:
        """Einem Knoten den Stand des Masters schicken (leer = der Knoten fängt neu an)."""
        row = self.ledger.query("SELECT tick FROM node_states WHERE node = ?", (node,))
        self.broker.publish(m.ch_reply(node), m.make_message(
            m.T_RESTORE, "master", {"tick": row[0]["tick"] if row else self.tick,
                                     "state": self.node_state(node)}, self.tick))
        info = self.nodes.get(node)
        if info is not None:
            info.state_synced = True

    def _push_states(self, only_unsynced: bool = False) -> None:
        """Allen Knoten den Stand des Masters schicken (Savegame geladen oder Master neu gestartet)."""
        for node, _role in self.slots():
            info = self.nodes.get(node)
            if only_unsynced and info is not None and info.state_synced:
                continue
            self._push_state(node)

    def _mark_unsynced(self) -> None:
        for info in self.nodes.values():
            info.state_synced = False

    # --- Stichtag --------------------------------------------------------------
    def _reset_checkpoint_timer(self) -> None:
        self._next_checkpoint = time.monotonic() + self.config.checkpoint_minutes * 60.0

    def checkpoint_due(self) -> bool:
        return (self._barrier is None and self._next_checkpoint is not None
                and time.monotonic() >= self._next_checkpoint)

    def begin_checkpoint(self, kind: str = "auto", name: str = "", final: bool = False,
                         timeout: float | None = None) -> Barrier:
        """Stichtag bei dem Tick, an dem die Welt gerade steht. Die Uhr steht, bis er fertig ist."""
        with self._step_lock:
            with self._lock:
                if self._barrier is not None:
                    raise CheckpointError("Ein Stichtag läuft schon")
                now = time.time()
                expected = {n.id for n in self.nodes.values() if n.stateful and n.online(now)}
                b = Barrier(uuid.uuid4().hex[:10], self.tick, kind, name, final, time.monotonic(),
                            timeout if timeout is not None else self.config.checkpoint_timeout, expected)
                self._barrier = b
            for node in sorted(expected):
                self.broker.publish(m.ch_reply(node), m.make_message(
                    m.T_CHECKPOINT, "master", {"checkpoint": b.id, "tick": b.tick, "final": final}, b.tick))
            if not expected:
                self._finish_barrier(b)
        return b

    def _on_state(self, node_id: str, data: dict[str, Any]) -> None:
        with self._lock:
            b = self._barrier
            if b is None or data.get("checkpoint") != b.id or node_id not in b.expected:
                return                                  # verspätete oder fremde Antwort
            state = data.get("state")
            if not isinstance(state, dict):
                return
            b.received[node_id] = state
            if not b.pending:
                self._finish_barrier(b)

    def _finish_barrier(self, b: Barrier) -> None:
        """Alle (bzw. beim Endstand: alle erreichbaren) Stände sind da: die Welt als ein Savegame sichern."""
        with self._lock:
            if self._barrier is not b:
                return
            ts = time.time()
            try:
                self.labor.save(force=True)
                for node, state in b.received.items():
                    self._store_state(node, b.tick, ts, state)
                known = {r["node"] for r in self.ledger.query("SELECT node FROM node_states")}
                carried = sorted(known - set(b.received))
                info = self.saves.save(self.ledger.snapshot_to, kind=b.kind, name=b.name, tick=b.tick,
                                       sim_time=self.sim_time(b.tick), nodes=sorted(b.received), carried=carried)
                assignments = self.registry.assignments()
                for machine, node in assignments.items():
                    if node in b.received:
                        self.registry.record_checkpoint(machine, b.tick, ts)
                self.last_checkpoint = {"tick": b.tick, "time": info["created"], "ts": ts}
                b.result = info
                self.warnings.resolve("checkpoint")
                self.warnings.resolve("checkpoint-save")
                self.logs.add("master", f"Stichtag bei Tick {b.tick} gesichert ({len(b.received)} Knoten"
                                        f"{', ' + str(len(carried)) + ' eingefroren' if carried else ''})",
                              tick=b.tick)
            except Exception as e:
                log.exception("Stichtag konnte nicht gesichert werden")
                b.error = f"Stichtag konnte nicht gesichert werden: {e}"
                self.warn("error", b.error, key="checkpoint-save")
            finally:
                self._barrier = None
                self._reset_checkpoint_timer()
                b.done.set()

    def expire_barrier(self) -> None:
        """Zeitüberschreitung: Der Stichtag zählt nicht, wenn Knoten fehlen (beim Endstand zählt, was da ist)."""
        with self._lock:
            b = self._barrier
            if b is None or time.monotonic() - b.started <= b.timeout:
                return
            missing = b.pending
            if b.final:
                self._finish_barrier(b)
                return
            self._barrier = None
            self._reset_checkpoint_timer()
            b.error = f"Stichtag bei Tick {b.tick} unvollständig: {', '.join(missing)} antwortet nicht"
            for node in missing:
                self.warn("warn", f"Stichtag bei Tick {b.tick} unvollständig: Knoten {node} hat seinen Stand "
                                  "nicht geschickt (der letzte vollständige Stichtag bleibt gültig)",
                          node=node, key=f"checkpoint:{node}")
            b.done.set()

    def checkpoint(self, kind: str = "manual", name: str = "", timeout: float | None = None,
                   final: bool = False) -> dict[str, Any]:
        """Stichtag jetzt und auf das Ergebnis warten. Gibt die Savegame-Angaben zurück."""
        b = self.begin_checkpoint(kind, name, final, timeout)
        while not b.done.wait(0.05):
            self.expire_barrier()
        if b.error:
            raise CheckpointError(b.error)
        assert b.result is not None
        return b.result

    # --- Savegames laden -------------------------------------------------------
    def load_save(self, save_id: str) -> dict[str, Any]:
        """Zurückspringen: die ganze Welt auf den Stand eines Savegames setzen. Die Welt ist danach
        pausiert (war sie in der Lobby, bleibt sie dort)."""
        if self.phase in ("ending", "ended"):
            raise ValueError("Die Simulation wird beendet, ein Savegame kann nicht mehr geladen werden")
        path = self.saves.data_path(save_id)       # KeyError, wenn es das Savegame nicht gibt
        info = self.saves.get(save_id)
        with self._step_lock:
            with self._lock:
                b = self._barrier
                if b is not None:
                    self._barrier = None
                    b.error = "Abgebrochen: ein Savegame wurde geladen"
                    b.done.set()
                if self.phase == "running":
                    self.phase = "paused"
                self.ledger.restore_from(path)
                self._after_restore(info)
                self._mark_unsynced()
            self._push_states()
        self.saves.copy_as_auto(save_id, f"Geladen: {info['name']}")      # Absturzsicherung ab jetzt
        self.logs.add("master", f"Savegame „{info['name']}“ geladen (Tick {info['tick']})", tick=self.tick)
        return info

    def _after_restore(self, info: dict[str, Any] | None = None) -> None:
        """Alles im Speicher neu aus der (zurückgespielten) Datenbank lesen."""
        self._ensure_accounts()
        self.tick = int(self.ledger.get_meta("tick", "0") or 0)
        self.labor.reload()
        self.production.reset_runtime()
        for f in self.config.firms:
            self.production.register(f.id, f.labor_per_tick, f.recipes)
        self.market.reset_orders()
        self.events.reset()
        self.invariant_problems = self.ledger.check_invariants()
        if info:
            self.last_checkpoint = {"tick": info["tick"], "time": info["created"], "ts": time.time()}

    def restore_latest_on_startup(self) -> None:
        """Nach einem Absturz oder Neustart: mit dem letzten vollständigen Stichtag weitermachen."""
        latest = self.saves.latest()
        if latest is None:
            return
        try:
            self.ledger.restore_from(self.saves.data_path(latest["id"]))
        except Exception:
            log.exception("Letzter Stichtag konnte nicht geladen werden")
            self.warn("error", "Der letzte Stichtag konnte nicht geladen werden, die Welt startet mit dem "
                               "Stand der Datenbank")
            return
        self._after_restore(latest)
        self._mark_unsynced()
        self.logs.add("master", f"Neustart vom letzten Stichtag „{latest['name']}“ (Tick {latest['tick']})",
                      tick=self.tick)

    # --- Geordnetes Beenden ----------------------------------------------------
    def stop_sim(self, wait: bool = False) -> None:
        """Simulation beenden: Endstand holen und sichern, alle Clients löschen und fahren herunter."""
        with self._lock:
            if self.phase in ("ending", "ended"):
                raise ValueError("Die Simulation ist schon beendet oder wird gerade beendet")
            self.phase = "ending"
            self.logs.add("master", "Simulation wird beendet: Endstand holen, Clients löschen und herunterfahren",
                          tick=self.tick)
        t = threading.Thread(target=self._end_sequence, name="welt-ende", daemon=True)
        t.start()
        if wait:
            t.join()

    def _end_sequence(self) -> None:
        try:
            self._final_checkpoint()
            self._wipe_all()
        except Exception:
            log.exception("Fehler beim Beenden")
            self.warn("error", "Beim Beenden ist ein Fehler aufgetreten (Details im Server-Log)")
        finally:
            with self._lock:
                self.phase = "ended"
                self.logs.add("master", "Simulation beendet", tick=self.tick)

    def _final_checkpoint(self) -> None:
        end = self.config.end_timeout
        deadline = time.monotonic() + end
        while self._barrier is not None and time.monotonic() < deadline:   # laufenden Stichtag abwarten
            self.expire_barrier()
            time.sleep(0.02)
        try:
            b = self.begin_checkpoint("manual", f"Endstand {self.sim_time()[:16].replace('T', ' ')}",
                                      final=True, timeout=end)
        except CheckpointError as e:
            self.warn("error", f"Endstand konnte nicht geholt werden: {e}")
            return
        while not b.done.wait(0.05):
            self.expire_barrier()
        if b.error:
            self.warn("error", b.error, key="end-state")

    @staticmethod
    def _label(rec: dict[str, Any]) -> str:
        return f"{rec['hostname']} ({rec['id']})" if rec["hostname"] else rec["id"]

    def _machine_alive(self, rec: dict[str, Any], now: float) -> bool:
        node = self.nodes.get(rec["node"]) if rec.get("node") else None
        return bool((rec["last_seen"] and now - rec["last_seen"] < self.NODE_TIMEOUT)
                    or (node is not None and node.online(now)))

    def _wipe_message(self) -> dict[str, Any]:
        return m.make_message(m.T_WIPE, "master", {"reason": "Die Simulation ist beendet", "shutdown": True},
                              self.tick)

    def _wipe_all(self) -> None:
        now = time.time()
        machines = self.registry.all()
        for rec in machines:
            self.registry.set_wipe_pending(rec["id"], True)
        alive = [r for r in machines if self._machine_alive(r, now)]
        for rec in alive:
            self.broker.publish(m.ch_reply(rec["id"]), self._wipe_message())
        deadline = time.monotonic() + self.config.end_timeout
        while time.monotonic() < deadline and any(self.registry.get(r["id"])["wipe_pending"] for r in alive):
            time.sleep(0.02)
        for rec in self.registry.all():
            if rec["wipe_pending"]:
                self.warn("warn", f"Client {self._label(rec)} beim Beenden nicht erreichbar: Er "
                                  "löscht seine Daten und fährt herunter, sobald er den Master wieder erreicht "
                                  "(der letzte Stichtag bleibt gültig)", node=rec["node"], key=f"wipe:{rec['id']}")

    def _on_wiped(self, machine: str, data: dict[str, Any]) -> None:
        rec = self.registry.get(machine)
        if rec is None:
            return
        self.registry.set_wipe_pending(machine, False)
        self.warnings.resolve(f"wipe:{machine}")
        errors = data.get("errors") or []
        self.logs.add("master", f"Rechner {self._label(rec)} hat alles gelöscht und fährt herunter"
                                + (f" (Fehler: {'; '.join(map(str, errors))[:200]})" if errors else ""),
                      level="warning" if errors else "info", tick=self.tick)

    # --- Wächter (läuft einmal pro Sekunde in der Takt-Schleife) ---------------
    def housekeeping(self, now: float | None = None) -> None:
        self.expire_barrier()
        now = time.time() if now is None else now
        if self.phase in ("running", "paused"):
            for rec in self.registry.all():
                if rec["status"] != "approved" or not rec["node"] or not rec["last_seen"]:
                    continue
                key = f"silent:{rec['id']}"
                name = self._label(rec)
                if self._machine_alive(rec, now):
                    if self.warnings.resolve(key):
                        self.warn("info", f"Client {name} ist wieder da ({rec['node']} läuft weiter)",
                                  node=rec["node"])
                else:
                    self.warn("warn", f"Client {name} antwortet nicht mehr: {rec['node']} pausiert, bis er "
                                      "zurück ist", node=rec["node"], key=key)
        if self.backup.due(now):
            try:
                self.backup.run(now)
                self.warnings.resolve("backup")
            except Exception as e:
                log.exception("Sicherung fehlgeschlagen")
                self.warn("error", f"Sicherung der Datenbank nach {self.backup.path} fehlgeschlagen: {e}",
                          key="backup")
                self.backup._started = now          # nicht jede Sekunde neu versuchen
