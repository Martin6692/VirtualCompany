"""Savegames: die ganze Welt (Datenbank samt Knotenständen) als eine Datei, mit Namen und Zeitstempel.

Jedes Savegame besteht aus zwei Dateien im Savegame-Ordner:
    <id>.vcsave   Kopie der Datenbank (Konten, Lager, Verträge, Knotenstände ...)
    <id>.json     Angaben (Name, Tick, Zeit, Art, Größe, beteiligte Knoten)
Beide werden zuerst unter einem vorläufigen Namen geschrieben und dann umbenannt, die .json zuletzt: Ein
Savegame zählt erst, wenn sie da ist. Ein Absturz mitten im Speichern hinterlässt also nie ein halbes Savegame.

Art "auto": automatische Stichtage (nur die letzten N bleiben). Art "manual": von Hand benannt, nie
automatisch gelöscht.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
KINDS = ("auto", "manual")


class SaveError(Exception):
    pass


class SaveStore:
    def __init__(self, directory: str | os.PathLike, keep_auto: int = 6):
        self.dir = Path(directory)
        self.keep_auto = max(1, keep_auto)
        self._lock = threading.Lock()
        self.dir.mkdir(parents=True, exist_ok=True)
        self._cleanup_partial()

    def _cleanup_partial(self) -> None:
        """Reste abgebrochener Speichervorgänge und Dateien ohne Angaben entfernen."""
        for p in list(self.dir.glob("*.tmp")):
            p.unlink(missing_ok=True)
        for p in list(self.dir.glob("*.vcsave")):
            if not p.with_suffix(".json").exists():
                p.unlink(missing_ok=True)

    # --- Pfade -----------------------------------------------------------------
    def _paths(self, save_id: str) -> tuple[Path, Path]:
        if not ID_RE.match(save_id):
            raise KeyError(f"unbekanntes Savegame: {save_id}")
        return self.dir / f"{save_id}.vcsave", self.dir / f"{save_id}.json"

    def data_path(self, save_id: str) -> Path:
        data, meta = self._paths(save_id)
        if not (data.exists() and meta.exists()):
            raise KeyError(f"unbekanntes Savegame: {save_id}")
        return data

    # --- Lesen -----------------------------------------------------------------
    def list(self) -> list[dict[str, Any]]:
        """Neueste zuerst."""
        out = []
        for meta in self.dir.glob("*.json"):
            try:
                info = json.loads(meta.read_text(encoding="utf-8"))
                data = meta.with_suffix(".vcsave")
                if not data.exists():
                    continue
                info["size"] = data.stat().st_size
                out.append(info)
            except (OSError, ValueError):
                continue
        out.sort(key=lambda i: (i.get("created_ts", 0), i.get("id", "")), reverse=True)
        return [self.public(i) for i in out]

    @staticmethod
    def public(info: dict[str, Any]) -> dict[str, Any]:
        return {"id": info["id"], "name": info.get("name", ""), "tick": info.get("tick", 0),
                "sim_time": info.get("sim_time", ""), "created": info.get("created", ""),
                "kind": info.get("kind", "manual"), "size": info.get("size", 0),
                "nodes": info.get("nodes", []), "carried": info.get("carried", [])}

    def get(self, save_id: str) -> dict[str, Any]:
        for s in self.list():
            if s["id"] == save_id:
                return s
        raise KeyError(f"unbekanntes Savegame: {save_id}")

    def latest(self, kind: str | None = None) -> dict[str, Any] | None:
        for s in self.list():
            if kind in (None, s["kind"]):
                return s
        return None

    # --- Schreiben -------------------------------------------------------------
    def new_id(self, kind: str) -> str:
        return f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{kind[0]}{secrets.token_hex(2)}"

    def save(self, write_data: Callable[[Path], object], *, kind: str, name: str, tick: int, sim_time: str,
             nodes: list[str], carried: list[str]) -> dict[str, Any]:
        """Savegame anlegen. write_data(pfad) schreibt die Datenbankkopie an den vorläufigen Pfad."""
        if kind not in KINDS:
            raise SaveError(f"unbekannte Art: {kind}")
        with self._lock:
            sid = self.new_id(kind)
            data, meta = self._paths(sid)
            tmp_data, tmp_meta = data.with_name(data.name + ".tmp"), meta.with_name(meta.name + ".tmp")
            try:
                write_data(tmp_data)
                os.replace(tmp_data, data)
                now = datetime.now(timezone.utc)
                info = {"id": sid, "name": name[:120] or f"Stichtag Tick {tick}", "tick": int(tick),
                        "sim_time": sim_time, "created": now.isoformat(timespec="seconds"),
                        "created_ts": now.timestamp(), "kind": kind, "nodes": sorted(nodes),
                        "carried": sorted(carried)}
                tmp_meta.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
                os.replace(tmp_meta, meta)       # erst jetzt zählt das Savegame
            except BaseException:
                if not meta.exists():
                    for p in (tmp_data, tmp_meta, data):
                        p.unlink(missing_ok=True)
                raise
            self._prune()
            return self.get(sid)

    def copy_as_auto(self, save_id: str, name: str) -> dict[str, Any]:
        """Ein Savegame als neuesten automatischen Stand ablegen (nach dem Laden: Absturzsicherung)."""
        src = self.data_path(save_id)
        old = self.get(save_id)
        return self.save(lambda p: shutil.copyfile(src, p), kind="auto", name=name,
                         tick=old["tick"], sim_time=old["sim_time"], nodes=old["nodes"], carried=old["carried"])

    def delete(self, save_id: str) -> None:
        data, meta = self._paths(save_id)
        if not meta.exists():
            raise KeyError(f"unbekanntes Savegame: {save_id}")
        with self._lock:
            meta.unlink(missing_ok=True)      # zuerst die Angaben: so bleibt nie ein "halbes" Savegame sichtbar
            data.unlink(missing_ok=True)

    def _prune(self) -> None:
        autos = [s for s in self.list() if s["kind"] == "auto"]
        for s in autos[self.keep_auto:]:
            try:
                data, meta = self._paths(s["id"])
                meta.unlink(missing_ok=True)
                data.unlink(missing_ok=True)
            except OSError as e:
                log.warning("Altes Savegame %s nicht gelöscht: %s", s["id"], e)
