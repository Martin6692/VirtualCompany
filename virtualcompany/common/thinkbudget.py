"""Denk-Planer: wie viele LLM-Entscheidungen pro Weltstunde schafft dieser PC?

Jeder Client denkt nur für seine eigenen Personen. Das Modell ist langsam
(CPU), also gibt es ein *Denkbudget*: Entscheidungen pro Weltstunde.
Wichtiges kommt zuerst (Chat mit Menschen, dann große Entscheidungen), der
Alltag läuft immer per Regeln. Ist das Budget erschöpft oder wartet eine
Aufgabe zu lange, springt die Regel-Entscheidung ein.

Der Planer ist zeitlos und deterministisch: Die Engine ruft pro Weltstunde
``begin_hour()`` und dann ``run()`` auf; das LLM wird als Funktion hereingereicht.
"""

from __future__ import annotations

import heapq
import itertools
import math
from dataclasses import dataclass, field
from typing import Any, Callable

# Prioritäten: kleiner = wichtiger
P_CHAT_HUMAN = 0   # Antwort an einen Menschen (Martin): immer zuerst
P_BIG = 1          # große Entscheidungen
P_NORMAL = 2       # sonstige Denkaufträge (Gespräch unter Bürgern, Gerüchte)
P_DAILY = 3        # Alltag: nie LLM, nur Regeln

BIG_KINDS = frozenset({"jobwechsel", "umzug", "kredit", "kind", "firmengruendung", "vertrauen"})
KIND_PRIORITY: dict[str, int] = {"chat_mensch": P_CHAT_HUMAN, **{k: P_BIG for k in BIG_KINDS},
                                 "rueckblick": P_BIG,      # Chef einer Firma: Ideen, Ziele, Preisgefühl
                                 "gespraech": P_NORMAL, "gerucht": P_NORMAL}
# Wie viele Weltstunden eine Aufgabe höchstens warten darf, bevor die Regel einspringt
DEFAULT_MAX_WAIT = {P_CHAT_HUMAN: 1, P_BIG: 24, P_NORMAL: 3}


def priority_of(kind: str) -> int:
    """Unbekannte Arten sind Alltag (Regeln)."""
    return KIND_PRIORITY.get(kind, P_DAILY)


def decisions_per_world_hour(tokens_per_s: float, minutes_per_world_hour: float = 1.0,
                             tokens_per_decision: int = 120, utilization: float = 0.8) -> int:
    """Wie viele Entscheidungen passen in eine Weltstunde (Echtzeit = minutes_per_world_hour)?"""
    if tokens_per_s <= 0 or tokens_per_decision <= 0 or minutes_per_world_hour <= 0:
        return 0
    seconds = minutes_per_world_hour * 60.0 * max(0.0, min(1.0, utilization))
    return int(seconds * tokens_per_s / tokens_per_decision)


def recommend_max_citizens(bench: dict[str, Any], minutes_per_world_hour: float = 1.0,
                           tokens_per_decision: int = 120, utilization: float = 0.8,
                           big_per_citizen_per_hour: float = 0.02, model_ram_gb: float = 3.0,
                           ram_per_citizen_mb: float = 2.0, hard_cap: int = 5000) -> int:
    """Empfehlung für Bürger je Stadt-PC aus einer Messung (bench.run_bench).

    Begrenzt durch das Denkbudget (große Entscheidungen je Bürger und Weltstunde)
    und durch freien RAM abzüglich Modell und 1 GB Reserve. Mindestens 1.
    """
    budget = decisions_per_world_hour(float(bench.get("tokens_per_s", 0)), minutes_per_world_hour,
                                      tokens_per_decision, utilization)
    by_think = budget / big_per_citizen_per_hour if big_per_citizen_per_hour > 0 else hard_cap
    free = float(bench.get("ram_free_gb", 0)) - model_ram_gb - 1.0
    by_ram = free * 1024 / ram_per_citizen_mb if ram_per_citizen_mb > 0 else hard_cap
    return max(1, int(min(by_think, by_ram, hard_cap)))


@dataclass(order=True)
class Task:
    priority: int
    seq: int
    kind: str = field(compare=False)
    who: str = field(compare=False)
    payload: Any = field(compare=False, default=None)
    created_hour: int = field(compare=False, default=0)
    deadline_hour: int = field(compare=False, default=0)


@dataclass
class Result:
    task: Task
    source: str       # 'llm' | 'regel'
    value: Any
    reason: str = ""  # bei 'regel': 'alltag' | 'budget' | 'zu_lange_gewartet' | 'llm_fehler'


