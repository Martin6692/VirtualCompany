"""Gemeinsames Log aller Knoten für die Leitstelle (Ringpuffer im Speicher)."""

from __future__ import annotations

import logging
import threading
from collections import deque
from typing import Any

from virtualcompany.common.messages import now_iso

log = logging.getLogger("virtualcompany.welt")

LEVELS = ("debug", "info", "warning", "error")


class LogBuffer:
    def __init__(self, maxlen: int = 5000):
        self._entries: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._next_id = 1
        self._lock = threading.Lock()

    def add(self, node: str, text: str, level: str = "info", agent: str | None = None,
            tick: int | None = None) -> dict[str, Any]:
        level = level if level in LEVELS else "info"
        with self._lock:
            entry = {"id": self._next_id, "ts": now_iso(), "tick": tick, "node": node,
                     "agent": agent, "level": level, "text": text}
            self._next_id += 1
            self._entries.append(entry)
        log.log(getattr(logging, level.upper()), "[%s%s] %s", node, f"/{agent}" if agent else "", text)
        return entry

    def since(self, last_id: int = 0, node: str | None = None, limit: int = 300) -> list[dict[str, Any]]:
        with self._lock:
            items = [e for e in self._entries if e["id"] > last_id and (node is None or e["node"] == node)]
        return items[-limit:]
