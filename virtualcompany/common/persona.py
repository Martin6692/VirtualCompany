"""Gespräche mit Personen der Welt.

Jede Person (Bürger, Chef, Mitarbeiter) kann gefragt werden, was sie gerade tut und wie es ihr geht.
Der Knoten, auf dem die Person lebt, stellt aus ihrem echten Zustand eine Persona zusammen (Name, Rolle,
Tätigkeit, Fakten). Ein lokales Sprachmodell (Ollama, nur Intranet) antwortet in Ich-Form und darf
nur diese Fakten benutzen. Ohne Modell oder bei einem Fehler antworten feste Regeln aus denselben
Fakten, so bleibt die Chatbox immer benutzbar.
"""

from __future__ import annotations

import logging
import random
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol

from virtualcompany.common.console import llm_label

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


# --- Namen, Berufe, Straßen: Stadt-Persönlichkeiten (nur Texte und Daten) ---------------------------------------------
FIRST_NAMES: tuple[str, ...] = (
    "Anna", "Ben", "Clara", "David", "Elif", "Felix", "Greta", "Hannes", "Ida", "Jonas",
    "Katja", "Lukas", "Mia", "Nils", "Olga", "Paul", "Rana", "Sven", "Tina", "Uwe",
    "Vera", "Willi", "Xenia", "Yusuf", "Zoe", "Emil", "Lena", "Max", "Nora", "Otto",
    "Agnes", "Albert", "Alma", "Anton", "Berta", "Bruno", "Carla", "Dieter", "Dora", "Edith",
    "Erika", "Ernst", "Fatma", "Frieda", "Fritz", "Gerda", "Gustav", "Hanna", "Heiko", "Helga",
    "Henrik", "Ines", "Ingrid", "Jakob", "Jana", "Jens", "Johanna", "Jürgen", "Karl", "Karin",
    "Klaus", "Kemal", "Lars", "Laura", "Leon", "Lotte", "Ludwig", "Magda", "Marie", "Markus",
    "Martha", "Mehmet", "Merle", "Mona", "Nadine", "Niklas", "Nina", "Oskar", "Petra", "Pia",
    "Rainer", "Rosa", "Rudi", "Sabine", "Sara", "Silke", "Sonja", "Stefan", "Svenja", "Theo",
    "Thea", "Tilda", "Tobias", "Ulla", "Ursula", "Valentin", "Viktor", "Waltraud", "Werner", "Yvonne",
    "Zeynep", "Amir", "Bianca", "Cem", "Dana", "Elsa", "Finn", "Gisela", "Hugo", "Isa",
    "Jule", "Kai", "Lilly", "Malte", "Nele", "Omar", "Pauline", "Quirin", "Romy", "Silas",
)
LAST_NAMES: tuple[str, ...] = (
    "Berger", "Dietrich", "Engel", "Fischer", "Graf", "Hoffmann", "Jung", "Keller", "Lang",
    "Maier", "Neumann", "Ostermann", "Peters", "Richter", "Schmid", "Thomas", "Vogel", "Weber",
    "Albrecht", "Bauer", "Becker", "Brandt", "Busch", "Conrad", "Decker", "Ebert", "Frank", "Franke",
    "Friedrich", "Fuchs", "Gärtner", "Günther", "Haas", "Hahn", "Hartmann", "Heinrich", "Herrmann", "Hofmann",
    "Horn", "Huber", "Jäger", "Kaiser", "Kern", "Klein", "Köhler", "König", "Krause", "Krämer",
    "Kraus", "Kuhn", "Lehmann", "Lorenz", "Ludwig", "Mayer", "Martin", "Möller", "Müller", "Nagel",
    "Otto", "Pohl", "Roth", "Sauer", "Schäfer", "Schmidt", "Schneider", "Scholz", "Schubert", "Schulz",
    "Schwarz", "Seidel", "Simon", "Sommer", "Stein", "Vogt", "Voigt", "Wagner", "Walter", "Winkler",
    "Winter", "Wolf", "Ziegler", "Zimmermann", "Arnold", "Beck", "Böhm", "Dörr", "Eberle", "Falk",
    "Geiger", "Hesse", "Kunz", "Lindner", "Mohr", "Pfeiffer", "Reuter", "Rieger", "Sander", "Stahl",
    "Teichmann", "Ullrich", "Vetter", "Wendt", "Yilmaz", "Kaya", "Demir", "Nowak", "Kowalski", "Petrov",
)
# Zusätzliche Familiennamen nach Stadt-Charakter (Tags der Stadt, z. B. tags = ["hafen"] in der [[city]]-Tabelle)
REGIONAL_LAST_NAMES: dict[str, tuple[str, ...]] = {
    "hafen": ("Jansen", "Hinrichs", "Petersen", "Lührs", "Meeuw", "Steenbock", "Wriedt", "Tiedemann", "Matthiesen",
              "Brandenburg", "Kapitän", "Lotsen", "Ahrens", "Detlefsen", "Harms", "Ocker", "Rickmers", "Sielemann"),
    "berg": ("Steiger", "Bergmann", "Knappe", "Erzberger", "Stollenwerk", "Hauer", "Schachtner", "Zechmeister",
             "Silberschmidt", "Kupfer", "Glückauf", "Hammerle", "Felsner", "Gruber", "Ebner", "Steinmetz", "Haldenwang"),
    "land": ("Ackermann", "Feldmann", "Bauer", "Meier", "Hofmeister", "Wiesner", "Dorfner", "Kuhlmann", "Schäferhoff",
             "Birkholz", "Erntner", "Müllerjahn", "Brinkmann", "Heuer", "Pflüger", "Scheuer", "Wagenknecht"),
    "hauptstadt": ("von Hohenburg", "Kaufmann", "Palm", "Rathgeber", "Staatsmann", "Gerlach", "Reichert", "Salzmann",
                   "Bürgermeister", "Residenz", "Hofrat", "Siegel", "Lindenau", "Forstmeier", "Marquardt"),
}

