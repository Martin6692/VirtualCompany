"""Gespräche der Bürger untereinander: Begegnungen, Gerüchte, Jobtipps, Streit und Freundschaft.

Alltagsgespräche laufen nach Regeln und Vorlagen (billig, kein Sprachmodell). Nur seltene wichtige
Gespräche (Streit, Jobwechsel-Rat, starkes Gerücht) gehen mit einem Tagesbudget an das Sprachmodell,
mit Regel-Vorlage als Rückfall. Reine Logik: kein Redis, kein Master (Anbindung in city/node.py).

Schmale Schnittstelle zu den Bürgern (duck typing, alles Weitere ist optional):
    person.id, person.name, person.employed, person.employer      (Pflicht)
    person.needs (dict)                      Freizeitbedarf sinkt nach netten Gesprächen
    person.remember(text, importance)        Gedächtnis (Bürger-Geist, city/mind.py), sonst ohne
    person.relations (dict: id -> Wert)      Beziehungen des Bürger-Geists, sonst eigene Verwaltung

Gerüchte haben Wahrheitsgehalt (0 erfunden … 1 stimmt), werden beim Weitererzählen manchmal
verfälscht (stärker, schwächer, selten ins Gegenteil) und verblassen mit der Zeit. Stadtübergreifend:
`take_outbox()` liefert Gerüchte, die der Knoten als Nachricht „gossip“ an den Master schickt;
`receive_gossip()` nimmt welche aus anderen Städten an.
"""

from __future__ import annotations

import logging
import random
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from virtualcompany.city import flavor
from virtualcompany.common.persona import city_character, home_of
from virtualcompany.common.thinkrunner import Job

log = logging.getLogger(__name__)

LOG_KEEP = 30                 # Gesprächsprotokoll je Person
SLEEP_FROM, SLEEP_TO = 23, 7  # nachts keine Gespräche
FRIEND_AT = 0.5               # ab diesem Wert gelten zwei als Freunde
BELIEF_MIN = 0.12             # darunter vergisst man ein Gerücht
DAILY_FADE = 0.88
KINDS = ("nachbar", "kollege", "familie", "freund")


class Chatter(Protocol):
    def chat(self, messages: list[dict[str, str]], json_mode: bool = True) -> str: ...


@dataclass
class SocialConfig:
    meet_share: float = 0.06      # Anteil der wachen Bürger, die pro Tick ein Gespräch anfangen
    max_meetings: int = 40        # Denkbudget: höchstens so viele Gespräche je Tick
    llm_per_day: int = 6          # so viele wichtige Gespräche je Tag dürfen ans Sprachmodell
    travel_chance: float = 0.04   # Chance, dass ein Gerücht in eine andere Stadt weiterzieht


@dataclass
class Rumor:
    id: int
    subject: str                  # "firm" | "price" | "person"
    subject_id: str
    subject_name: str
    sign: int                     # +1 gut, -1 schlecht
    intensity: int                # 1 leise … 3 übertrieben
    truth: float                  # 0 erfunden … 1 stimmt
    origin: str = ""              # wer es zuerst in die Welt gesetzt hat
    born: int = 0
    hops: int = 0
    parent: int = 0
    from_city: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Rumor":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})

    def text(self) -> str:
        n, i = self.subject_name, self.intensity
        alt = self.id % 2 == 1                     # zwei Erzählweisen je Gerücht (stabil je Nummer)
        if self.subject == "firm":
            good = (("soll ganz ordentlich zahlen", "zahlt angeblich richtig gut", "zahlt Löhne, von denen andere nur träumen")
                    if not alt else flavor.RUMOR_FIRM_GOOD_ALT)
            bad = (("soll ziemlich knauserig sein", "zahlt angeblich schlecht", "steht kurz vor der Pleite, heißt es")
                   if not alt else flavor.RUMOR_FIRM_BAD_ALT)
        elif self.subject == "price":
            good = (f"{n} soll bald etwas billiger werden", f"{n} wird angeblich deutlich billiger", f"{n} verschenken sie bald fast")
            bad = (f"{n} soll etwas teurer werden", f"{n} wird angeblich deutlich teurer", f"{n} wird bald unbezahlbar")
            return f"{(good if self.sign > 0 else bad)[i - 1]}"
        else:
            good = (("soll ein netter Mensch sein", "soll ein richtig guter Chef sein", "ist angeblich ein Vorbild für alle")
                    if not alt else flavor.RUMOR_PERSON_GOOD_ALT)
            bad = (("soll ein schwieriger Chef sein", "soll ein richtig schlechter Chef sein", "behandelt Leute angeblich wie Dreck")
                   if not alt else flavor.RUMOR_PERSON_BAD_ALT)
        return f"{n} {(good if self.sign > 0 else bad)[i - 1]}"


