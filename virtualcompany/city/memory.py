"""Gedächtnis und Tagebuch eines Bürgers.

Ereignisse haben Zeit (Weltstunden), Wichtigkeit und Gefühlswert. Sie verblassen mit der Zeit
(wichtige langsamer). Verblasste oder überzählige Ereignisse werden nicht einfach gelöscht, sondern zu
Tagebuch-Einträgen verdichtet ("3× Streit ..."). Beides ist in der Größe begrenzt, damit der Kontext
für das Sprachmodell klein bleibt und der Speicherstand nicht wächst.

Reine Logik, keine Abhängigkeit zu Master oder Redis.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MAX_EVENTS = 40
MAX_DIARY = 30
MAX_TEXT = 160
FADE_BELOW = 0.22           # wirksame Stärke, ab der ein Ereignis ins Tagebuch verdichtet wird

KIND_LABEL = {"arbeit": "Arbeit", "streit": "Streit", "freude": "schöne Momente", "not": "Not",
              "gespraech": "Gespräche", "gerücht": "Gerüchte", "familie": "Familie", "geld": "Geldsachen",
              "entscheidung": "Entscheidungen", "sonst": "Sonstiges"}


def _clip(text: str, n: int = MAX_TEXT) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _age(hours: float) -> str:
    days = int(hours // 24)
    return "heute" if days < 1 else "gestern" if days == 1 else f"vor {days} Tagen"


@dataclass
class Event:
    t: float                          # Weltstunde
    kind: str
    text: str
    importance: float = 0.3           # 0 … 1
    valence: float = 0.0              # -1 (schlimm) … +1 (schön)
    people: list[int] = field(default_factory=list)

    def strength(self, now: float) -> float:
        """Wirksame Stärke 0 … 1: Wichtigkeit, gedämpft durch das Alter (Halbwertszeit 3 bis 23 Tage)."""
        days = max(0.0, now - self.t) / 24.0
        return self.importance * 0.5 ** (days / (3.0 + 20.0 * self.importance))

    def to_state(self) -> list[Any]:
        return [round(self.t, 2), self.kind, self.text, round(self.importance, 3), round(self.valence, 3), self.people]

    @classmethod
    def from_state(cls, s: list[Any]) -> "Event":
        return cls(float(s[0]), str(s[1]), str(s[2]), float(s[3]), float(s[4]), [int(p) for p in s[5]])


@dataclass
class DiaryEntry:
    t0: float
    t1: float
    kind: str
    n: int
    text: str
    importance: float

    def line(self) -> str:
        return f"Tag {int(self.t0 // 24) + 1}–{int(self.t1 // 24) + 1}: {self.text}"

    def to_state(self) -> list[Any]:
        return [round(self.t0, 2), round(self.t1, 2), self.kind, self.n, self.text, round(self.importance, 3)]

    @classmethod
    def from_state(cls, s: list[Any]) -> "DiaryEntry":
        return cls(float(s[0]), float(s[1]), str(s[2]), int(s[3]), str(s[4]), float(s[5]))


class Memory:
    def __init__(self, max_events: int = MAX_EVENTS, max_diary: int = MAX_DIARY):
        self.max_events = max_events
        self.max_diary = max_diary
        self.events: list[Event] = []
        self.diary: list[DiaryEntry] = []

    def add(self, now: float, kind: str, text: str, importance: float = 0.3, valence: float = 0.0,
            people: list[int] | None = None) -> Event:
        ev = Event(now, kind, _clip(text), min(1.0, max(0.0, importance)), min(1.0, max(-1.0, valence)),
                   list(people or []))
        self.events.append(ev)
        if len(self.events) > self.max_events:
            self.consolidate(now)
        return ev

    def consolidate(self, now: float) -> None:
        """Verblasste Ereignisse (und bei Überfüllung die schwächsten) zu Tagebuch-Einträgen verdichten."""
        weak = [e for e in self.events if e.strength(now) < FADE_BELOW]
        extra = len(self.events) - len(weak) - self.max_events
        if extra > 0:
            rest = sorted((e for e in self.events if e not in weak), key=lambda e: e.strength(now))
            weak += rest[:extra]
        if not weak:
            return
        ids = {id(e) for e in weak}
        self.events = [e for e in self.events if id(e) not in ids]
        groups: dict[str, list[Event]] = {}
        for e in weak:
            groups.setdefault(e.kind, []).append(e)
        for kind, evs in groups.items():
            top = max(evs, key=lambda e: e.importance)
            label = KIND_LABEL.get(kind, kind)
            text = _clip(top.text if len(evs) == 1 else f"{len(evs)}× {label}, am wichtigsten: {top.text}")
            self.diary.append(DiaryEntry(min(e.t for e in evs), max(e.t for e in evs), kind, len(evs), text,
                                         top.importance))
        while len(self.diary) > self.max_diary:
            # Der unwichtigste unter den älteren Einträgen fällt heraus.
            self.diary.sort(key=lambda d: d.t1)
            drop = min(self.diary[:max(1, len(self.diary) // 2)], key=lambda d: d.importance)
            self.diary.remove(drop)

    def recall(self, now: float, k: int = 3, kind: str | None = None, person: int | None = None) -> list[Event]:
        """Die k präsentesten Erinnerungen (Stärke, bei Gleichstand die neueren)."""
        pool = [e for e in self.events if (kind is None or e.kind == kind) and (person is None or person in e.people)]
        return sorted(pool, key=lambda e: (-e.strength(now), -e.t))[:k]

    def lines(self, now: float, k: int = 3) -> list[str]:
        return [f"{_age(now - e.t)}: {e.text}" for e in self.recall(now, k)]

    def diary_lines(self, k: int = 5) -> list[str]:
        return [d.line() for d in sorted(self.diary, key=lambda d: d.t1)[-k:]]

    def to_state(self) -> dict[str, Any]:
        return {"events": [e.to_state() for e in self.events], "diary": [d.to_state() for d in self.diary]}

    @classmethod
    def from_state(cls, s: dict[str, Any]) -> "Memory":
        m = cls()
        m.events = [Event.from_state(e) for e in s.get("events", [])]
        m.diary = [DiaryEntry.from_state(d) for d in s.get("diary", [])]
        return m
