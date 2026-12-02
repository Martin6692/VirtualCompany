"""Bürger-Geist: individuelles Bewusstsein jedes Bürgers.

Pro Bürger (lazy angelegt, damit tausende Bürger billig bleiben):
- Gedächtnis und Tagebuch (memory.py)
- Persönlichkeit (Big Five), Werte, Ziele (ändern sich), Träume
- Gefühle (Freude, Ärger, Angst, Einsamkeit) und Beziehungen (Zuneigung, Vertrauen, Art)
- Weltbild: Meinungen (zu Firmen, Chefs, Stadt ...) und Gerüchte (können falsch sein)

Der Alltag läuft nach Regeln (on_tick stündlich, on_day täglich). Große Entscheidungen (Jobwechsel, Umzug,
Kredit, Kind, Firmengründung, Vertrauen) werden als DecisionRequest erzeugt, mit kompaktem Kontext-Prompt
(llm_prompt). Ein Sprachmodell darf sie beantworten (begrenztes Denkbudget); gibt es keins, ist es
ausgelastet oder antwortet es Unsinn, entscheidet die Regel (fallback). Die Wirkung steht als Outcome
bereit, damit andere Bausteine (Arbeitsmarkt, Bank, Haushalte) sie umsetzen können.

Reine Logik wie city/engine.py: kein Redis, kein Master. Speicherstand: to_state()/from_state().
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from virtualcompany.city.memory import Memory
from virtualcompany.common.thinkrunner import Job

if TYPE_CHECKING:  # nur für Typen, vermeidet Importschleife
    from virtualcompany.city.engine import Citizen, CityEngine

MAX_RELATIONS = 40
MAX_RUMORS = 12
MAX_GOALS = 4
MAX_PENDING = 50
MAX_OUTCOMES = 200                # unabgeholte Ergebnisse, älteste fallen heraus
MAX_WAIT_DAYS = 2.0               # so lange wartet eine Entscheidung auf das Sprachmodell
EMOTIONS = ("freude", "aerger", "angst", "einsamkeit")
TRAITS = ("offenheit", "gewissenhaftigkeit", "extraversion", "vertraeglichkeit", "neurotizismus")
VALUES = ("sicherheit", "geld", "familie", "freiheit", "gemeinschaft")
FAMILY_KINDS = ("familie", "partner")
TRAIT_WORDS = {"offenheit": ("bodenständig", "neugierig"), "gewissenhaftigkeit": ("locker", "gewissenhaft"),
               "extraversion": ("zurückhaltend", "gesellig"), "vertraeglichkeit": ("kritisch", "freundlich"),
               "neurotizismus": ("gelassen", "ängstlich")}
DREAMS = {"geld": ("sparen", "ein kleines Vermögen sparen"), "familie": ("familie", "eine große Familie"),
          "freiheit": ("gruenden", "eine eigene Firma gründen"), "sicherheit": ("sicherheit", "ein sicheres Zuhause"),
          "gemeinschaft": ("freunde", "im Viertel gebraucht werden")}
EMOTION_WORDS = {"freude": "froh", "aerger": "ärgerlich", "angst": "ängstlich", "einsamkeit": "einsam"}


class Chatter(Protocol):
    def chat(self, messages: list[dict[str, str]], json_mode: bool = True) -> str: ...


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else hi if v > hi else v


# --- Bausteine ---------------------------------------------------------------------------------
@dataclass
class Goal:
    kind: str                     # arbeit, sparen, freunde, gruenden, familie, sicherheit
    text: str
    strength: float               # 0 … 1, Ziele verblassen oder wachsen
    since: float = 0.0


@dataclass
class Relation:
    kind: str = "bekannt"         # familie, partner, freund, kollege, nachbar, bekannt, feind
    affection: float = 0.0        # -100 … 100
    trust: float = 30.0           # 0 … 100
    contacts: int = 0
    last_t: float = 0.0


@dataclass
class Rumor:
    id: str                       # gleiche Id = dasselbe Gerücht (wird nicht doppelt gespeichert)
    text: str
    subject: str                  # z. B. "firma:baeckerei", "stadt", "bank"
    valence: float                # -1 … 1: wie gut/schlecht es das Subjekt darstellt
    truth: float                  # 0 … 1: Wahrheitsgehalt (der Bürger kennt ihn nicht)
    source: int = 0               # Bürger-Nr., von dem er es hörte (0 = Medien/unbekannt)
    t: float = 0.0
    belief: float = 0.5           # wie sehr dieser Bürger es glaubt


@dataclass
class Outcome:
    """Ergebnis einer großen Entscheidung, damit andere Bausteine es umsetzen können."""
    citizen: int
    kind: str
    choice: str
    source: str                   # "modell" oder "regeln"
    t: float
    subject: Any = None


@dataclass
class DecisionRequest:
    id: int
    citizen: int
    kind: str
    question: str
    options: list[str]            # options[0] = Status quo
    context: list[str]            # kompakte Lagebeschreibung
    score: float                  # Neigung zur Handlung (options[1]) nach den Regeln, 0 … 1
    threshold: float
    t: float
    urgency: float = 0.5
    subject: Any = None

    @property
    def fallback(self) -> str:
        return self.options[1] if self.score >= self.threshold else self.options[0]

    def llm_prompt(self) -> list[dict[str, str]]:
        system = ("Du bist ein Bewohner einer kleinen simulierten Stadt und triffst eine Lebensentscheidung "
                  "nach deiner Persönlichkeit. Antworte ausschließlich mit genau einem Wort aus der Liste der "
                  "Optionen, ohne Erklärung.")
        user = "\n".join(self.context + [f"Frage: {self.question}", "Optionen: " + ", ".join(self.options)])
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def parse(self, text: str) -> str | None:
        """Die Option, die in der Antwort zuerst vorkommt (Wortanfang); sonst None."""
        low = str(text).lower()
        best: tuple[int, str] | None = None
        for o in self.options:
            m = re.search(r"(?<!\w)" + re.escape(o.lower()), low)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), o)
        return best[1] if best else None

    def to_state(self) -> dict[str, Any]:
        return {"id": self.id, "citizen": self.citizen, "kind": self.kind, "question": self.question,
                "options": self.options, "context": self.context, "score": round(self.score, 3),
                "threshold": self.threshold, "t": round(self.t, 2), "urgency": self.urgency,
                "subject": self.subject}

    @classmethod
    def from_state(cls, s: dict[str, Any]) -> "DecisionRequest":
        return cls(int(s["id"]), int(s["citizen"]), s["kind"], s["question"], list(s["options"]),
                   list(s["context"]), float(s["score"]), float(s["threshold"]), float(s["t"]),
                   float(s.get("urgency", 0.5)), s.get("subject"))


# Frage, Schwelle (ab dieser Neigung handelt die Regel), Priorität (größer = zuerst)
DECISIONS: dict[str, tuple[str, float, tuple[str, str], float]] = {
    "job_change": ("Soll ich meine Stelle kündigen und etwas Neues suchen?", 0.6, ("bleiben", "kuendigen"), 0.5),
    "move": ("Soll ich in eine andere Stadt ziehen?", 0.65, ("bleiben", "umziehen"), 0.4),
    "loan": ("Soll ich einen Kredit aufnehmen?", 0.55, ("kein_kredit", "kredit"), 0.7),
    "child": ("Wollen wir ein Kind bekommen?", 0.65, ("abwarten", "kind"), 0.6),
    "found_firm": ("Soll ich eine eigene Firma gründen?", 0.7, ("nein", "gruenden"), 0.8),
    "trust": ("Soll ich dem glauben und vertrauen?", 0.5, ("misstrauen", "vertrauen"), 0.3),
}
# Art der Entscheidung -> Art im Denk-Planer (common/thinkbudget.py)
PLANNER_KINDS = {"job_change": "jobwechsel", "move": "umzug", "loan": "kredit", "child": "kind",
                 "found_firm": "firmengruendung", "trust": "vertrauen"}
COOLDOWN_DAYS = {"job_change": 14, "move": 30, "loan": 10, "child": 60, "found_firm": 40, "trust": 0}


# --- Der Geist eines Bürgers ---------------------------------------------------------------------
class Mind:
    def __init__(self, cid: int):
        self.cid = cid
        self.traits: dict[str, float] = {t: 0.5 for t in TRAITS}
        self.values: dict[str, float] = {v: 0.5 for v in VALUES}
        self.dreams: list[str] = []
        self.goals: list[Goal] = []
        self.emotions: dict[str, float] = {"freude": 50.0, "aerger": 5.0, "angst": 10.0, "einsamkeit": 10.0}
        self.relations: dict[int, Relation] = {}
        self.opinions: dict[str, float] = {}
        self.rumors: list[Rumor] = []
        self.memory = Memory()
        self.cooldown: dict[str, float] = {}      # Entscheidungsart -> Weltstunde, ab der wieder möglich
        self.last_employer: str | None = None     # None = noch nie beobachtet
        self.last_contact_t = 0.0

    # --- Aufbau ---
    @classmethod
    def generate(cls, cid: int, seed: str, thrift: float = 1.0) -> "Mind":
        r = random.Random(f"{seed}:{cid}")
        m = cls(cid)
        for t in TRAITS:
            m.traits[t] = round(r.uniform(0.1, 0.9), 2)
        m.traits["gewissenhaftigkeit"] = round(clamp(0.2 + 0.6 * (thrift - 0.6) / 0.8 + r.uniform(-0.15, 0.15)), 2)
        t = m.traits
        bias = {"sicherheit": t["neurotizismus"] * 0.5 + t["gewissenhaftigkeit"] * 0.3,
                "geld": 0.3 * (1 - t["vertraeglichkeit"]) + 0.2 * t["gewissenhaftigkeit"],
                "familie": 0.4 * t["vertraeglichkeit"] + 0.2 * (1 - t["offenheit"]),
                "freiheit": 0.5 * t["offenheit"] + 0.1 * (1 - t["gewissenhaftigkeit"]),
                "gemeinschaft": 0.5 * t["extraversion"] + 0.2 * t["vertraeglichkeit"]}
        for v in VALUES:
            m.values[v] = round(clamp(0.25 + bias[v] + r.uniform(-0.2, 0.2)), 2)
        for v in sorted(VALUES, key=lambda v: -m.values[v])[:2]:
            m.dreams.append(DREAMS[v][1])
            m.goals.append(Goal(DREAMS[v][0], DREAMS[v][1], round(0.25 + 0.3 * m.values[v], 2)))
        return m

    # --- Erleben ---
    def remember(self, now: float, kind: str, text: str, importance: float = 0.3, valence: float = 0.0,
                 people: list[int] | None = None) -> None:
        """Ein Ereignis merken und die Gefühle davon berühren lassen."""
        self.memory.add(now, kind, text, importance, valence, people)
        e, imp = self.emotions, clamp(importance)
        if valence > 0:
            e["freude"] = min(100.0, e["freude"] + 30 * imp * valence)
        elif valence < 0:
            e["aerger"] = min(100.0, e["aerger"] + 25 * imp * -valence)
            e["angst"] = min(100.0, e["angst"] + 15 * imp * -valence * (0.5 + self.traits["neurotizismus"]))

    def relation(self, other: int, kind: str = "bekannt") -> Relation:
        rel = self.relations.get(other)
        if rel is None:
            rel = self.relations[other] = Relation(kind)
            if len(self.relations) > MAX_RELATIONS:
                weakest = min((o for o, r in self.relations.items() if r.kind not in FAMILY_KINDS and o != other),
                              key=lambda o: abs(self.relations[o].affection) + self.relations[o].contacts * 0.1,
                              default=None)
                if weakest is not None:
                    del self.relations[weakest]
        return rel

    def interact(self, other: int, now: float, tone: float, kind: str = "bekannt", text: str = "") -> Relation:
        """Begegnung oder Gespräch mit einem anderen Bürger. tone: -1 (Streit) … +1 (herzlich)."""
        rel = self.relation(other, kind)
        a = self.traits["vertraeglichkeit"]
        rel.affection = max(-100.0, min(100.0, rel.affection + tone * (6 + 6 * a)))
        rel.trust = max(0.0, min(100.0, rel.trust + tone * (4 if tone > 0 else 7)))
        rel.contacts += 1
        rel.last_t = self.last_contact_t = now
        if rel.kind not in FAMILY_KINDS:
            if rel.affection <= -45:
                rel.kind = "feind"
            elif rel.kind == "feind" and rel.affection > -20:
                rel.kind = "bekannt"
            elif rel.affection >= 45 and rel.contacts >= 4 and rel.kind in ("bekannt", "kollege", "nachbar"):
                rel.kind = "freund"
        if text and abs(tone) >= 0.6:
            self.remember(now, "streit" if tone < 0 else "freude", text, 0.35 + 0.3 * abs(tone), tone, [other])
        return rel

    def shift_opinion(self, subject: str, delta: float) -> float:
        v = clamp(self.opinions.get(subject, 0.0) + delta, -1.0, 1.0)
        self.opinions[subject] = round(v, 3)
        return v

    def hear_rumor(self, rumor: Rumor, now: float) -> bool:
        """Ein Gerücht hören. Gibt zurück, ob der Bürger es (halbwegs) glaubt. Die Wahrheit kennt er nicht."""
        if any(r.id == rumor.id for r in self.rumors):
            return False
        rel = self.relations.get(rumor.source)
        trust = rel.trust / 100.0 if rel else 0.3
        belief = clamp(0.25 + 0.5 * trust + 0.2 * (self.traits["vertraeglichkeit"] - 0.5)
                       - 0.2 * (self.traits["gewissenhaftigkeit"] - 0.5))
        mine = Rumor(rumor.id, rumor.text, rumor.subject, rumor.valence, rumor.truth, rumor.source, now,
                     round(belief, 2))
        self.rumors.append(mine)
        if len(self.rumors) > MAX_RUMORS:
            self.rumors.remove(min(self.rumors, key=lambda r: (r.belief, r.t)))
        if belief >= 0.5:
            self.shift_opinion(rumor.subject, 0.2 * rumor.valence * belief)
            self.remember(now, "gerücht", f"Gehört: {rumor.text}", 0.2 + 0.2 * abs(rumor.valence), rumor.valence * 0.5)
        return belief >= 0.5

    # --- Zeit ---
    def update_emotions(self, targets: dict[str, float], dt_hours: float) -> None:
        k = min(1.0, 0.15 * dt_hours)
        for name, goal in targets.items():
            self.emotions[name] += (clamp(goal, 0, 100) - self.emotions[name]) * k

    def update_goals(self, now: float, sit: dict[str, Any]) -> None:
        """Ziele wachsen und verblassen mit der Lage."""
        want: dict[str, tuple[str, float]] = {}
        if not sit["employed"]:
            want["arbeit"] = ("eine neue Stelle finden", 0.8)
        if sit["poor"]:
            want["sparen"] = ("wieder etwas Geld zurücklegen", 0.7)
        if self.emotions["einsamkeit"] > 55:
            want["freunde"] = ("Freunde finden", 0.6)
        for g in self.goals:
            if g.kind in want:
                g.strength = clamp(g.strength + 0.15)
                want.pop(g.kind)
            else:
                g.strength = clamp(g.strength - 0.02 * (1 if g.kind in ("arbeit", "sparen", "freunde") else 0.2))
        for kind, (text, strength) in want.items():
            self.goals.append(Goal(kind, text, strength * 0.6, now))
        self.goals = sorted((g for g in self.goals if g.strength >= 0.1), key=lambda g: -g.strength)[:MAX_GOALS]

    # --- Beschreibung ---
    def profile_text(self) -> str:
        words = [TRAIT_WORDS[t][1 if v > 0.65 else 0] for t, v in self.traits.items() if v > 0.65 or v < 0.35]
        top = sorted(VALUES, key=lambda v: -self.values[v])[:2]
        return (", ".join(words[:4]) or "ausgeglichen") + f"; wichtig sind mir {top[0]} und {top[1]}"

    def feeling(self) -> str:
        name, val = max(self.emotions.items(), key=lambda kv: kv[1] if kv[0] != "freude" else kv[1] - 30)
        if name == "freude" and val >= 55:
            return "froh"
        if name != "freude" and val >= 40:
            return EMOTION_WORDS[name]
        return "ausgeglichen" if self.emotions["freude"] >= 40 else "gedrückt"

    def to_state(self) -> dict[str, Any]:
        return {
            "traits": self.traits, "values": self.values, "dreams": self.dreams,
            "goals": [[g.kind, g.text, round(g.strength, 3), round(g.since, 2)] for g in self.goals],
            "emotions": {k: round(v, 2) for k, v in self.emotions.items()},
            "relations": {str(o): [r.kind, round(r.affection, 2), round(r.trust, 2), r.contacts, round(r.last_t, 2)]
                          for o, r in self.relations.items()},
            "opinions": self.opinions,
            "rumors": [[r.id, r.text, r.subject, r.valence, r.truth, r.source, round(r.t, 2), r.belief]
                       for r in self.rumors],
            "memory": self.memory.to_state(), "cooldown": self.cooldown,
            "last_employer": self.last_employer, "last_contact_t": round(self.last_contact_t, 2),
        }

    @classmethod
    def from_state(cls, cid: int, s: dict[str, Any]) -> "Mind":
        m = cls(cid)
        m.traits.update({k: float(v) for k, v in s.get("traits", {}).items()})
        m.values.update({k: float(v) for k, v in s.get("values", {}).items()})
        m.dreams = list(s.get("dreams", []))
        m.goals = [Goal(g[0], g[1], float(g[2]), float(g[3])) for g in s.get("goals", [])]
        m.emotions.update({k: float(v) for k, v in s.get("emotions", {}).items()})
        m.relations = {int(o): Relation(r[0], float(r[1]), float(r[2]), int(r[3]), float(r[4]))
                       for o, r in s.get("relations", {}).items()}
        m.opinions = {k: float(v) for k, v in s.get("opinions", {}).items()}
        m.rumors = [Rumor(r[0], r[1], r[2], float(r[3]), float(r[4]), int(r[5]), float(r[6]), float(r[7]))
                    for r in s.get("rumors", [])]
        m.memory = Memory.from_state(s.get("memory", {}))
        m.cooldown = {k: float(v) for k, v in s.get("cooldown", {}).items()}
        m.last_employer = s.get("last_employer")
        m.last_contact_t = float(s.get("last_contact_t", 0.0))
        return m


# --- Regeln: wie geneigt ist jemand zu einer großen Entscheidung? ------------------------------------
def decision_score(kind: str, m: Mind, sit: dict[str, Any], subject: Any = None) -> float:
    t, v, e = m.traits, m.values, m.emotions
    firm_op = m.opinions.get(f"firma:{sit['employer']}", 0.0) if sit["employer"] else 0.0
    city_op = m.opinions.get("stadt", 0.0)
    if kind == "job_change":
        s = (0.35 - 0.5 * firm_op + 0.3 * (t["offenheit"] - 0.5) - 0.3 * (v["sicherheit"] - 0.5)
             + 0.2 * e["aerger"] / 100 - (0.2 if sit["wage_rel"] > 1.2 else 0.0))
    elif kind == "move":
        family = any(r.kind in FAMILY_KINDS for r in m.relations.values())
        s = (0.2 - 0.5 * city_op + 0.3 * (t["offenheit"] - 0.5) + 0.2 * e["einsamkeit"] / 100
             - (0.4 if family else 0.0))
    elif kind == "loan":
        s = (0.1 + (0.35 if sit["poor"] else 0.0) + (0.25 if sit["desperate"] else 0.0)
             - 0.3 * (t["gewissenhaftigkeit"] - 0.5) - 0.2 * (v["sicherheit"] - 0.5))
    elif kind == "child":
        partner = max((r.affection for r in m.relations.values() if r.kind == "partner"), default=None)
        if partner is None:
            return 0.0
        s = (0.2 + 0.4 * partner / 100 + 0.4 * (v["familie"] - 0.5) + (0.2 if not sit["poor"] else -0.2)
             - 0.2 * (t["neurotizismus"] - 0.5))
    elif kind == "found_firm":
        goal = max((g.strength for g in m.goals if g.kind == "gruenden"), default=0.0)
        s = (0.1 + 0.5 * (t["offenheit"] - 0.5) + 0.3 * (t["extraversion"] - 0.5) + 0.3 * (v["freiheit"] - 0.5)
             + (0.2 if not sit["employed"] else 0.0) + 0.3 * goal - (0.4 if sit["cash_days"] < 10 else 0.0))
    elif kind == "trust":
        rel = m.relations.get(int((subject or {}).get("person", 0)))
        plaus = float((subject or {}).get("plausible", 0.5))
        s = (0.2 + 0.5 * (rel.trust / 100 if rel else 0.3) + 0.3 * (t["vertraeglichkeit"] - 0.5)
             + 0.2 * (rel.affection / 100 if rel else 0.0) - 0.2 * (t["neurotizismus"] - 0.5)
             + 0.3 * (plaus - 0.5))
    else:
        return 0.0
    return round(clamp(s), 3)


# --- Der Geist einer ganzen Stadt --------------------------------------------------------------------
class CityMind:
    """Alle Köpfe einer CityEngine. Wird von der Engine gehalten (engine.minds)."""

    def __init__(self, engine: "CityEngine", seed: str = ""):
        self.engine = engine
        self.seed = seed or f"mind-{engine.city.id}"
        self.minds: dict[int, Mind] = {}
        self.pending: list[DecisionRequest] = []
        self.outcomes: list[Outcome] = []
        self.llm: Chatter | None = None          # vom Knoten gesetzt, sonst nur Regeln
        self.think_per_hour = 0.0                # Denkbudget: Entscheidungen pro Weltstunde über das Modell
        self.thinker: Any = None                 # Denk-Läufer des Knotens (common/thinkrunner.py): Modell im Hintergrund
        self._queued: set[int] = set()           # Anfragen, die schon beim Denk-Läufer liegen
        self._think_credit = 0.0
        self._next_id = 1
        self.day = -1

    # --- Zugriff ---
    @property
    def now(self) -> float:
        """Weltstunden seit Start dieser Engine."""
        return self.engine.clock * self.engine.config.minutes_per_tick / 60.0

    def get(self, cid: int) -> Mind | None:
        m = self.minds.get(cid)
        if m is None:
            c = self.engine.by_id(cid)
            if c is None:
                return None
            m = self.minds[cid] = Mind.generate(cid, self.seed, c.thrift)
        return m

    def name(self, cid: int) -> str:
        c = self.engine.by_id(cid)
        return c.name if c else f"Nr. {cid}"

    def situation(self, c: "Citizen") -> dict[str, Any]:
        ref = max(1, self.engine.config.reference_wage)
        day_wage = c.wage * 8
        return {"employed": c.employed, "employer": c.employer, "wage_day": day_wage,
                "wage_rel": day_wage / ref if c.employed else 0.0,
                "cash": c.cash, "cash_days": c.cash / max(1.0, ref * 0.6 / 3 * 1.0),
                "poor": c.cash < ref * 2, "desperate": c.desperate_ticks >= 12,
                "mood": c.mood(self.engine.weights)}

    # --- Beziehungen von außen (Haushalte, Gespräche) ---
    def relate(self, a: int, b: int, kind: str, affection: float = 50.0, trust: float = 70.0) -> None:
        """Beziehung in beide Richtungen festlegen (z. B. Familie, Partner)."""
        for x, y in ((a, b), (b, a)):
            m = self.get(x)
            if m is not None and self.get(y) is not None:
                rel = m.relation(y, kind)
                rel.kind, rel.affection, rel.trust = kind, affection, trust

    def converse(self, a: int, b: int, tone: float, topic: str = "") -> None:
        """Ein Gespräch zwischen zwei Bürgern (Schnittstelle für den Gesprächs-Motor)."""
        ma, mb = self.get(a), self.get(b)
        if ma is None or mb is None or a == b:
            return
        ma.interact(b, self.now, tone, text=f"Gespräch mit {self.name(b)}" + (f" über {topic}" if topic else ""))
        mb.interact(a, self.now, tone, text=f"Gespräch mit {self.name(a)}" + (f" über {topic}" if topic else ""))

    def spread_rumor(self, rumor: Rumor, to: list[int]) -> int:
        """Gerücht an Bürger weitergeben. Gibt zurück, wie viele es glauben."""
        return sum(1 for cid in to if (m := self.get(cid)) is not None and m.hear_rumor(rumor, self.now))

    # --- Stündlich ---
    def on_tick(self, sim_time) -> None:
        dt = self.engine.config.minutes_per_tick / 60.0
        for cid, m in self.minds.items():
            c = self.engine.by_id(cid)
            if c is None:
                continue
            p = max(c.needs.values(), default=0.0) / 100.0
            n = m.traits["neurotizismus"] - 0.5
            days_alone = max(0.0, self.now - m.last_contact_t) / 24.0
            m.update_emotions({
                "angst": 10 + 40 * p + 25 * n + (15 if (not c.employed and c.cash < 2000) else 0),
                "aerger": 5 + 90 * max(0.0, p - 0.5) + 20 * n,
                "freude": c.mood(self.engine.weights) * (0.6 + 0.4 * m.traits["extraversion"]),
                "einsamkeit": min(80.0, 10 + 6 * days_alone) * (0.6 + 0.8 * m.traits["extraversion"])}, dt)
        self._think_credit = min(10.0, self._think_credit + self.think_per_hour * dt)
        if self.thinker is not None:
            self.queue_pending()
        elif self.pending:
            budget = int(self._think_credit) if self.llm is not None else 0
            self._think_credit -= self.think(self.llm, budget)

    # --- Täglich ---
    def on_day(self) -> None:
        """Täglicher Durchlauf: Erlebnisse auswerten, Meinungen, Ziele, Begegnungen, neue Entscheidungen."""
        now = self.now
        self.day += 1
        rng = random.Random(f"{self.seed}:{self.day}")
        people = self.engine.citizens
        for c in people:
            m = self.get(c.id)
            sit = self.situation(c)
            self._observe_life(m, c, sit, now)
            m.update_goals(now, sit)
            m.memory.consolidate(now)
            if len(people) > 1 and rng.random() < 0.3 + 0.6 * m.traits["extraversion"]:
                other = people[rng.randrange(len(people))]
                if other.id != c.id:
                    self._encounter(m, c, other, rng, now)
            self._maybe_request(m, c, sit, rng, now)
        if self.thinker is not None:
            self.queue_pending()
        else:
            self.think(self.llm, int(self._think_credit) if self.llm is not None else 0)

    def _observe_life(self, m: Mind, c: "Citizen", sit: dict[str, Any], now: float) -> None:
        emp = c.employer if c.employed else ""
        if m.last_employer is not None and emp != m.last_employer:
            if emp:
                firm = self.engine.firm_name(emp)
                m.remember(now, "arbeit", f"Neue Stelle bei {firm}", 0.6, 0.6)
            elif m.last_employer:
                m.remember(now, "arbeit", f"Stelle bei {self.engine.firm_name(m.last_employer)} verloren", 0.7, -0.6)
        m.last_employer = emp
        if emp:
            target = clamp((sit["wage_rel"] - 1.0) * 0.5 + (sit["mood"] - 50) / 200, -1.0, 1.0)
            key = f"firma:{emp}"
            m.shift_opinion(key, (target - m.opinions.get(key, 0.0)) * 0.1)
        m.shift_opinion("stadt", ((sit["mood"] - 50) / 60 - m.opinions.get("stadt", 0.0)) * 0.05)
        if c.desperate_ticks >= 24:
            m.remember(now, "not", "Große Not: der Hunger oder Mangel wird unerträglich", 0.7, -0.8)
        elif sit["poor"] and not sit["employed"]:
            m.remember(now, "geld", "Das Geld wird knapp", 0.35, -0.4)

    def _encounter(self, m: Mind, c: "Citizen", other: "Citizen", rng: random.Random, now: float) -> None:
        om = self.get(other.id)
        same_job = c.employed and c.employer and c.employer == other.employer
        kind = "kollege" if same_job else "nachbar" if rng.random() < 0.5 else "bekannt"
        tone = clamp(rng.gauss(0.1, 0.4) + (m.traits["vertraeglichkeit"] + om.traits["vertraeglichkeit"] - 1.0) * 0.3,
                     -1.0, 1.0)
        text = f"{'Streit' if tone < 0 else 'Schönes Gespräch'} mit {other.name}"
        rel = m.interact(other.id, now, tone, kind, text)
        om.interact(c.id, now, tone, kind, f"{'Streit' if tone < 0 else 'Schönes Gespräch'} mit {c.name}")
        # Gerüchte wandern mit
        if m.rumors and rng.random() < 0.2:
            r = max(m.rumors, key=lambda r: r.belief)
            if r.belief >= 0.5:
                om.hear_rumor(Rumor(r.id, r.text, r.subject, r.valence, r.truth, c.id, now), now)

    def _maybe_request(self, m: Mind, c: "Citizen", sit: dict[str, Any], rng: random.Random, now: float) -> None:
        if len(self.pending) >= MAX_PENDING or any(p.citizen == c.id for p in self.pending):
            return
        e, firm_op = m.emotions, m.opinions.get(f"firma:{sit['employer']}", 0.0)
        ref = max(1, self.engine.config.reference_wage)
        triggers: list[tuple[str, float]] = []
        if sit["employed"] and (firm_op < -0.2 or e["aerger"] > 55):
            triggers.append(("job_change", 0.15))
        if m.opinions.get("stadt", 0.0) < -0.3 or e["einsamkeit"] > 65:
            triggers.append(("move", 0.05))
        if sit["poor"] and (sit["desperate"] or max(c.needs.values(), default=0) > 70):
            triggers.append(("loan", 0.4))
        if any(r.kind == "partner" and r.affection > 50 for r in m.relations.values()):
            triggers.append(("child", 0.02))
        if (m.traits["offenheit"] > 0.7 or any(g.kind == "gruenden" for g in m.goals)) and c.cash >= 10 * ref:
            triggers.append(("found_firm", 0.01))
        for kind, p in triggers:
            if m.cooldown.get(kind, 0.0) <= now and rng.random() < p:
                self.request(c.id, kind, sit=sit)
                return

    # --- Entscheidungen ---
    def request(self, cid: int, kind: str, subject: Any = None, sit: dict[str, Any] | None = None) -> DecisionRequest | None:
        """Entscheidungsanfrage erzeugen (kompakter Kontext + Regel-Neigung). None bei unbekanntem Bürger."""
        m, c = self.get(cid), self.engine.by_id(cid)
        if m is None or c is None or kind not in DECISIONS:
            return None
        sit = sit or self.situation(c)
        question, threshold, options, urgency = DECISIONS[kind]
        if kind == "trust" and subject:
            question = f"Soll ich {self.name(int(subject.get('person', 0)))} glauben („{subject.get('claim', '')}“)?"
        req = DecisionRequest(self._next_id, cid, kind, question, list(options), self.context(m, c, sit),
                              decision_score(kind, m, sit, subject), threshold, self.now, urgency, subject)
        self._next_id += 1
        self.pending.append(req)
        if len(self.pending) > MAX_PENDING:
            self.think(None, 0, force=True, only=self.pending[0])
        return req

    def ask_trust(self, cid: int, person: int, claim: str, plausible: float = 0.5) -> DecisionRequest | None:
        return self.request(cid, "trust", {"person": person, "claim": claim, "plausible": plausible})

    def context(self, m: Mind, c: "Citizen", sit: dict[str, Any]) -> list[str]:
        """Kompakter Kontext für das Sprachmodell (bewusst klein: etwa 600 Zeichen)."""
        eur = lambda cents: f"{cents / 100:.0f} €"
        job = (f"arbeite bei {self.engine.firm_name(c.employer)} für {eur(sit['wage_day'])} am Tag"
               if c.employed and c.employer else "habe keine Arbeit")
        lines = [f"Ich bin {c.name}. Ich {job}, habe {eur(c.cash)}. Stimmung {sit['mood']:.0f}/100, fühle mich {m.feeling()}.",
                 f"Charakter: {m.profile_text()}."]
        if m.goals:
            lines.append("Ziele: " + "; ".join(g.text for g in m.goals[:3]) + ".")
        close = sorted(m.relations.items(), key=lambda kv: -abs(kv[1].affection))[:3]
        if close:
            lines.append("Nahestehende: " + "; ".join(f"{self.name(o)} ({r.kind}, {r.affection:+.0f})" for o, r in close))
        mem = m.memory.lines(self.now, 2)
        if mem:
            lines.append("Erinnerungen: " + " | ".join(mem))
        return lines

    def think(self, llm: Chatter | None, budget: int, force: bool = False, only: DecisionRequest | None = None) -> int:
        """Offene Entscheidungen abarbeiten. Gibt zurück, wie viele Modellaufrufe verbraucht wurden.

        Mit llm und budget > 0 beantwortet das Modell die dringendsten; ohne Modell, ohne Budget oder bei
        einem Fehler entscheidet die Regel. Anfragen, die nur auf Budget warten, werden nach MAX_WAIT_DAYS
        ebenfalls per Regel entschieden."""
        used = 0
        todo = [only] if only is not None else sorted(self.pending, key=lambda r: -(r.urgency + r.score))
        for req in todo:
            choice, source = None, "regeln"
            if llm is not None and used < budget:
                used += 1
                try:
                    choice = req.parse(llm.chat(req.llm_prompt(), json_mode=False))
                except Exception:   # Zeitüberschreitung, Modell weg ...
                    choice = None
                if choice is not None:
                    source = "modell"
            elif llm is not None and not force and (self.now - req.t) / 24.0 < MAX_WAIT_DAYS:
                continue            # wartet auf freies Denkbudget
            self.resolve(req, choice or req.fallback, source)
        return used

    def queue_pending(self) -> int:
        """Neue Anfragen beim Denk-Läufer des Knotens einreihen (Modell im Hintergrund, sonst Regel)."""
        n = 0
        for req in sorted(self.pending, key=lambda r: -(r.urgency + r.score)):
            if req.id in self._queued:
                continue
            self._queued.add(req.id)
            self.thinker.submit(PLANNER_KINDS.get(req.kind, req.kind), f"b.{self.engine.city.id}.{req.citizen}",
                                self._job(req))
            n += 1
        return n

    def _job(self, req: DecisionRequest) -> Job:
        def run() -> str | None:
            llm = self.llm
            return None if llm is None else req.parse(llm.chat(req.llm_prompt(), json_mode=False))

        def apply(value: Any, source: str) -> None:
            self._queued.discard(req.id)
            if not any(r is req for r in self.pending):          # inzwischen anders entschieden / Stand neu geladen
                return
            choice = value if source == "modell" and value in req.options else req.fallback
            self.resolve(req, choice, "modell" if source == "modell" and value in req.options else "regeln")
        return Job(run, lambda: req.fallback, apply)

    def resolve(self, req: DecisionRequest, choice: str, source: str = "regeln") -> Outcome | None:
        """Entscheidung festschreiben: merken, Ziele anpassen, Outcome bereitstellen."""
        if req in self.pending:
            self.pending.remove(req)
        m = self.get(req.citizen)
        if m is None or choice not in req.options:
            return None
        now = self.now
        acted = choice != req.options[0]
        m.cooldown[req.kind] = now + COOLDOWN_DAYS.get(req.kind, 0) * 24.0
        texts = {"job_change": ("Ich habe gekündigt, um etwas Neues zu suchen", "Ich bleibe bei meiner Stelle"),
                 "move": ("Ich ziehe in eine andere Stadt", "Ich bleibe hier wohnen"),
                 "loan": ("Ich nehme einen Kredit auf", "Ich verzichte auf einen Kredit"),
                 "child": ("Wir wollen ein Kind bekommen", "Wir warten mit einem Kind noch"),
                 "found_firm": ("Ich gründe eine eigene Firma", "Ich gründe doch keine Firma"),
                 "trust": ("Ich vertraue dem", "Ich traue dem nicht")}
        text = texts[req.kind][0 if acted else 1]
        m.remember(now, "entscheidung", text, 0.7 if acted else 0.3, 0.2 if acted else 0.0)
        if acted and req.kind == "job_change":
            m.goals.insert(0, Goal("arbeit", "eine bessere Stelle finden", 0.8, now))
        if acted and req.kind == "found_firm":
            m.goals.insert(0, Goal("gruenden", "meine Firma aufbauen", 0.9, now))
        if req.kind == "trust" and req.subject:
            m.interact(int(req.subject.get("person", 0)), now, 0.3 if acted else -0.4)
        m.goals = sorted(m.goals, key=lambda g: -g.strength)[:MAX_GOALS]
        out = Outcome(req.citizen, req.kind, choice, source, now, req.subject)
        self.outcomes.append(out)
        del self.outcomes[:-MAX_OUTCOMES]
        return out

    def quitters(self) -> list[int]:
        """Bürger, die sich zum Kündigen entschieden haben (Outcome wird verbraucht, Beschäftigung lokal beendet)."""
        ids = [o.citizen for o in self.outcomes if o.kind == "job_change" and o.choice == "kuendigen"]
        self.outcomes = [o for o in self.outcomes if not (o.kind == "job_change" and o.choice == "kuendigen")]
        for cid in ids:
            c = self.engine.by_id(cid)
            if c is not None:
                c.employed, c.employer, c.wage = False, "", 0
        return ids

    def take_outcomes(self) -> list[Outcome]:
        out, self.outcomes = self.outcomes, []
        return out

    # --- Chat (common/persona.py) ---
    def persona_extras(self, c: "Citizen") -> tuple[list[str], dict[str, str]]:
        """Zusätzliche Fakten und Regel-Antworten für Gespräche: Gedächtnis, Stimmung, Beziehungen."""
        m = self.get(c.id)
        if m is None:
            return [], {}
        now = self.now
        facts = [f"Ich fühle mich {m.feeling()}. Mein Charakter: {m.profile_text()}."]
        topics = {"gefuehl": f"Ich fühle mich gerade {m.feeling()}."}
        if m.goals:
            goals = "; ".join(g.text for g in m.goals[:3])
            facts.append(f"Meine Ziele: {goals}. Träume: {', '.join(m.dreams) or 'keine besonderen'}.")
            topics["ziel"] = f"Mir ist wichtig: {goals}."
        mem = m.memory.lines(now, 3)
        if mem:
            facts.append("Woran ich mich erinnere: " + " | ".join(mem))
            topics["erinnerung"] = "Ich erinnere mich: " + " ".join(f"{x}." for x in mem[:2])
        else:
            topics["erinnerung"] = "Es ist noch nicht viel passiert, woran ich mich erinnern würde."
        close = sorted(m.relations.items(), key=lambda kv: -abs(kv[1].affection))[:4]
        if close:
            rel = "; ".join(f"{self.name(o)} ({r.kind}, {'mag ich' if r.affection > 20 else 'nicht gut' if r.affection < -20 else 'neutral'})"
                            for o, r in close)
            facts.append("Menschen in meinem Leben: " + rel)
            topics["beziehung"] = "Wichtige Menschen für mich: " + rel + "."
        else:
            topics["beziehung"] = "Ich kenne hier noch kaum jemanden näher."
        ops = sorted(m.opinions.items(), key=lambda kv: -abs(kv[1]))[:3]
        if ops:
            txt = "; ".join(f"{self._subject(k)}: {'gut' if v > 0.15 else 'schlecht' if v < -0.15 else 'geteilt'}"
                            for k, v in ops)
            facts.append("Meine Meinung: " + txt)
            topics["meinung"] = "Ich halte so davon: " + txt + "."
        rum = [r for r in m.rumors if r.belief >= 0.5][-1:]
        if rum:
            facts.append(f"Gerücht, das ich gehört habe (ob es stimmt, weiß ich nicht): {rum[0].text}")
        return facts, topics

    def _subject(self, key: str) -> str:
        kind, _, name = key.partition(":")
        return f"Firma {self.engine.firm_name(name)}" if kind == "firma" and name else "die Stadt" if key == "stadt" else key

    # --- Speicherstand ---
    def to_state(self) -> dict[str, Any]:
        return {"v": 1, "seed": self.seed, "day": self.day, "next_id": self._next_id,
                "minds": {str(cid): m.to_state() for cid, m in self.minds.items()},
                "pending": [r.to_state() for r in self.pending]}

    def from_state(self, s: dict[str, Any]) -> "CityMind":
        """Zustand in dieses Objekt laden (Bürger-Zahl der Engine bleibt maßgeblich)."""
        self.seed = s.get("seed", self.seed)
        self.day = int(s.get("day", -1))
        self._next_id = int(s.get("next_id", 1))
        self.minds = {int(cid): Mind.from_state(int(cid), ms) for cid, ms in s.get("minds", {}).items()
                      if self.engine.by_id(int(cid)) is not None}
        self.pending = [DecisionRequest.from_state(r) for r in s.get("pending", [])
                        if self.engine.by_id(int(r["citizen"])) is not None]
        self._queued = set()
        return self