@dataclass
class PersonSocial:
    log: deque = field(default_factory=lambda: deque(maxlen=LOG_KEEP))
    beliefs: dict[int, float] = field(default_factory=dict)       # Gerücht -> Glaube 0..1
    opinions: dict[str, float] = field(default_factory=dict)      # "firm:<id>" -> -1..1
    leads: dict[str, float] = field(default_factory=dict)         # Firma -> Jobtipp-Stärke
    rel: dict[int, float] = field(default_factory=dict)           # eigene Beziehungen (Rückfall)
    mood_bonus: float = 0.0                                       # -10 … +10, verblasst

    def to_dict(self) -> dict[str, Any]:
        return {"log": list(self.log), "beliefs": {str(k): v for k, v in self.beliefs.items()},
                "opinions": self.opinions, "leads": self.leads,
                "rel": {str(k): v for k, v in self.rel.items()}, "mood_bonus": self.mood_bonus}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PersonSocial":
        p = cls()
        p.log.extend(d.get("log", []))
        p.beliefs = {int(k): float(v) for k, v in d.get("beliefs", {}).items()}
        p.opinions = {str(k): float(v) for k, v in d.get("opinions", {}).items()}
        p.leads = {str(k): float(v) for k, v in d.get("leads", {}).items()}
        p.rel = {int(k): float(v) for k, v in d.get("rel", {}).items()}
        p.mood_bonus = float(d.get("mood_bonus", 0.0))
        return p


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _surname(name: str) -> str:
    return name.rsplit(" ", 1)[-1]