# Berufe nach Produkt der Firma (der erste passende Treffer bei den Rezepten der Firma zählt)
OCCUPATIONS: dict[str, tuple[str, ...]] = {
    "getreide": ("Landwirt", "Ackerbäuerin", "Erntehelfer", "Maschinist im Feld"),
    "kartoffeln": ("Kartoffelbauer", "Landwirtin", "Erntehelfer"),
    "raps": ("Landwirt", "Ackerbäuerin", "Ölsaatenbauer"),
    "baumwolle": ("Landwirtin", "Erntehelfer"),
    "mehl": ("Müller", "Müllerin", "Mühlenarbeiter", "Silowart"),
    "speiseoel": ("Ölmüller", "Pressenführerin"),
    "brot": ("Bäcker", "Bäckerin", "Konditorin", "Backstubenhelfer", "Bäckergeselle"),
    "kuchen": ("Konditor", "Konditorin"),
    "fleisch": ("Metzger", "Metzgerin", "Fleischer", "Schlachter", "Wurstmacherin"),
    "wurst": ("Metzger", "Wurstmacherin", "Fleischereifachverkäufer"),
    "schlachtvieh": ("Viehwirt", "Mastbauer", "Landwirtin"),
    "futtermittel": ("Futtermischer", "Landwirtin"),
    "pommes": ("Imbissbetreiber", "Frittenköchin", "Aushilfe im Imbiss", "Gastwirtin"),
    "strom": ("Elektriker", "Kraftwerker", "Netzmeisterin", "Schaltwartin", "Zählerableser"),
    "holz": ("Forstwirt", "Holzfäller", "Försterin", "Sägewerker"),
    "brennholz": ("Holzhacker", "Brennholzhändlerin", "Forstwirt"),
    "garn": ("Spinnerin", "Textilmaschinenführer", "Garnfärber"),
    "stoff": ("Weberin", "Weber", "Textiltechnikerin"),
    "tshirt": ("Näherin", "Schneider", "Schneiderin", "Textilverkäufer"),
    "kleidung": ("Schneiderin", "Schneider", "Näherin"),
    "salz": ("Salzsieder", "Bergmann"),
    "ton": ("Tongräber", "Bergmann"),
    "ziegel": ("Ziegelbrenner", "Maurerhelfer", "Bergmann"),
    "eisenerz": ("Bergmann", "Steiger", "Hauer"),
    "kohle": ("Kumpel", "Bergmann", "Steiger"),
    "stahl": ("Schmelzer", "Schlosser", "Hüttenarbeiter"),
    "besteck": ("Schlosser", "Metallbauerin", "Schleifer", "Werkzeugmacher"),
    "kinokarte": ("Filmvorführer", "Kinokassiererin", "Platzanweiserin", "Popcornverkäufer"),
    "zeitung": ("Drucker", "Setzerin", "Redakteur", "Zeitungsbotin"),
    "papier": ("Papiermacher", "Papiertechnikerin", "Drucker"),
    "zellstoff": ("Zellstoffkocher", "Papiermacher"),
    "erdoel": ("Bohrmeister", "Raffineriearbeiter"),
    "chemikalien": ("Chemikant", "Laborantin", "Chemielaborant"),
    "druckfarbe": ("Farbmischerin", "Chemikant"),
}
DEFAULT_OCCUPATIONS = ("Arbeiter", "Angestellte", "Facharbeiter", "Lagerist", "Sachbearbeiterin")

HOBBIES: tuple[str, ...] = (
    "Angeln", "Gärtnern", "Schach", "Lesen", "Skat spielen", "Fußball", "Radfahren", "Stricken", "Kochen",
    "Chorsingen", "Wandern", "Briefmarken sammeln", "Basteln", "Tauben züchten", "Radio hören", "Tanzen",
    "Spazierengehen", "Kegeln", "Malen", "Brettspiele", "Backen", "Mundharmonika spielen", "Schwimmen", "Fotografieren",
    "Vogelbeobachtung", "Schrebergarten", "Heimwerken", "Kartenspiele", "Kreuzworträtsel", "Pilze sammeln",
)