class ThinkPlanner:
    """Warteschlange mit Prioritäten und Stundenbudget.

    chat_reserve: Anteil des Budgets, den nur Chat-Antworten an Menschen anrühren dürfen.
    Budget 0 heißt: alles per Regeln.
    """

    def __init__(self, budget_per_hour: int, chat_reserve: float = 0.25,
                 max_wait: dict[int, int] | None = None):
        self.budget_per_hour = max(0, int(budget_per_hour))
        self.chat_reserve = max(0.0, min(0.9, chat_reserve))
        self.max_wait = {**DEFAULT_MAX_WAIT, **(max_wait or {})}
        self._heap: list[Task] = []
        self._seq = itertools.count()
        self._hour = 0
        self._used = 0
        self.stats = {"llm": 0, "regel": 0}

    @classmethod
    def from_bench(cls, bench: dict[str, Any], minutes_per_world_hour: float = 1.0,
                   **kw: Any) -> "ThinkPlanner":
        return cls(decisions_per_world_hour(float(bench.get("tokens_per_s", 0)), minutes_per_world_hour), **kw)

    # --- Zustand ---------------------------------------------------------------
    @property
    def pending(self) -> int:
        return len(self._heap)

    @property
    def remaining(self) -> int:
        return max(0, self.budget_per_hour - self._used)

    def set_budget(self, budget_per_hour: int) -> None:
        self.budget_per_hour = max(0, int(budget_per_hour))

    def begin_hour(self, world_hour: int) -> None:
        self._hour = world_hour
        self._used = 0

    # --- Aufträge --------------------------------------------------------------
    def submit(self, kind: str, who: str, payload: Any = None) -> Task | None:
        """Auftrag einreihen. Alltag wird nicht eingereiht (None): der Aufrufer nimmt die Regel."""
        prio = priority_of(kind)
        if prio >= P_DAILY:
            return None
        task = Task(prio, next(self._seq), kind, who, payload, self._hour,
                    self._hour + self.max_wait.get(prio, 3))
        heapq.heappush(self._heap, task)
        return task

    def run(self, llm: Callable[[Task], Any] | None, rule: Callable[[Task], Any]) -> list[Result]:
        """Arbeitet die Warteschlange in dieser Weltstunde ab.

        llm(task) -> Entscheidung (darf bei Fehler werfen); rule(task) -> Regel-Entscheidung
        als Rückfall. Nicht bediente Aufgaben bleiben bis zu ihrer Frist in der Schlange.
        Ohne llm: alles per Regel.
        """
        results: list[Result] = []
        keep: list[Task] = []
        while self._heap:
            task = heapq.heappop(self._heap)
            if llm is not None and self._may_think(task):
                results.append(self._think(task, llm, rule))
            elif llm is None:
                results.append(self._rule(task, rule, "budget"))
            elif self._hour >= task.deadline_hour:
                results.append(self._rule(task, rule, "zu_lange_gewartet"))
            else:
                keep.append(task)
        for t in keep:
            heapq.heappush(self._heap, t)
        return results

    def decide_now(self, kind: str, who: str, llm: Callable[[Task], Any] | None,
                   rule: Callable[[Task], Any], payload: Any = None) -> Result:
        """Sofortentscheidung (z. B. Chat): LLM, wenn Budget da, sonst Regel."""
        task = Task(priority_of(kind), next(self._seq), kind, who, payload, self._hour, self._hour)
        if task.priority >= P_DAILY:
            return self._rule(task, rule, "alltag")
        if llm is not None and self._may_think(task):
            return self._think(task, llm, rule)
        return self._rule(task, rule, "budget")

    # --- intern ----------------------------------------------------------------
    def _may_think(self, task: Task) -> bool:
        if task.priority == P_CHAT_HUMAN:
            return self._used < self.budget_per_hour
        reserve = math.ceil(self.budget_per_hour * self.chat_reserve)
        return self._used < self.budget_per_hour - reserve

    def _think(self, task: Task, llm: Callable[[Task], Any], rule: Callable[[Task], Any]) -> Result:
        self._used += 1  # auch ein Fehlversuch kostet Rechenzeit
        try:
            value = llm(task)
        except Exception:  # LLM-Ausfall darf die Welt nie anhalten
            return self._rule(task, rule, "llm_fehler")
        self.stats["llm"] += 1
        return Result(task, "llm", value)

    def _rule(self, task: Task, rule: Callable[[Task], Any], reason: str) -> Result:
        self.stats["regel"] += 1
        return Result(task, "regel", rule(task), reason)
