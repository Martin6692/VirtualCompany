"""Gedächtnis des Chef-Agenten: Notizen, Ziele, Erfahrungen. Überlebt Neustarts (JSON-Datei)."""

from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
MAX_ITEMS = 60


class FirmMemory:
    def __init__(self, path: str | os.PathLike | None = None, state: dict[str, Any] | None = None):
        self.path = Path(path) if path else None
        self.data: dict[str, Any] = self._blank()
        self.dirty = False
        self.load()
        if state is not None:
            self.load_state(state)

    @staticmethod
    def _blank() -> dict[str, Any]:
        return {"notes": [], "goals": [], "lessons": [], "price_bias": {}, "last_tick": 0}

    # --- Stand beim Master (Stichtag) ------------------------------------------
    def to_state(self) -> dict[str, Any]:
        """Das ganze Gedächtnis als JSON-fähiges Wörterbuch (liegt dauerhaft auf dem Master)."""
        return copy.deepcopy(self.data)

    def load_state(self, state: dict[str, Any]) -> None:
        self.data = self._blank()
        self.data.update(copy.deepcopy(state))
        self.dirty = self.path is not None

    @classmethod
    def from_state(cls, state: dict[str, Any], path: str | os.PathLike | None = None) -> "FirmMemory":
        return cls(path, state=state)

    def load(self) -> None:
        if self.path and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data.update(loaded)
            except (OSError, ValueError) as e:
                log.warning("Gedächtnis %s nicht lesbar (%s) – starte leer", self.path, e)

    def save(self) -> None:
        if not self.path or not self.dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
            self.dirty = False
        except OSError as e:
            log.warning("Gedächtnis konnte nicht gespeichert werden: %s", e)

    def _add(self, key: str, text: str, tick: int) -> None:
        items: list = self.data.setdefault(key, [])
        if items and items[-1].get("text") == text:
            return
        items.append({"tick": tick, "text": text[:300]})
        del items[:-MAX_ITEMS]
        self.dirty = True

    def note(self, text: str, tick: int) -> None:
        self._add("notes", text, tick)

    def lesson(self, text: str, tick: int) -> None:
        self._add("lessons", text, tick)

    def set_goals(self, goals: list[str]) -> None:
        goals = [str(g)[:200] for g in goals][:5]
        if goals != self.data.get("goals"):
            self.data["goals"] = goals
            self.dirty = True

    def set_price_bias(self, bias: dict[str, float]) -> None:
        self.data["price_bias"] = {k: float(v) for k, v in bias.items()}
        self.dirty = True

    @property
    def goals(self) -> list[str]:
        return list(self.data.get("goals", []))

    @property
    def price_bias(self) -> dict[str, float]:
        return dict(self.data.get("price_bias", {}))

    def recent(self, key: str, n: int = 5) -> list[str]:
        return [i["text"] for i in self.data.get(key, [])[-n:]]

    def clear(self) -> None:
        self.data = self._blank()
        self.dirty = True
        self.save()
