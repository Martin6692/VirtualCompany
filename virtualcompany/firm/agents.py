"""Mitarbeiter-Agenten. Der Chef plant, die Mitarbeiter führen aus und melden zurück."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Worker:
    name: str
    role: str                  # "produktion" oder "handel" (Ein- und Verkauf)
    paused: bool = False
    current: str = "wartet auf Aufgaben"
    done: int = 0
    failed: int = 0

    @property
    def label(self) -> str:
        return f"{self.name} ({self.role})"

    def reset(self) -> None:
        self.current, self.done, self.failed, self.paused = "wartet auf Aufgaben", 0, 0, False


def make_workers(count: int) -> list[Worker]:
    """Mitarbeiter 1 produziert, Mitarbeiter 2 handelt, weitere helfen in der Produktion."""
    workers = []
    for i in range(max(1, count)):
        role = "handel" if i == 1 else "produktion"
        workers.append(Worker(f"mitarbeiter-{i + 1}", role))
    return workers
