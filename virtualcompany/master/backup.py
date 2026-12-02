"""Tägliche automatische Sicherung der Datenbank auf einen eigenen Pfad (zweites Laufwerk, USB-Stick).

Die Sicherung ist eine konsistente Kopie der laufenden Datenbank (SQLite-Backup) mit Zeitstempel im Namen.
Ältere Sicherungen als `keep_days` werden gelöscht, die neueste bleibt immer liegen.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from pathlib import Path

from virtualcompany.master.ledger import Ledger

log = logging.getLogger(__name__)
PREFIX, SUFFIX = "welt-", ".sqlite"


class BackupService:
    def __init__(self, ledger: Ledger, path: str | os.PathLike, keep_days: float = 14.0,
                 interval_hours: float = 24.0):
        self.ledger = ledger
        self.path = Path(path)
        self.keep_days = keep_days
        self.interval = interval_hours * 3600.0
        self._started = time.time()       # die erste Sicherung kommt nach einem Intervall, nicht sofort

    def files(self) -> list[Path]:
        if not self.path.is_dir():
            return []
        return sorted((p for p in self.path.iterdir() if p.name.startswith(PREFIX) and p.name.endswith(SUFFIX)),
                      key=lambda p: p.name)

    def last_backup_time(self) -> float:
        files = self.files()
        return max(files[-1].stat().st_mtime, self._started) if files else self._started

    def due(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return now - self.last_backup_time() >= self.interval

    def run(self, now: float | None = None) -> Path:
        """Jetzt sichern. Wirft OSError/sqlite3.Error, wenn das Ziel nicht beschreibbar ist."""
        now = time.time() if now is None else now
        self.path.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S")
        target = self.path / f"{PREFIX}{stamp}{SUFFIX}"
        tmp = self.path / f"{target.name}.tmp"
        try:
            self.ledger.snapshot_to(tmp)
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
        os.utime(target, (now, now))
        self._started = now
        self.prune(now)
        log.info("Datenbank gesichert: %s", target)
        return target

    def prune(self, now: float | None = None) -> list[Path]:
        now = time.time() if now is None else now
        files = self.files()
        removed = []
        for p in files[:-1]:                         # die neueste bleibt immer
            try:
                if now - p.stat().st_mtime > self.keep_days * 86400:
                    p.unlink()
                    removed.append(p)
            except OSError:
                continue
        return removed
