"""Rechner-Verzeichnis des Masters: wer hat sich gemeldet, wer ist freigegeben, welche Rolle hat er.

Die Identität eines Rechners ist seine MAC-Adresse (Kennung "pc-<mac ohne Doppelpunkte>"); diskless Clients
teilen sich sonst dieselbe Systemkennung. Alles liegt in der Tabelle `machines` der Datenbank und überlebt
Neustarts, ebenso das Laden eines Savegames.

Status in der Datenbank: "waiting" (neu, wartet auf Freigabe, keine Rolle) oder "approved" (Rolle zugeteilt,
dauerhaft). "online"/"offline" ergibt sich daraus, ob der Rechner sich zuletzt gemeldet hat.
"""

from __future__ import annotations

import json
import time
from typing import Any

from virtualcompany.common.identity import mac_from_machine_id, normalize_mac
from virtualcompany.master.ledger import Ledger


class MachineRegistry:
    def __init__(self, ledger: Ledger):
        self.ledger = ledger

    # --- Lesen -----------------------------------------------------------------
    @staticmethod
    def _row(r: dict[str, Any]) -> dict[str, Any]:
        try:
            hardware = dict(json.loads(r["hardware"] or "{}"))
        except ValueError:
            hardware = {}
        return {**r, "hardware": hardware, "rejected": bool(r["rejected"]), "wipe_pending": bool(r["wipe_pending"])}

    def get(self, machine: str) -> dict[str, Any] | None:
        rows = self.ledger.query("SELECT * FROM machines WHERE id = ?", (machine,))
        return self._row(rows[0]) if rows else None

    def all(self) -> list[dict[str, Any]]:
        return [self._row(r) for r in self.ledger.query("SELECT * FROM machines ORDER BY id")]

    def assignments(self) -> dict[str, str]:
        """Rechner -> Knoten für alle freigegebenen Rechner."""
        return {r["id"]: r["node"] for r in self.ledger.query(
            "SELECT id, node FROM machines WHERE status = 'approved' AND node IS NOT NULL")}

    # --- Anmeldung -------------------------------------------------------------
    def touch(self, machine: str, hostname: str = "", hardware: dict[str, Any] | None = None,
              mac: str = "", now: float | None = None) -> dict[str, Any]:
        """Rechner meldet sich: neu anlegen (wartend) oder aktualisieren. Gibt den Eintrag zurück."""
        now = time.time() if now is None else now
        mac = normalize_mac(mac) or mac_from_machine_id(machine)
        hw = json.dumps(hardware or {}, ensure_ascii=False)
        if self.get(machine) is None:
            self.ledger.execute(
                "INSERT INTO machines(id, mac, hostname, hardware, status, first_seen, last_seen) "
                "VALUES(?, ?, ?, ?, 'waiting', ?, ?)", (machine, mac, hostname[:100], hw, now, now))
        else:
            self.ledger.execute(
                "UPDATE machines SET last_seen = ?, mac = CASE WHEN ? != '' THEN ? ELSE mac END, "
                "hostname = CASE WHEN ? != '' THEN ? ELSE hostname END, "
                "hardware = CASE WHEN ? != '{}' THEN ? ELSE hardware END WHERE id = ?",
                (now, mac, mac, hostname[:100], hostname[:100], hw, hw, machine))
        return self.get(machine)  # type: ignore[return-value]

    # --- Freigabe --------------------------------------------------------------
    def approve(self, machine: str, node: str) -> None:
        self.ledger.execute("UPDATE machines SET status = 'approved', node = ?, rejected = 0 WHERE id = ?",
                            (node, machine))

    def release(self, machine: str, rejected: bool = False) -> None:
        """Rolle entziehen: der Rechner wartet wieder auf eine Freigabe."""
        self.ledger.execute("UPDATE machines SET status = 'waiting', node = NULL, rejected = ? WHERE id = ?",
                            (int(rejected), machine))

    # --- Stichtag und Beenden --------------------------------------------------
    def record_checkpoint(self, machine: str, tick: int, ts: float) -> None:
        self.ledger.execute("UPDATE machines SET checkpoint_tick = ?, checkpoint_ts = ? WHERE id = ?",
                            (tick, ts, machine))

    def set_wipe_pending(self, machine: str, pending: bool) -> None:
        self.ledger.execute("UPDATE machines SET wipe_pending = ? WHERE id = ?", (int(pending), machine))

    def release_node(self, node: str) -> None:
        """Ein Platz ist aus der Konfiguration verschwunden: Rechner dort warten wieder."""
        self.ledger.execute("UPDATE machines SET status = 'waiting', node = NULL WHERE node = ?", (node,))
