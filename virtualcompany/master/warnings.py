"""Warnungen des Masters für die Leitstelle (Client verstummt, Stichtag unvollständig, Backup fehlgeschlagen ...)."""

from __future__ import annotations

import threading
from typing import Any

from virtualcompany.common.messages import now_iso

LEVELS = ("info", "warn", "error")


class Warnings:
    """Liste offener Warnungen. Eine Warnung mit Schlüssel (key) gibt es nur einmal, bis sie erledigt ist."""

    def __init__(self, maxlen: int = 200):
        self._items: list[dict[str, Any]] = []
        self._next_id = 1
        self._maxlen = maxlen
        self._lock = threading.Lock()

    def add(self, level: str, text: str, node: str | None = None, key: str | None = None) -> dict[str, Any] | None:
        """Neue Warnung. Gibt None zurück, wenn es zu diesem Schlüssel schon eine offene Warnung gibt."""
        level = level if level in LEVELS else "warn"
        with self._lock:
            if key and any(i.get("key") == key for i in self._items):
                return None
            item = {"id": self._next_id, "level": level, "text": text, "ts": now_iso(), "node": node, "key": key}
            self._next_id += 1
            self._items.append(item)
            del self._items[:-self._maxlen]
            return dict(item)

    def resolve(self, key: str) -> bool:
        """Warnung zu diesem Schlüssel ist erledigt (Ursache behoben)."""
        with self._lock:
            before = len(self._items)
            self._items = [i for i in self._items if i.get("key") != key]
            return len(self._items) != before

    def dismiss(self, warning_id: int) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [i for i in self._items if i["id"] != warning_id]
            return len(self._items) != before

    def has(self, key: str) -> bool:
        with self._lock:
            return any(i.get("key") == key for i in self._items)

    def list(self) -> list[dict[str, Any]]:
        """Neueste zuerst, ohne den internen Schlüssel."""
        with self._lock:
            return [{k: v for k, v in i.items() if k != "key"} for i in reversed(self._items)]
