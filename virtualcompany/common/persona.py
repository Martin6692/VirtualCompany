"""Gespräche mit Personen der Welt.

Jede Person (Bürger, Chef, Mitarbeiter) kann gefragt werden, was sie gerade tut und wie es ihr geht.
Der Knoten, auf dem die Person lebt, stellt aus ihrem echten Zustand eine Persona zusammen (Name, Rolle,
Tätigkeit, Fakten). Ein lokales Sprachmodell (Ollama, nur Intranet) antwortet in Ich-Form und darf
nur diese Fakten benutzen. Ohne Modell oder bei einem Fehler antworten feste Regeln aus denselben
Fakten, so bleibt die Chatbox immer benutzbar.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

log = logging.getLogger(__name__)
MAX_QUESTION = 500
MAX_ANSWER = 700


class Chatter(Protocol):
    def chat(self, messages: list[dict[str, str]], json_mode: bool = True) -> str: ...


@dataclass
class Persona:
    agent: str                       # Kennung, z. B. "chef", "mitarbeiter-1", "b.stadt-1.17"
    name: str
    role: str                        # z. B. "Bürger von Lindenfeld"
    activity: str                    # was die Person gerade tut (Workflow)
    facts: list[str] = field(default_factory=list)
    topics: dict[str, str] = field(default_factory=dict)   # Themengruppe -> Antwortsatz (Regel-Antworten)

    def card(self) -> dict[str, Any]:
        return {"agent": self.agent, "name": self.name, "role": self.role, "activity": self.activity}


KEYWORDS: dict[str, tuple[str, ...]] = {
    "tun": ("was machst", "was tust", "gerade", "beschäftig", "tätig", "aufgabe", "workflow", "treibst",
            "was machen sie", "was tun sie"),
    "geld": ("geld", "verdien", "lohn", "gehalt", "konto", "kasse", "bezahl", "spar", "einkommen", "umsatz", "gewinn"),
    "arbeit": ("arbeit", "job", "stelle", "beruf", "firma", "kollegen", "mitarbeiter", "angestellt"),
    "essen": ("hunger", "essen", "brot", "satt", "durst"),
    "stimmung": ("wie geht", "stimmung", "zufrieden", "glücklich", "gut gehts", "gut geht"),
    "preis": ("preis", "teuer", "billig", "kosten", "markt"),
    "ziel": ("ziel", "plan", "strategie", "idee", "zukunft", "vorhaben", "wünsch"),
    "gespraech": ("gespräch", "gesprochen", "geredet", "unterhal", "erzähl", "gerücht", "klatsch", "neuigkeit",
                  "getratscht", "geplaudert"),
    "erinnerung": ("erinner", "gestern", "tagebuch", "passiert", "erlebt", "früher"),
    "gefuehl": ("fühl", "gefühl", "angst", "ärger", "wütend", "einsam", "traurig", "freust"),
    "beziehung": ("freund", "familie", "partner", "nachbar", "feind", "beziehung", "mögen", "magst"),
    "meinung": ("meinung", "halten sie von", "hältst", "denkst", "gerücht", "chef", "stadt", "vertrau"),
    "lager": ("lager", "vorrat", "bestand", "produz", "herstell"),
}


def pick_topics(question: str) -> list[str]:
    q = question.lower()
    return [t for t, words in KEYWORDS.items() if any(w in q for w in words)]


def pick_topic(question: str) -> str | None:
    topics = pick_topics(question)
    return topics[0] if topics else None


def rule_answer(p: Persona, question: str) -> str:
    """Bis zu zwei passende Themen der Frage beantworten (z. B. „Was machst du und wie viel Geld hast du?“)."""
    parts = [p.topics[t] for t in pick_topics(question) if t in p.topics][:2]
    if parts:
        return " ".join(parts)
    base = f"Ich bin {p.name}, {p.role}. Gerade bin ich dabei: {p.activity}."
    if p.topics.get("stimmung"):
        return f"{base} {p.topics['stimmung']}"
    return base


def clean(text: str) -> str:
    text = re.sub(r"\s+", " ", str(text)).strip()
    return text[:MAX_ANSWER]


def llm_prompt(p: Persona, question: str, history: list[tuple[str, str]], clock: str) -> list[dict[str, str]]:
    system = (f"Du bist {p.name}, {p.role}, in einer kleinen simulierten Stadt- und Wirtschaftswelt. "
              "Antworte auf Deutsch in der Ich-Form, wie eine normale Person, in höchstens drei kurzen Sätzen. "
              "Benutze ausschließlich die Fakten unten. Steht etwas nicht dort, sage ehrlich, dass du es nicht "
              "weißt. Erfinde keine Zahlen und erwähne nicht, dass du ein Programm oder eine Simulation bist.")
    facts = "\n".join(f"- {f}" for f in p.facts)
    context = f"Es ist {clock}.\nDu bist gerade dabei: {p.activity}.\nFakten über dich:\n{facts}"
    messages = [{"role": "system", "content": system}, {"role": "user", "content": context}]
    for q, a in history[-4:]:
        messages += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
    messages.append({"role": "user", "content": question})
    return messages


def answer(p: Persona, question: str, history: list[tuple[str, str]], clock: str,
           llm: Chatter | None) -> tuple[str, str]:
    """Antwort und Quelle ("modell" oder "regeln")."""
    question = question.strip()[:MAX_QUESTION]
    if llm is not None:
        try:
            text = clean(llm.chat(llm_prompt(p, question, history, clock), json_mode=False))
            if text:
                return text, "modell"
        except Exception as e:  # LLMError, Zeitüberschreitung ...
            log.warning("Sprachmodell antwortet nicht (%s) – Regel-Antwort für %s", e, p.agent)
    return rule_answer(p, question), "regeln"
