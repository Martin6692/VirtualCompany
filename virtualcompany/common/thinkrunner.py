"""Denk-Läufer: der Denk-Planer (thinkbudget.py) im Betrieb eines Knotens.

Der Planer entscheidet im Tick-Thread nur, WER denken darf (Budget, Prioritäten, Fristen). Der eigentliche
Modellaufruf läuft in einem Hintergrund-Thread und blockiert nie den Tick. Das Ergebnis wird im nächsten
Tick (``step()``) im Tick-Thread übernommen. Ohne Modell, ohne Budget, bei Fristablauf, bei Fehler oder
unbrauchbarer Antwort entscheidet die Regel (``Job.fallback``).

    thinker = Thinker(llm_available=True, budget_per_hour=2)
    thinker.begin_hour(world_hour)                     # je Tick (wirkt nur beim Stundenwechsel)
    thinker.submit("kredit", "b.stadt-1.7", Job(run=..., fallback=..., apply=...))
    thinker.step()                                     # fertige Antworten übernehmen, Planer laufen lassen

``Job.run()`` läuft im Hintergrund (Modellaufruf, darf werfen oder ``None`` liefern), ``Job.fallback()`` und
``Job.apply(value, source)`` laufen im Tick-Thread.
"""

from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass
from typing import Any, Callable

from virtualcompany.common.console import llm_label
from virtualcompany.common.thinkbudget import Task, ThinkPlanner, decisions_per_world_hour

log = logging.getLogger(__name__)

DEFAULT_TOKENS_PER_S = 4.0       # ohne Messung: vorsichtig geschätzt (kleines Modell auf CPU)
MAX_INFLIGHT = 4                 # so viele Modellaufträge liegen höchstens im Hintergrund-Thread


@dataclass
class Job:
    run: Callable[[], Any]                 # Modellaufruf (Hintergrund); None/Exception = Regel
    fallback: Callable[[], Any]            # Regel-Entscheidung
    apply: Callable[[Any, str], None]      # Ergebnis übernehmen: (Wert, "modell" | "regeln")


class Thinker:
    def __init__(self, llm_available: bool = False, budget_per_hour: int = 0, background: bool = True,
                 tokens_per_s: float | None = None, minutes_per_world_hour: float = 1.0,
                 fixed_budget: int = 0):
        """background=False führt Modellaufrufe sofort im Aufrufer aus (Tests, deterministisch).
        ``fixed_budget`` > 0 (Konfiguration) hat Vorrang vor dem aus ``tokens_per_s`` abgeleiteten Budget."""
        self.llm_available = llm_available
        self.background = background
        self.tokens_per_s = DEFAULT_TOKENS_PER_S if tokens_per_s is None else float(tokens_per_s)
        self.fixed_budget = int(fixed_budget)
        self.minutes_per_world_hour = float(minutes_per_world_hour)
        budget = budget_per_hour or self._derived_budget()
        self.planner = ThinkPlanner(budget if llm_available else 0, chat_reserve=0.0)   # Chat läuft nicht über den Läufer
        self._hour: int | None = None
        self._done: "queue.Queue[tuple[Task, Any, bool]]" = queue.Queue()
        self._work: "queue.Queue[Task | None]" = queue.Queue()
        self._inflight = 0
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.stats = {"modell": 0, "regeln": 0}

    # --- Budget -------------------------------------------------------------------
    def _derived_budget(self) -> int:
        if self.fixed_budget > 0:
            return self.fixed_budget
        return decisions_per_world_hour(self.tokens_per_s, self.minutes_per_world_hour)

    @property
    def budget_per_hour(self) -> int:
        return self.planner.budget_per_hour

    def enable_llm(self, available: bool) -> None:
        """Ein Modell (oder eine Strategie mit Modell) ist vorhanden oder nicht: Budget entsprechend setzen."""
        self.llm_available = bool(available)
        self.planner.set_budget(self._derived_budget() if self.llm_available else 0)

    def set_speed(self, minutes_per_world_hour: float) -> None:
        """Weltgeschwindigkeit hat sich geändert (Tick-Nachricht des Masters): Budget neu berechnen."""
        try:
            mpwh = float(minutes_per_world_hour)
        except (TypeError, ValueError):
            return
        if mpwh > 0 and abs(mpwh - self.minutes_per_world_hour) > 1e-9:
            self.minutes_per_world_hour = mpwh
            self.planner.set_budget(self._derived_budget() if self.llm_available else 0)

    # --- Takt ---------------------------------------------------------------------
    def begin_hour(self, world_hour: int) -> None:
        if world_hour != self._hour:
            self._hour = world_hour
            self.planner.begin_hour(world_hour)

    def submit(self, kind: str, who: str, job: Job) -> bool:
        """Auftrag einreihen. False bei Alltag (der Aufrufer nimmt selbst die Regel)."""
        return self.planner.submit(kind, who, job) is not None

    def step(self) -> int:
        """Fertige Modellantworten übernehmen, dann die Warteschlange des Planers bedienen.
        Gibt zurück, wie viele Entscheidungen übernommen wurden."""
        applied = 0
        while True:
            try:
                task, value, failed = self._done.get_nowait()
            except queue.Empty:
                break
            with self._lock:
                self._inflight -= 1
            applied += self._finish(task, value, failed)
        llm = self._dispatch if (self.llm_available and self.planner.budget_per_hour > 0) else None
        for r in self.planner.run(llm, lambda t: None):
            if r.source == "regel":
                applied += self._rule(r.task)
            elif not self.background:
                pass                                # _dispatch hat schon synchron übernommen
        return applied

    @property
    def pending(self) -> int:
        return self.planner.pending + self._inflight

    # --- intern -------------------------------------------------------------------
    def _dispatch(self, task: Task) -> Any:
        if not self.background:
            try:
                value = task.payload.run()
            except Exception:
                log.warning("Denkauftrag %s fehlgeschlagen, Regel greift", task.kind, exc_info=True)
                value = None
            self._finish(task, value, value is None)
            return None
        with self._lock:
            if self._inflight >= MAX_INFLIGHT:
                raise RuntimeError("Denk-Thread ausgelastet")      # Planer wertet das als Fehlversuch -> Regel
            self._inflight += 1
        self._ensure_thread()
        self._work.put(task)
        return None

    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._worker, name="denker", daemon=True)
            self._thread.start()

    def _worker(self) -> None:
        while True:
            task = self._work.get()
            if task is None:
                return
            try:
                with llm_label(f"{task.who} · {task.kind}"):
                    value = task.payload.run()
                self._done.put((task, value, False))
            except Exception:
                log.warning("Denkauftrag %s fehlgeschlagen, Regel greift", task.kind, exc_info=True)
                self._done.put((task, None, True))

    def _finish(self, task: Task, value: Any, failed: bool) -> int:
        job: Job = task.payload
        if failed or value is None:
            return self._rule(task)
        self.stats["modell"] += 1
        try:
            job.apply(value, "modell")
        except Exception:
            log.exception("Denkergebnis %s nicht übernommen", task.kind)
        return 1

    def _rule(self, task: Task) -> int:
        job: Job = task.payload
        self.stats["regeln"] += 1
        try:
            job.apply(job.fallback(), "regeln")
        except Exception:
            log.exception("Regelentscheidung %s fehlgeschlagen", task.kind)
        return 1

    def stop(self) -> None:
        if self._thread is not None:
            self._work.put(None)
