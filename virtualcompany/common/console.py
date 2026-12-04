"""KI-Konsole: wer gerade das Modell benutzt, damit die Anzeige am Client mitlesen kann (nur lesend)."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

_local = threading.local()


@contextmanager
def llm_label(who: str) -> Iterator[None]:
    """Die Modellaufrufe in diesem Block (und diesem Thread) gehören zu `who`."""
    before = getattr(_local, "who", "")
    _local.who = who
    try:
        yield
    finally:
        _local.who = before


def current_label() -> str:
    return getattr(_local, "who", "") or "KI"
