"""Ereignis-Katalog der Zentralfirmen (nur Inhalte, keine Geldflusslogik).

Jedes Ereignis hat eine Zentralfirma als Absender (Tageshau, Antenne Lindenfeld, O³, Bummelbahn,
Versicherung ...), deutsche Textvorlagen, Dauer, Gewicht, eine Reichweite und Wirkungen:

- `scope`:  "global" (überall) oder "city" (regional: nur in einer Stadt; die Auswahl der Stadt
            richtet sich nach `tags` der Stadt, z. B. "hafen", "berg", "land", "hauptstadt")
- `seasons`/`months`: Gewichtung nach Jahreszeit (winter, fruehling, sommer, herbst) bzw. Monat
- Wirkungen (params): `factor` (Nachfrage aller Güter), `factors` ({gut: faktor}), `needs`
  ({bedürfnis: faktor}, wirkt auf alle Güter dieser Branche), `mood` (Stimmung +/-),
  `payout` (Cent, die die Firma an die Haushalte zahlt, begrenzt auf ihren Kontostand)

Textvorlagen dürfen {firma} (Name der Absender-Zentralfirma) und {stadt} enthalten.
Neue Ereignisse: einfach unten in `_SPECS` eintragen (Anleitung: docs/12-zentralfirmen.md).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

SEASONS = ("winter", "fruehling", "sommer", "herbst")
OFF_SEASON_MONTH = 0.1        # Gewicht außerhalb der Monate eines Monats-Ereignisses
MONTH_BOOST = 4.0             # Gewicht innerhalb
TAG_MATCH = 3.0               # Stadt mit passendem Charakter wird dreimal so oft getroffen
TAG_MISS = 0.4                # Stadt ohne passenden Charakter bei Ereignissen, die einen Charakter verlangen


def season_of(when: datetime | None) -> str | None:
    if when is None:
        return None
    return ("winter" if when.month in (12, 1, 2) else "fruehling" if when.month in (3, 4, 5)
            else "sommer" if when.month in (6, 7, 8) else "herbst")


@dataclass(frozen=True)
class EventSpec:
    kind: str
    firm: str                                   # Zentralfirma-ID (Absender)
    title: str                                  # Vorlage
    texts: tuple[str, ...]                      # Textvorlagen (eine wird zufällig gewählt)
    duration: int                               # Ticks (Weltstunden)
    weight: float
    scope: str = "global"                       # "global" | "city"
    tags: tuple[str, ...] = ()                  # bevorzugte Stadt-Charaktere (nur scope "city")
    seasons: dict[str, float] = field(default_factory=dict)
    months: tuple[int, ...] = ()
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def regional(self) -> bool:
        return self.scope == "city"

    def season_weight(self, when: datetime | None) -> float:
        if when is None:
            return 1.0
        w = 1.0
        if self.seasons:
            w *= float(self.seasons.get(season_of(when) or "", 1.0))
        if self.months:
            w *= MONTH_BOOST if when.month in self.months else OFF_SEASON_MONTH
        return w


def _e(kind: str, firm: str, title: str, texts: tuple[str, ...], duration: int, weight: float, *,
       scope: str = "global", tags: tuple[str, ...] = (), seasons: dict[str, float] | None = None,
       months: tuple[int, ...] = (), **params: Any) -> EventSpec:
    return EventSpec(kind, firm, title, texts, duration, weight, scope, tags, seasons or {}, months, params)


_SPECS: tuple[EventSpec, ...] = (
    # --- Tageshau: Nachrichten, Wetter, Streiks -------------------------------------------------------
    _e("eilmeldung_gut", "tageshau", "Eilmeldung: Gute Nachricht",
       ("{firma} meldet Erfreuliches, die Stimmung steigt.",
        "{firma}-Eilmeldung: Die Wirtschaft wächst stärker als erwartet.",
        "{firma} berichtet über sinkende Preise und steigende Löhne."), 12, 3, factor=1.05, mood=8),
    _e("eilmeldung_schlecht", "tageshau", "Eilmeldung: Schlechte Nachricht",
       ("{firma} meldet Beunruhigendes.",
        "{firma}: Experten warnen vor schweren Zeiten.",
        "{firma}-Eilmeldung: Unruhe an den Märkten, viele halten ihr Geld zusammen."), 12, 3,
       factor=0.92, mood=-10),
    _e("stromausfall", "tageshau", "Stromausfall",
       ("{firma}: Großflächiger Stromausfall, viele Läden bleiben zu.",
        "{firma} meldet einen Stromausfall im ganzen Land, Kerzen sind ausverkauft."), 6, 2,
       factor=0.6, mood=-12),
    _e("streik", "tageshau", "Streik",
       ("{firma}: Streik legt Betriebe lahm, die Kauflaune sinkt.",
        "{firma} berichtet von Warnstreiks in mehreren Branchen."), 24, 2, factor=0.8, mood=-8),
    _e("hitzewelle", "tageshau", "Hitzewelle",
       ("{firma}: Die Hitzewelle hält an, Ventilatoren laufen auf Hochtouren.",
        "{firma} warnt vor Rekordtemperaturen, alle suchen Schatten und kühle Getränke."), 36, 2,
       seasons={"sommer": 3, "fruehling": 0.3, "herbst": 0.3, "winter": 0.02},
       factor=0.97, needs={"energie": 1.25, "kleidung": 0.9}, mood=-4),
    _e("kaeltewelle_winter", "tageshau", "Kältewelle",
       ("{firma}: Eiseskälte im ganzen Land, die Heizungen laufen heiß.",
        "{firma} meldet Dauerfrost, Brennholz und Strom werden knapp."), 48, 2,
       seasons={"winter": 3, "herbst": 0.5, "fruehling": 0.3, "sommer": 0.02},
       needs={"energie": 1.5, "waerme": 2.0, "kleidung": 1.3}, mood=-4),
    _e("hamsterkaeufe", "tageshau", "Hamsterkäufe",
       ("{firma}: Die Regale leeren sich, alle kaufen auf Vorrat.",
        "{firma} zeigt leere Nudelregale, die Leute hamstern wie verrückt."), 12, 1,
       needs={"hunger": 1.25, "energie": 1.1}, mood=-5),
    _e("wurstskandal", "tageshau", "Wurstskandal",
       ("{firma} deckt einen Wurstskandal auf, niemand mag mehr Wurst.",
        "{firma}: Zweifelhafte Zutaten in der Wurst, der Absatz bricht ein."), 24, 1,
       needs={"genuss": 0.4, "imbiss": 0.8}, factor=0.98, mood=-4),
    _e("energiepreisschock", "tageshau", "Energiepreisschock",
       ("{firma}: Die Energiepreise ziehen kräftig an, alle sprechen über die Stromrechnung.",
        "{firma} meldet knappe Kohle und Erdöl, Strom und Wärme werden teurer."), 24, 1,
       needs={"energie": 1.35, "waerme": 1.3}, mood=-5),
    _e("grippewelle", "tageshau", "Grippewelle in {stadt}",
       ("{firma}: In {stadt} grassiert die Grippe, die Praxen sind voll.",
        "{firma} meldet viele Krankmeldungen in {stadt}, die Leute bleiben zu Hause."), 36, 2,
       scope="city", seasons={"winter": 3, "herbst": 1.5, "fruehling": 0.6, "sommer": 0.1},
       factor=0.88, needs={"freizeit": 0.6}, mood=-8),
    _e("unwetter", "tageshau", "Unwetter über {stadt}",
       ("{firma}: Ein schweres Unwetter zieht über {stadt}, die Straßen sind leer.",
        "{firma} warnt vor Sturm und Starkregen in {stadt}."), 12, 2, scope="city",
       seasons={"sommer": 2, "herbst": 1.5, "winter": 0.7, "fruehling": 1}, factor=0.8, mood=-6),
    _e("stromausfall_stadt", "tageshau", "Stromausfall in {stadt}",
       ("{firma}: In {stadt} ist der Strom ausgefallen, im Viertel herrscht Dunkelheit.",
        "{firma} meldet einen Netzausfall in {stadt}, Geschäfte und Kinos bleiben geschlossen."), 6, 2,
       scope="city", factor=0.5, mood=-10),
    _e("sturmflut", "tageshau", "Sturmflut in {stadt}",
       ("{firma}: Die Sturmflut drückt gegen die Deiche von {stadt}, der Hafen ist gesperrt.",
        "{firma} meldet schwere See vor {stadt}, die Fähren liegen fest."), 18, 2, scope="city",
       tags=("hafen",), seasons={"herbst": 2, "winter": 2, "fruehling": 0.7, "sommer": 0.2},
       factor=0.7, mood=-9),
    _e("lawine", "tageshau", "Lawinenwarnung in {stadt}",
       ("{firma}: Über {stadt} droht eine Lawine, die Passstraße ist gesperrt.",
        "{firma} meldet Schneemassen über {stadt}, das Bergwerk ruht."), 24, 1, scope="city",
       tags=("berg",), seasons={"winter": 3, "fruehling": 1.2, "herbst": 0.4, "sommer": 0.02},
       factor=0.6, mood=-10),
    _e("derby", "tageshau", "Stadtderby in {stadt}",
       ("{firma} überträgt das Stadtderby aus {stadt}, ganz {stadt} fiebert mit.",
        "{firma}: Heute Abend Derby in {stadt}, die Imbisse bereiten sich vor."), 8, 2, scope="city",
       needs={"imbiss": 1.4, "information": 1.4, "freizeit": 1.2}, mood=5),
    _e("kinopremiere", "tageshau", "Blockbuster-Premiere in {stadt}",
       ("{firma} berichtet von der großen Premiere in {stadt}, die Kinokassen glühen.",
        "{firma}: Der neue Film läuft in {stadt} an, Schlangen vor dem Kino."), 12, 2, scope="city",
       tags=("hauptstadt",), needs={"freizeit": 1.8}, mood=5),
    _e("zirkus", "tageshau", "Zirkus in {stadt}",
       ("{firma}: Der Zirkus schlägt sein Zelt in {stadt} auf, Groß und Klein freuen sich.",
        "{firma} kündigt Artisten und Clowns in {stadt} an."), 24, 1, scope="city",
       seasons={"sommer": 2, "fruehling": 1.3, "herbst": 0.8, "winter": 0.3}, needs={"freizeit": 1.5}, mood=5),
    # --- O³: Internet und Telefon ---------------------------------------------------------------------
    _e("internet_down", "o3", "Internet down bei O³",
       ("{firma}: Das Netz ist gestört, Kunden bekommen eine Gutschrift.",
        "{firma} entschuldigt sich für den Netzausfall und schreibt allen etwas gut."), 8, 3,
       factor=0.85, mood=-6, payout=10_000),
    _e("o3_hackerangriff", "o3", "Hackerangriff auf O³",
       ("{firma} wurde gehackt, Telefon und Internet sind im ganzen Land gestört.",
        "{firma}: Cyberangriff auf das Netz, Kunden sollen Passwörter ändern."), 12, 1,
       factor=0.9, needs={"freizeit": 0.8}, mood=-7),
    _e("o3_gratis", "o3", "O³-Gratiswochenende",
       ("{firma} schenkt allen ein Wochenende Gratis-Streaming, die Kinos bleiben leerer.",
        "{firma}: Gratis-Internet am Wochenende, alle bleiben auf dem Sofa."), 24, 2,
       needs={"freizeit": 0.8}, mood=4),
    _e("glasfaser", "o3", "Glasfaser für {stadt}",
       ("{firma} baut Glasfaser in {stadt}, überall wird gebuddelt, die Vorfreude ist groß.",
        "{firma}: Schnelles Internet kommt nach {stadt}, die Techniker sind unterwegs."), 24, 1,
       scope="city", factor=1.03, mood=3),
    # --- Deutsche Rost ----------------------------------------------------------------------------------
    _e("postverzug", "rost", "Paketstau bei der Deutschen Rost",
       ("{firma}: Pakete kommen verspätet an.",
        "{firma} kämpft mit einem Paketstau, Sendungen liegen tagelang."), 12, 2, factor=0.95, mood=-3),
    _e("paketflut", "rost", "Weihnachtspost bei der Deutschen Rost",
       ("{firma}: Die Weihnachtspost sorgt für Rekordmengen, überall klingeln Paketboten.",
        "{firma} stellt Aushilfen ein, der Paketberg wächst."), 24, 2, months=(11, 12),
       factor=1.08, mood=3),
    _e("paketzentrum", "rost", "Neues Paketzentrum in {stadt}",
       ("{firma} eröffnet ein Paketzentrum in {stadt}, das schafft Arbeitsplätze.",
        "{firma}: In {stadt} entsteht ein neues Verteilzentrum, die Nachbarn sind gespannt."), 24, 1,
       scope="city", factor=1.04, mood=3),
    # --- Harz-IV-Bank -----------------------------------------------------------------------------------
    _e("buergergeld_erhoehung", "harzbank", "Bürgergeld wird angehoben",
       ("{firma} erhöht die Grundsicherung, wer wenig hat, kann mehr kaufen.",
        "{firma}: Das Bürgergeld steigt, die Läden freuen sich."), 36, 1, factor=1.03, mood=3),
    # --- Antenne Lindenfeld: Radio und Feste ----------------------------------------------------------
    _e("radio_hit", "antenne", "Antenne Lindenfeld: Hit des Jahres",
       ("{firma}: Ganz Lindenfeld singt mit, gute Laune.",
        "{firma} spielt den Hit des Jahres rauf und runter, die Leute summen auf der Straße."), 12, 2,
       factor=1.1, needs={"freizeit": 1.2}, mood=6),
    _e("spendenmarathon", "antenne", "Spendenmarathon",
       ("{firma} sammelt beim Spendenmarathon für die Tafel, alle spenden und helfen.",
        "{firma}: 24 Stunden Radio für den guten Zweck, die Hörer sind spendabel."), 24, 1, mood=5),
    _e("volksfest", "antenne", "Volksfest in {stadt}",
       ("{firma} sendet live vom Volksfest in {stadt}, Karussell, Bratwurst und Musik.",
        "{firma}: In {stadt} ist Volksfest, die Gassen sind voll."), 24, 2, scope="city",
       seasons={"sommer": 3, "fruehling": 1.5, "herbst": 1.2, "winter": 0.1},
       needs={"freizeit": 1.5, "imbiss": 1.4, "genuss": 1.3}, mood=8),
    _e("erntedank", "antenne", "Erntedankfest in {stadt}",
       ("{firma} berichtet vom Erntedankfest in {stadt}, Körbe voller Obst und Brot.",
        "{firma}: {stadt} feiert die Ernte mit Umzug und Dorfmusik."), 24, 2, scope="city",
       tags=("land",), seasons={"herbst": 4, "sommer": 0.5, "winter": 0.05, "fruehling": 0.05},
       needs={"hunger": 1.15, "genuss": 1.3}, mood=6),
    _e("knappenfest", "antenne", "Knappenfest in {stadt}",
       ("{firma} überträgt das Knappenfest aus {stadt}, die Bergleute marschieren in Uniform.",
        "{firma}: Der Bergmannstag in {stadt} bringt Fackelzug, Blasmusik und Bier."), 24, 1,
       scope="city", tags=("berg",), needs={"freizeit": 1.4, "genuss": 1.5, "imbiss": 1.3}, mood=6),
    _e("sommerfestival", "antenne", "Sommerfestival in {stadt}",
       ("{firma} lädt zum Sommerfestival nach {stadt}, tausende tanzen auf dem Marktplatz.",
        "{firma}: Das Festival in {stadt} ist ausverkauft, die Stimmung kocht."), 24, 2, scope="city",
       tags=("hauptstadt", "hafen"), seasons={"sommer": 4, "fruehling": 0.6, "herbst": 0.3, "winter": 0.02},
       needs={"freizeit": 1.6, "imbiss": 1.3}, mood=8),
    _e("osterwoche", "antenne", "Ostermarkt",
       ("{firma} wünscht frohe Ostern, auf den Märkten gibt es Eier, Kuchen und Lämmer.",
        "{firma}: Die Osterwoche beginnt, Backstuben und Märkte haben alle Hände voll zu tun."), 24, 2,
       months=(3, 4), needs={"hunger": 1.1, "imbiss": 1.2, "genuss": 1.3}, mood=5),
    # --- Deutsche Bummelbahn ----------------------------------------------------------------------------
    _e("bahnausfall", "bahn", "Bahnausfall",
       ("{firma}: Die Bummelbahn fährt heute nicht (oder sehr langsam).",
        "{firma} meldet Zugausfälle wegen Personalmangel, Pendler stehen am Bahnsteig."), 10, 3,
       factor=0.9, mood=-5),
    _e("bahnstreik", "bahn", "Bahnstreik",
       ("{firma}: Streik bei der Bummelbahn, kein Zug rollt, alle lesen die Zeitung.",
        "{firma} steht still, die Lokführer streiken."), 24, 1,
       factor=0.9, needs={"information": 1.3}, mood=-6),
    _e("bahn_fahrplan", "bahn", "Neuer Fahrplan der Bummelbahn",
       ("{firma} fährt nach neuem Fahrplan, ausnahmsweise sogar pünktlich.",
        "{firma}: Mehr Verbindungen und Anschlüsse, Pendler atmen auf."), 12, 2, factor=1.03, mood=3),
    _e("bahnhofsumbau", "bahn", "Baustelle am Bahnhof {stadt}",
       ("{firma} baut den Bahnhof von {stadt} um, der Weg zur Arbeit wird länger.",
        "{firma}: Umleitung und Lärm am Bahnhof {stadt}, die Händler klagen."), 24, 2, scope="city",
       factor=0.93, mood=-4),
    # --- Versicherung Sicher-ist-Sicher -----------------------------------------------------------------
    _e("versicherungsfall", "sicher", "Versicherungsfall",
       ("{firma}: Ein Schaden wird reguliert.",
        "{firma} zahlt einen Großschaden aus, die Betroffenen sind erleichtert."), 6, 3,
       factor=1.0, mood=2, payout=50_000),
    _e("versicherung_bonus", "sicher", "Beitragsrückerstattung",
       ("{firma} erstattet Beiträge zurück, ein kleines Plus fürs Haushaltsgeld.",
        "{firma}: Gutes Jahr, die Kunden bekommen Geld zurück."), 12, 1,
       factor=1.05, mood=4, payout=30_000),
    _e("hagelschaden", "sicher", "Hagelschaden in {stadt}",
       ("{firma} reguliert Hagelschäden in {stadt}, Dächer und Autos sind zerbeult.",
        "{firma}: Nach dem Hagel in {stadt} kommen die Gutachter, die Beulen sind zahlreich."), 12, 2,
       scope="city", tags=("land",), seasons={"sommer": 3, "fruehling": 1.5, "herbst": 0.5, "winter": 0.05},
       factor=0.95, mood=-3, payout=60_000),
    _e("hochwasser", "sicher", "Hochwasser in {stadt}",
       ("{firma} zahlt nach dem Hochwasser in {stadt} Soforthilfe, Keller stehen unter Wasser.",
        "{firma}: Der Fluss in {stadt} ist über die Ufer getreten, die Versicherung hilft."), 24, 1,
       scope="city", tags=("hafen", "land"), seasons={"fruehling": 3, "winter": 1.5, "herbst": 1, "sommer": 0.5},
       factor=0.85, mood=-6, payout=80_000),
    # --- Finanzamt Steuer-Schlau ------------------------------------------------------------------------
    _e("steuerpruefung", "finanzamt", "Steuer-Schlau prüft",
       ("{firma}: Betriebsprüfung, die Firmen halten Geld zurück.",
        "{firma} schickt Prüfer in die Betriebe, die Buchhalter schwitzen."), 24, 1, factor=0.95, mood=-3),
    _e("steuerreform", "finanzamt", "Steuerreform",
       ("{firma} senkt die Steuern, die Bürger haben mehr in der Tasche.",
        "{firma}: Die Steuerreform tritt in Kraft, alle rechnen nach."), 36, 1, factor=1.08, mood=5),
    _e("steuernachzahlung", "finanzamt", "Steuernachzahlung",
       ("{firma} schickt Nachzahlungsbescheide, der Konsum sinkt.",
        "{firma}: Viele müssen nachzahlen, die Laune ist im Keller."), 24, 1, factor=0.93, mood=-4),
    # --- Gericht Recht & Ordnung ------------------------------------------------------------------------
    _e("grossprozess", "gericht", "Großprozess",
       ("{firma} verhandelt einen Streit, die Stadt redet darüber.",
        "{firma}: Ein spektakulärer Prozess beginnt, die Zeitungen sind voll davon."), 12, 1,
       factor=1.0, needs={"information": 1.3}, mood=-2),
    _e("verbraucherurteil", "gericht", "Verbraucherschutz-Urteil",
       ("{firma} stärkt die Rechte der Käufer, das Vertrauen wächst.",
        "{firma}: Ein Urteil gegen Abzocke macht Mut."), 12, 1, factor=1.02, mood=2),
    _e("kartellverfahren", "gericht", "Kartellverfahren gegen die Großbäcker",
       ("{firma} ermittelt gegen Preisabsprachen beim Brot.",
        "{firma}: Das Kartellverfahren verunsichert, wer kauft jetzt noch Brot?"), 24, 1,
       needs={"hunger": 0.95}, mood=-2),
    _e("razzia", "gericht", "Razzia in {stadt}",
       ("{firma} lässt in {stadt} Büros und Lager durchsuchen, Nachbarn tuscheln.",
        "{firma}: Razzia in {stadt}, die Polizei trägt Kisten aus einem Gewerbehof."), 12, 1,
       scope="city", factor=0.95, mood=-3),
    # --- Großmarkt Alles-Muss-Raus ----------------------------------------------------------------------
    _e("grossmarkt_aktion", "grossmarkt", "Alles-Muss-Raus-Aktion",
       ("{firma} räumt das Lager, die Leute kaufen.",
        "{firma}: Alles muss raus, Schnäppchenjäger stürmen die Hallen."), 12, 2, factor=1.25, mood=4),
    _e("weihnachtsmarkt", "grossmarkt", "Weihnachtsmarkt",
       ("{firma} lädt auf den Weihnachtsmarkt, Glühwein, Mandeln und Geschenke.",
        "{firma}: Die Weihnachtszeit beginnt, die Kassen klingeln."), 36, 2, months=(11, 12),
       factor=1.12, needs={"imbiss": 1.4, "kleidung": 1.3, "genuss": 1.4}, mood=6),
    _e("schlussverkauf", "grossmarkt", "Schlussverkauf",
       ("{firma} startet den Schlussverkauf, Kleidung zum halben Preis.",
        "{firma}: Rabattschlacht, die Umkleiden sind belagert."), 24, 2,
       seasons={"winter": 2, "sommer": 2, "fruehling": 0.3, "herbst": 0.3},
       needs={"kleidung": 1.6}, factor=1.1, mood=3),
    _e("messe", "grossmarkt", "Messe in {stadt}",
       ("{firma} richtet eine Handelsmesse in {stadt} aus, Händler und Gäste füllen die Hotels.",
        "{firma}: Die Messe in {stadt} bringt Besucher aus dem ganzen Land."), 36, 1, scope="city",
       tags=("hauptstadt",), factor=1.15, mood=3),
    _e("fischmarkt", "grossmarkt", "Fischmarkt-Wochen in {stadt}",
       ("{firma} lädt zum Fischmarkt nach {stadt}, am Hafen duftet es nach Räucherfisch.",
        "{firma}: Frische Ware am Kai von {stadt}, die Imbisse sind umlagert."), 24, 2, scope="city",
       tags=("hafen",), needs={"imbiss": 1.5, "hunger": 1.05}, mood=4),
    _e("grossmarkt_filiale", "grossmarkt", "Großmarkt-Filiale in {stadt}",
       ("{firma} eröffnet eine Filiale in {stadt}, zur Eröffnung gibt es Rabatte.",
        "{firma}: Neueröffnung in {stadt}, die Parkplätze reichen nicht."), 24, 1, scope="city",
       factor=1.2, mood=4),
)

SPECS: dict[str, EventSpec] = {s.kind: s for s in _SPECS}
assert len(SPECS) == len(_SPECS), "doppelte Ereignis-ID"


def render(spec: EventSpec, firm_name: str, city_name: str | None = None, rng: random.Random | None = None
           ) -> tuple[str, str]:
    """Titel und Text aus den Vorlagen (ohne Stadt wird {stadt} neutral ersetzt)."""
    rng = rng or random.Random(0)
    stadt = city_name or "der Stadt"
    values = {"firma": firm_name, "stadt": stadt}
    return spec.title.format(**values), rng.choice(spec.texts).format(**values)


def legacy_table(firm_names: dict[str, str]) -> dict[str, tuple[str, str, str, int, int, dict[str, Any]]]:
    """Die Tabelle in der alten Form kind -> (Firma, Titel, Beschreibung, Dauer, Gewicht, Parameter)."""
    out = {}
    for s in _SPECS:
        title, text = render(s, firm_names.get(s.firm, s.firm))
        out[s.kind] = (s.firm, title, text, s.duration, s.weight,
                       {**s.params, "scope": "regional" if s.regional else "global"})
    return out


@dataclass
class Pick:
    spec: EventSpec
    city: str | None = None
    title: str = ""
    text: str = ""

    @property
    def kind(self) -> str:
        return self.spec.kind

    def params(self) -> dict[str, Any]:
        p: dict[str, Any] = {"title": self.title, "text": self.text, "source": self.spec.firm}
        if self.city:
            p["city"] = self.city
        return p


def city_weights(spec: EventSpec, cities: list[str], tags: dict[str, tuple[str, ...]] | None) -> list[float]:
    """Gewicht je Stadt: Städte mit passendem Charakter werden bevorzugt, sonst sind alle gleich."""
    tags = tags or {}
    if not spec.tags:
        return [1.0] * len(cities)
    return [TAG_MATCH if set(spec.tags) & set(tags.get(c, ())) else TAG_MISS for c in cities]


def pick_event(rng: random.Random, when: datetime | None, cities: list[str], firm_names: dict[str, str],
               city_names: dict[str, str] | None = None, tags: dict[str, tuple[str, ...]] | None = None,
               kind: str | None = None, only_known: set[str] | None = None) -> Pick:
    """Ein Ereignis wählen: gewichtet, saisonal; regionale Ereignisse nur, wenn es Städte gibt.
    `kind` erzwingt die Art (Stadt und Text werden trotzdem gewählt)."""
    city_names = city_names or {}
    if kind is not None:
        spec = SPECS[kind]
    else:
        pool = [s for s in _SPECS if (cities or not s.regional) and (only_known is None or s.kind in only_known)]
        spec = rng.choices(pool, weights=[s.weight * s.season_weight(when) for s in pool])[0]
    city = None
    if spec.regional and cities:
        city = rng.choices(cities, weights=city_weights(spec, cities, tags))[0]
    title, text = render(spec, firm_names.get(spec.firm, spec.firm), city_names.get(city, city) if city else None, rng)
    return Pick(spec, city, title, text)