# Straßen und Viertel nach Stadt-Charakter (tags der Stadt); "generic" gilt, wenn nichts passt
STREETS: dict[str, tuple[str, ...]] = {
    "hauptstadt": ("Kaiserallee", "Rathausplatz", "Goldschmiedegasse", "Residenzstraße", "Marktstraße", "Königsbrücke",
                   "Gartenstraße", "Am Stadtpark", "Schlossberg", "Lindenstraße", "Theaterplatz", "Bankgasse"),
    "hafen": ("Hafenstraße", "Fischerweg", "Speicherstraße", "Leuchtturmweg", "Am Fährhaus", "Werftstraße", "Möwenweg",
              "Salzgasse", "Deichstraße", "Kaianlage", "Segelmacherweg", "Zollstraße"),
    "berg": ("Knappenweg", "Stollenstraße", "Am Förderturm", "Erzgasse", "Schachtstraße", "Bergstraße", "Glückaufweg",
             "Haldenweg", "Silbergasse", "Steigerweg", "Hüttenstraße", "Zechenallee"),
    "land": ("Dorfstraße", "Birkenweg", "Am Anger", "Kirchgasse", "Feldweg", "Mühlenweg", "Zum Hof", "Wiesenstraße",
             "Lindenallee", "Scheunenweg", "Am Dorfteich", "Backhausgasse"),
    "generic": ("Hauptstraße", "Bahnhofstraße", "Schulstraße", "Gartenweg", "Lindenstraße", "Ringstraße", "Waldweg",
                "Am Markt", "Kirchplatz", "Bergstraße", "Mühlgasse", "Rosenweg"),
}
QUARTERS: dict[str, tuple[str, ...]] = {
    "hauptstadt": ("Altstadt", "Regierungsviertel", "Gründerzeitviertel", "Südstadt", "Kunstquartier"),
    "hafen": ("Hafenviertel", "Speicherstadt", "Fischerhude", "Werftquartier", "Neustadt am Wasser"),
    "berg": ("Zechensiedlung", "Oberstadt", "Am Pass", "Knappenviertel", "Haldenblick"),
    "land": ("Dorfkern", "Oberdorf", "Unterdorf", "Hofsiedlung", "Birkenhain"),
    "generic": ("Zentrum", "Nordstadt", "Südviertel", "Neubaugebiet", "Altstadt"),
}


def city_character(tags: Iterable[str] | None) -> str:
    """Welcher Charakter gilt (erster bekannter Tag, sonst „generic“)."""
    for t in tags or ():
        if t in STREETS:
            return t
    return "generic"


def pick_last_name(rng: random.Random, tags: Iterable[str] | None = None) -> str:
    """Familienname; Städte mit Charakter mischen regionale Namen unter (immer genau ein Zug am Zufallsgenerator)."""
    return rng.choice(LAST_NAMES + REGIONAL_LAST_NAMES.get(city_character(tags), ()) * 3)


def home_of(city_id: str, citizen_id: int, tags: Iterable[str] | None = None) -> tuple[str, str]:
    """(Straße mit Hausnummer, Viertel) einer Person: stabil je Stadt und Nummer."""
    char = city_character(tags)
    r = random.Random(f"wohnen:{city_id}:{citizen_id}")
    return f"{r.choice(STREETS[char])} {r.randint(1, 60)}", r.choice(QUARTERS[char])


def hobby_of(city_id: str, citizen_id: int) -> str:
    return random.Random(f"hobby:{city_id}:{citizen_id}").choice(HOBBIES)


def occupation_of(city_id: str, citizen_id: int, products: Iterable[str]) -> str:
    """Berufsbezeichnung nach dem, was die Firma herstellt (stabil je Person)."""
    r = random.Random(f"beruf:{city_id}:{citizen_id}")
    for p in products:
        if p in OCCUPATIONS:
            return r.choice(OCCUPATIONS[p])
    return r.choice(DEFAULT_OCCUPATIONS)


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
    "wohnen": ("wohn", "straße", "strasse", "viertel", "adresse", "zuhause", "zu hause", "nachbarschaft"),
    "hobby": ("hobby", "hobbys", "freizeitbeschäftigung", "feierabend", "wochenende"),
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
            with llm_label(f"{p.agent} · Gespräch"):
                text = clean(llm.chat(llm_prompt(p, question, history, clock), json_mode=False))
            if text:
                return text, "modell"
        except Exception as e:  # LLMError, Zeitüberschreitung ...
            log.warning("Sprachmodell antwortet nicht (%s) – Regel-Antwort für %s", e, p.agent)
    return rule_answer(p, question), "regeln"