class SocialEngine:
    """Das Gesprächsleben einer Stadt."""

    def __init__(self, city_id: str, city_name: str, seed: int | None = None,
                 config: SocialConfig | None = None, llm: Chatter | None = None, tags: tuple[str, ...] = ()):
        self.city_id, self.city_name = city_id, city_name
        self.tags = tuple(tags)                 # Charakter der Stadt (Straßen, Viertel, Vorlagen)
        self.now: datetime | None = None        # Zeit des laufenden Gesprächs (Jahreszeit der Vorlagen)
        self.cfg = config or SocialConfig()
        self.llm = llm
        self.thinker: Any = None             # Denk-Läufer des Knotens (common/thinkrunner.py), sonst synchron
        self.rng = random.Random(f"social:{city_id}" if seed is None else seed)
        self.state: dict[int, PersonSocial] = {}
        self.rumors: dict[int, Rumor] = {}
        self._next_rumor = 1
        self.outbox: list[dict[str, Any]] = []
        self.day = -1
        self.llm_today = 0
        self.stats = {"talks": 0, "rumors_born": 0, "distorted": 0, "llm": 0, "tips": 0, "quarrels": 0}

    # --- Zugriff ---------------------------------------------------------------
    def ps(self, pid: int) -> PersonSocial:
        return self.state.setdefault(int(pid), PersonSocial())

    def _rel(self, p: Any) -> dict[int, float]:
        r = getattr(p, "relations", None)
        return r if isinstance(r, dict) else self.ps(p.id).rel

    def affinity(self, a: Any, b: Any) -> float:
        return float(self._rel(a).get(b.id, 0.0))

    def _bond(self, a: Any, b: Any, delta: float) -> None:
        for x, y in ((a, b), (b, a)):
            r = self._rel(x)
            r[y.id] = round(_clamp(float(r.get(y.id, 0.0)) + delta, -1.0, 1.0), 3)

    @staticmethod
    def _remember(p: Any, text: str, importance: float) -> None:
        fn = getattr(p, "remember", None)
        if callable(fn):
            try:
                fn(text, importance)
            except Exception:  # Gedächtnis darf Gespräche nie stören
                log.debug("remember fehlgeschlagen", exc_info=True)

    # --- Gerüchte --------------------------------------------------------------
    def new_rumor(self, subject: str, subject_id: str, subject_name: str, sign: int, intensity: int = 1,
                  truth: float = 1.0, origin: str = "", tick: int = 0, **kw: Any) -> Rumor:
        r = Rumor(self._next_rumor, subject, subject_id, subject_name, 1 if sign >= 0 else -1,
                  int(_clamp(intensity, 1, 3)), _clamp(truth, 0.0, 1.0), origin, tick, **kw)
        self._next_rumor += 1
        self.rumors[r.id] = r
        self.stats["rumors_born"] += 1
        return r

    def _retell(self, r: Rumor, tick: int) -> Rumor:
        """Beim Weitererzählen wird manchmal etwas verfälscht."""
        rng = self.rng
        sign, inten, truth = r.sign, r.intensity, r.truth
        if rng.random() < 0.25:
            inten = int(_clamp(inten + rng.choice((-1, 1, 1)), 1, 3))
            truth *= 0.8
        if rng.random() < 0.05:
            sign = -sign
            truth *= 0.3
        if (sign, inten) == (r.sign, r.intensity):
            r.hops += 1
            return r
        self.stats["distorted"] += 1
        c = self.new_rumor(r.subject, r.subject_id, r.subject_name, sign, inten, truth, r.origin, tick,
                           hops=r.hops + 1, parent=r.id, from_city=r.from_city)
        return c

    def _opinion_shift(self, p: Any, r: Rumor, strength: float) -> None:
        if r.subject in ("firm", "person"):
            key = f"firm:{r.subject_id}" if r.subject == "firm" else f"boss:{r.subject_id}"
            o = self.ps(p.id).opinions
            o[key] = round(_clamp(o.get(key, 0.0) + r.sign * r.intensity * 0.12 * strength, -1, 1), 3)

    def hear(self, p: Any, r: Rumor, strength: float) -> bool:
        """Person p glaubt Gerücht r mit gegebener Stärke. False, wenn sie es abtut."""
        if strength < BELIEF_MIN:
            return False
        s = self.ps(p.id)
        s.beliefs[r.id] = max(s.beliefs.get(r.id, 0.0), round(min(1.0, strength), 3))
        self._opinion_shift(p, r, strength)
        return True

    # --- Hauptschritt ----------------------------------------------------------
    def step(self, tick: int, sim_time: datetime, people: list[Any], ctx: dict[str, Any] | None = None) -> int:
        """Ein Tick Gespräche. ctx: {"firms": {id: {name, boss, wage, hiring}}, "prices": {gut: {name, last, ref}}}"""
        ctx = ctx or {}
        day = sim_time.toordinal()
        if day != self.day:
            self._new_day(day, people, ctx, tick)
        if SLEEP_FROM <= sim_time.hour or sim_time.hour < SLEEP_TO or len(people) < 2:
            return 0
        n = min(self.cfg.max_meetings, max(1, round(len(people) * self.cfg.meet_share)))
        done = 0
        by_emp: dict[str, list[Any]] = {}
        idx = {p.id: i for i, p in enumerate(people)}
        for p in people:
            if p.employed and p.employer:
                by_emp.setdefault(p.employer, []).append(p)
        for _ in range(n):
            a = self.rng.choice(people)
            found = self._partner(a, people, by_emp, idx)
            if found is None:
                continue
            b, kind = found
            self._talk(tick, sim_time, a, b, kind, ctx, by_emp)
            done += 1
        return done

    def _partner(self, a: Any, people: list[Any], by_emp: dict[str, list[Any]], idx: dict[int, int]):
        rng = self.rng
        i = idx[a.id]
        options: list[tuple[str, Any]] = []
        nb = people[max(0, i - 3):i] + people[i + 1:i + 4]
        if nb:
            options.append(("nachbar", rng.choice(nb)))
        if a.employed and a.employer:
            mates = [c for c in by_emp.get(a.employer, ()) if c is not a]
            if mates:
                options.append(("kollege", rng.choice(mates)))
        fam = [c for c in nb + rng.sample(people, min(8, len(people))) if c is not a
               and _surname(c.name) == _surname(a.name)]
        if fam:
            options.append(("familie", rng.choice(fam)))
        r = self._rel(a)
        friends = [people[idx[k]] for k, v in r.items() if v >= FRIEND_AT and k in idx and k != a.id]
        if friends:
            options.append(("freund", rng.choice(friends)))
        if not options:
            return None
        kind, b = rng.choice(options)
        return b, kind

    def _new_day(self, day: int, people: list[Any], ctx: dict[str, Any], tick: int) -> None:
        first = self.day < 0
        self.day, self.llm_today = day, 0
        if first:
            return
        for pid, s in list(self.state.items()):
            for rid in list(s.beliefs):
                s.beliefs[rid] = round(s.beliefs[rid] * DAILY_FADE, 3)
                if s.beliefs[rid] < BELIEF_MIN:
                    del s.beliefs[rid]
            for k in list(s.opinions):
                s.opinions[k] = round(s.opinions[k] * 0.97, 3)
            for k in list(s.leads):
                s.leads[k] = round(s.leads[k] * 0.9, 3)
                if s.leads[k] < 0.1:
                    del s.leads[k]
            s.mood_bonus = round(s.mood_bonus * 0.8, 2)
        live = {rid for s in self.state.values() for rid in s.beliefs} | {r.parent for r in self.rumors.values()}
        for rid in [k for k in self.rumors if k not in live]:
            del self.rumors[rid]
        self._observe(people, ctx, tick)

    def _observe(self, people: list[Any], ctx: dict[str, Any], tick: int) -> None:
        """Eigene Erfahrung wird zum Gerücht: der Lohn im eigenen Betrieb, ein auffälliger Preis."""
        firms = ctx.get("firms", {})
        wages = [f["wage"] for f in firms.values() if f.get("wage")]
        avg = sum(wages) / len(wages) if wages else 0
        for p in people:
            if self.rng.random() > 0.03:
                continue
            f = firms.get(p.employer) if p.employed else None
            if f and avg and f.get("wage"):
                diff = f["wage"] / avg - 1
                if abs(diff) > 0.1:
                    r = self.new_rumor("firm", p.employer, f["name"], 1 if diff > 0 else -1,
                                       1 if abs(diff) < 0.3 else 2, 1.0, p.name, tick)
                    self.hear(p, r, 0.9)
                    continue
            prices = ctx.get("prices", {})
            if prices:
                g, pr = self.rng.choice(sorted(prices.items()))
                if pr.get("ref") and abs(pr["last"] / pr["ref"] - 1) > 0.15:
                    up = pr["last"] > pr["ref"]
                    r = self.new_rumor("price", g, pr["name"], -1 if up else 1, 1, 1.0, p.name, tick)
                    self.hear(p, r, 0.8)

    # --- Ein Gespräch ----------------------------------------------------------
    def _talk(self, tick: int, now: datetime, a: Any, b: Any, kind: str, ctx: dict[str, Any],
              by_emp: dict[str, list[Any]]) -> None:
        rng = self.rng
        self.now = now
        aff = self.affinity(a, b)
        topics = ["smalltalk", "gerücht", "gerücht", "jobtipp", "privat", "streit"]
        weights = {"nachbar": (3, 3, 3, 1, 1, 1), "kollege": (2, 2, 2, 4, 1, 1),
                   "familie": (1, 1, 1, 1, 5, 2), "freund": (2, 2, 2, 2, 4, 0.3)}[kind]
        if aff < -0.3:
            weights = (1, 1, 1, 0.2, 0.2, 5)
        topic = rng.choices(topics, weights)[0]
        if topic == "jobtipp" and not self._can_tip(a, b, ctx):
            topic = "gerücht"
        if topic == "gerücht" and not self.ps(a.id).beliefs:
            topic = "smalltalk"
        handler = {"smalltalk": self._smalltalk, "gerücht": self._rumor_talk, "jobtipp": self._tip_talk,
                   "privat": self._private, "streit": self._quarrel}[topic]
        text, important, delta, importance = handler(tick, a, b, kind, ctx, by_emp)
        source = "regeln"
        if important and self.llm is not None and self.llm_today < self.cfg.llm_per_day:
            self.llm_today += 1
            if self.thinker is not None:        # Modell im Hintergrund: Vorlage gilt, bis der Satz fertig ist
                entries = self._finish(tick, now, a, b, kind, topic, text, source, delta, importance)
                self._queue_line(entries, a, b, kind, topic, text)
                return
            fancy = self._llm_line(a, b, kind, topic, text)
            if fancy:
                text, source = fancy, "modell"
                self.stats["llm"] += 1
        self._finish(tick, now, a, b, kind, topic, text, source, delta, importance)

    def _finish(self, tick: int, now: datetime, a: Any, b: Any, kind: str, topic: str, text: str,
                source: str, delta: float, importance: float) -> list[dict[str, Any]]:
        self.stats["talks"] += 1
        self._bond(a, b, delta)
        when = now.strftime("%d.%m. %H:%M")
        entries: list[dict[str, Any]] = []
        for me, other in ((a, b), (b, a)):
            s = self.ps(me.id)
            entry = {"tick": tick, "time": when, "with": other.id, "with_name": other.name, "kind": kind,
                     "topic": topic, "text": text, "source": source}
            entries.append(entry)
            s.log.append(entry)
            s.mood_bonus = round(_clamp(s.mood_bonus + (4 * delta if delta > 0 else 8 * delta), -10, 10), 2)
            needs = getattr(me, "needs", None)
            if isinstance(needs, dict) and "freizeit" in needs and delta > 0:
                needs["freizeit"] = max(0.0, needs["freizeit"] - 6 * delta * 10)
            self._remember(me, f"Gespräch mit {other.name} ({kind}, {topic}): {text}", importance)
        return entries

    def _queue_line(self, entries: list[dict[str, Any]], a: Any, b: Any, kind: str, topic: str, base: str) -> None:
        """Satz des Modells später in die Protokolleinträge einsetzen (Denk-Läufer, nie im Tick)."""
        def run() -> str | None:
            return self._llm_line(a, b, kind, topic, base) or None

        def apply(value: Any, source: str) -> None:
            if source == "modell" and value:
                for e in entries:
                    e["text"], e["source"] = value, "modell"
                self.stats["llm"] += 1
        self.thinker.submit("gespraech", f"{self.city_id}:{a.id}-{b.id}", Job(run, lambda: None, apply))

    @staticmethod
    def _can_tip(a: Any, b: Any, ctx: dict[str, Any]) -> bool:
        firms = ctx.get("firms", {})
        return bool(firms) and (a.employed or not b.employed)

    # Themen: jede Funktion gibt (Text, wichtig?, Beziehungsänderung, Wichtigkeit fürs Gedächtnis) zurück
    def _vars(self, a: Any, b: Any) -> dict[str, str]:
        """Platzhalter der Vorlagen: Namen, Stadt, Straße und Viertel beider Personen."""
        sa, va = home_of(self.city_id, a.id, self.tags)
        sb, vb = home_of(self.city_id, b.id, self.tags)
        return {"a": a.name, "b": b.name, "stadt": self.city_name, "strasse": sa, "viertel": va,
                "strasse_b": sb, "viertel_b": vb}

    def _season(self) -> str:
        m = self.now.month if self.now else 6
        return "winter" if m in (12, 1, 2) else "fruehling" if m in (3, 4, 5) else "sommer" if m in (6, 7, 8) else "herbst"

    def _smalltalk(self, tick, a, b, kind, ctx, by_emp):
        pool = (flavor.SMALLTALK_ANY + flavor.SMALLTALK_SEASON[self._season()]
                + flavor.SMALLTALK_CHARACTER[city_character(self.tags)] + flavor.GOSSIP)
        t = self.rng.choice(pool).format(**self._vars(a, b))
        return t, False, 0.03, 0.1

    def _private(self, tick, a, b, kind, ctx, by_emp):
        t = flavor.PRIVATE.get(kind, flavor.PRIVATE["other"])
        return self.rng.choice(t).format(**self._vars(a, b)), False, 0.06, 0.3

    def _quarrel(self, tick, a, b, kind, ctx, by_emp):
        self.stats["quarrels"] += 1
        aff = self.affinity(a, b)
        if aff < -0.3 and self.rng.random() < 0.3:
            return f"{a.name} und {b.name} vertragen sich nach langem Streit wieder.", True, 0.25, 0.6
        why = self.rng.choice(flavor.QUARREL_REASONS).format(b=b.name)
        return f"{a.name} und {b.name} streiten sich {why}.", True, -0.18, 0.7

    def _rumor_talk(self, tick, a, b, kind, ctx, by_emp):
        sa, sb = self.ps(a.id), self.ps(b.id)
        known = [rid for rid in sa.beliefs if rid in self.rumors]
        if not known:
            return self._smalltalk(tick, a, b, kind, ctx, by_emp)
        rid = self.rng.choices(known, [sa.beliefs[k] for k in known])[0]
        r = self._retell(self.rumors[rid], tick)
        trust = 0.6 + 0.4 * max(0.0, self.affinity(b, a)) + (0.1 if kind in ("familie", "freund") else 0)
        strength = sa.beliefs[rid] * 0.85 * trust
        believed = self.hear(b, r, strength)
        reaction = "glaubt es" if strength > 0.5 else "ist skeptisch" if believed else "winkt ab"
        t = f"{a.name} erzählt {b.name}: „{r.text()}“. {b.name} {reaction}."
        important = r.intensity >= 3 or (r.subject == "firm" and r.sign < 0 and r.hops >= 2)
        if (believed and r.hops >= 1 and r.subject_id and self.rng.random() < self.cfg.travel_chance
                and r.intensity >= 2):
            self.outbox.append({"rumor": r.to_dict(), "from_name": a.name, "from_city": self.city_id})
        return t, important, 0.02, 0.2 + 0.3 * (r.subject == "firm")

    def _tip_talk(self, tick, a, b, kind, ctx, by_emp):
        firms = ctx.get("firms", {})
        sb = self.ps(b.id)
        if a.employed and a.employer in firms:
            f = firms[a.employer]
            fid, name = a.employer, f["name"]
            op = self.ps(a.id).opinions.get(f"firm:{fid}", 0.0)
            boss = f.get("boss", "der Chef")
            mates = [c for c in by_emp.get(a.employer, ()) if c is not a and c is not b]
            parts = []
            if f.get("hiring") and not b.employed:
                parts.append(f"bei {name} werden gerade Leute gesucht")
                sb.leads[fid] = round(min(1.0, sb.leads.get(fid, 0) + 0.6 + 0.2 * max(0, self.affinity(b, a))), 3)
                self.stats["tips"] += 1
                self._bond(a, b, 0.05)
            if op > 0.2:
                parts.append(f"{boss} sei ein fairer Chef")
                sb.opinions[f"boss:{fid}"] = round(_clamp(sb.opinions.get(f"boss:{fid}", 0) + 0.15, -1, 1), 3)
            elif op < -0.2:
                parts.append(f"unter {boss} sei die Stimmung schlecht")
                sb.opinions[f"boss:{fid}"] = round(_clamp(sb.opinions.get(f"boss:{fid}", 0) - 0.15, -1, 1), 3)
            if mates and kind == "kollege":
                m = self.rng.choice(mates)
                parts.append(f"Kollege {m.name} sei " + self.rng.choice(("sehr hilfsbereit", "ein bisschen faul")))
            if not parts:
                parts.append(f"bei {name} sei es ganz in Ordnung")
            return f"{a.name} gibt {b.name} einen Tipp: " + ", ".join(parts) + ".", bool(sb.leads.get(fid)), 0.05, 0.6
        # Arbeitsloser a erzählt, wo er sich bewirbt
        open_firms = [fid for fid, f in firms.items() if f.get("hiring")]
        if open_firms and not b.employed:
            fid = self.rng.choice(open_firms)
            sb.leads[fid] = round(min(1.0, sb.leads.get(fid, 0) + 0.4), 3)
            self.stats["tips"] += 1
            return f"{a.name} erzählt {b.name}, dass {firms[fid]['name']} Leute sucht.", False, 0.04, 0.5
        return self._smalltalk(tick, a, b, kind, ctx, by_emp)

    def _llm_line(self, a: Any, b: Any, kind: str, topic: str, base: str) -> str:
        msgs = [{"role": "system", "content":
                 "Du schreibst einen einzigen kurzen deutschen Satz (höchstens 25 Wörter) über ein Gespräch "
                 "zweier Bürger einer kleinen Stadt. Erfinde keine neuen Fakten."},
                {"role": "user", "content": f"Beziehung: {kind}. Thema: {topic}. Ereignis: {base}"}]
        try:
            out = " ".join(str(self.llm.chat(msgs, json_mode=False)).split())[:300]
            return out
        except Exception as e:
            log.warning("Sprachmodell für Gespräch nicht erreichbar (%s), Vorlage bleibt", e)
            return ""

    # --- Wirkung auf Entscheidungen ---------------------------------------------
    def mood_bonus(self, pid: int) -> float:
        return self.ps(pid).mood_bonus

    def application_hint(self, p: Any) -> dict[str, Any]:
        """Ein Arbeitsloser mit Jobtipp bewirbt sich gezielt und gibt sich mit etwas weniger zufrieden."""
        leads = self.ps(p.id).leads
        if not leads:
            return {}
        fid = max(leads, key=leads.get)
        return {"prefer": fid, "wage_factor": round(1.0 - 0.15 * leads[fid], 3)}

    def job_changers(self, people: list[Any], ctx: dict[str, Any]) -> list[int]:
        """Beschäftigte, die wegen schlechter Meinung über den Chef und eines Jobtipps kündigen."""
        out = []
        firms = ctx.get("firms", {})
        for p in people:
            if not (p.employed and p.employer):
                continue
            s = self.ps(p.id)
            other = [f for f, v in s.leads.items() if f != p.employer and f in firms and v > 0.4]
            unhappy = s.opinions.get(f"firm:{p.employer}", 0) + s.opinions.get(f"boss:{p.employer}", 0) < -0.35
            if other and unhappy and self.rng.random() < 0.5:
                out.append(p.id)
                self._remember(p, f"Ich kündige: {firms[p.employer]['name']} gefällt mir nicht mehr.", 0.9)
        return out

    # --- Gerüchte zwischen Städten ---------------------------------------------
    def take_outbox(self) -> list[dict[str, Any]]:
        out, self.outbox = self.outbox, []
        return out

    def receive_gossip(self, items: list[dict[str, Any]], people: list[Any], tick: int, now: datetime) -> int:
        n = 0
        for it in items[:20]:
            if not people:
                break
            try:
                r = Rumor.from_dict(it["rumor"])
            except (KeyError, TypeError):
                continue
            src = str(it.get("from_city", r.from_city))
            if src == self.city_id:
                continue
            r.id, r.parent, r.from_city = self._next_rumor, 0, src
            self._next_rumor += 1
            r.truth *= 0.9
            self.rumors[r.id] = r
            p = self.rng.choice(people)
            if self.hear(p, r, 0.5):
                n += 1
                text = f"{p.name} hört aus {src}: „{r.text()}“ (erzählt von {it.get('from_name', 'jemandem')})."
                self.ps(p.id).log.append({"tick": tick, "time": now.strftime("%d.%m. %H:%M"), "with": 0,
                                          "with_name": str(it.get("from_name", "jemand aus " + src)),
                                          "kind": "ferne", "topic": "gerücht", "text": text, "source": "regeln"})
                self._remember(p, text, 0.4)
        return n

    # --- Anzeige ---------------------------------------------------------------
    def recent(self, pid: int, n: int = 5) -> list[dict[str, Any]]:
        return list(self.ps(pid).log)[-n:]

    def talk_summary(self, pid: int) -> str:
        entries = self.recent(pid, 3)
        if not entries:
            return "Ich habe in letzter Zeit mit niemandem richtig gesprochen."
        last = entries[-1]
        first = f"Zuletzt habe ich mit {last['with_name']} gesprochen ({_topic_word(last['topic'])})."
        more = [f"{e['with_name']} ({_topic_word(e['topic'])})" for e in entries[:-1][::-1]]
        return first + (" Davor: " + ", ".join(more) + "." if more else "")

    def talk_facts(self, pid: int, n: int = 3) -> list[str]:
        return [f"Gespräch {e['time']}: {e['text']}" for e in self.recent(pid, n)]

    # --- Speicherstand -----------------------------------------------------------
    def to_state(self) -> dict[str, Any]:
        return {"state": {str(k): v.to_dict() for k, v in self.state.items()},
                "rumors": {str(k): r.to_dict() for k, r in self.rumors.items()},
                "next_rumor": self._next_rumor, "day": self.day, "stats": dict(self.stats),
                "outbox": list(self.outbox), "rng": _rng_to_json(self.rng)}

    def from_state(self, d: dict[str, Any]) -> None:
        self.state = {int(k): PersonSocial.from_dict(v) for k, v in d.get("state", {}).items()}
        self.rumors = {int(k): Rumor.from_dict(v) for k, v in d.get("rumors", {}).items()}
        self._next_rumor = int(d.get("next_rumor", 1))
        self.day = int(d.get("day", -1))
        self.stats.update(d.get("stats", {}))
        self.outbox = list(d.get("outbox", []))
        if d.get("rng"):
            _rng_from_json(self.rng, d["rng"])


def _topic_word(topic: str) -> str:
    return {"smalltalk": "Alltägliches", "gerücht": "ein Gerücht", "jobtipp": "ein Jobtipp",
            "privat": "Privates", "streit": "ein Streit"}.get(topic, topic)


def _rng_to_json(rng: random.Random) -> list:
    v, internal, g = rng.getstate()
    return [v, list(internal), g]


def _rng_from_json(rng: random.Random, d: list) -> None:
    rng.setstate((d[0], tuple(d[1]), d[2]))
