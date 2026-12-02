"""Vorlagen für Gespräche: Smalltalk mit Straßen und Vierteln, Klatsch, Streitgründe (nur Texte).

Platzhalter (str.format): {a} und {b} (Namen), {stadt}, {strasse}/{viertel} (Wohnort von a),
{strasse_b}/{viertel_b} (Wohnort von b). Die Auswahl richtet sich nach Jahreszeit und
Charakter der Stadt (Tags: hauptstadt, hafen, berg, land; sonst „generic“).
Neue Vorlagen: einfach in die Listen eintragen, ein Test prüft die Platzhalter.
"""

from __future__ import annotations

# Gilt überall
SMALLTALK_ANY: tuple[str, ...] = (
    "{a} und {b} reden über das Wetter und den Alltag.",
    "{a} fragt {b}, wie der Tag war. Nettes Geplauder.",
    "{a} und {b} klagen gemeinsam über die Preise im Laden.",
    "{a} und {b} tauschen Neuigkeiten aus der Nachbarschaft aus.",
    "{a} trifft {b} in der {strasse_b} und bleibt auf ein Schwätzchen stehen.",
    "{a} und {b} sprechen über die Baustelle in der {strasse}, der Lärm nervt, aber es geht voran.",
    "{a} erzählt {b}, dass im Viertel {viertel} ein neues Café aufgemacht hat.",
    "{b} fragt {a}, ob die Müllabfuhr in der {strasse} schon dagewesen ist.",
    "{a} und {b} sind sich einig: Im Viertel {viertel} war früher mehr los.",
    "{a} und {b} stehen vor dem Bäcker Schlange und schimpfen freundlich über die Wartezeit.",
    "{a} leiht sich bei {b} eine Leiter und plaudert über den Garten.",
    "{a} und {b} sprechen darüber, wie sich {stadt} in den letzten Jahren verändert hat.",
)

# Je Jahreszeit (winter, fruehling, sommer, herbst)
SMALLTALK_SEASON: dict[str, tuple[str, ...]] = {
    "winter": (
        "{a} und {b} jammern über die Kälte, in der {strasse} ist es heute glatt wie ein Spiegel.",
        "{a} erzählt {b}, wie viel Brennholz in diesem Winter schon draufgegangen ist.",
        "{a} und {b} reden über den Schnee im Viertel {viertel}, die Kinder rodeln schon.",
    ),
    "fruehling": (
        "{a} und {b} freuen sich, dass es im Viertel {viertel} endlich wieder grünt.",
        "{a} zeigt {b} die ersten Setzlinge aus dem Garten in der {strasse}.",
        "{a} und {b} planen einen Frühjahrsputz für die {strasse}.",
    ),
    "sommer": (
        "{a} und {b} stöhnen über die Hitze, am Abend wird es in der {strasse} kaum kühler.",
        "{a} lädt {b} zum Grillen im Hof in der {strasse} ein.",
        "{a} und {b} sitzen im Viertel {viertel} auf einer Bank und genießen den Abend.",
    ),
    "herbst": (
        "{a} und {b} schimpfen über das Laub in der {strasse}, es hört nicht auf zu fallen.",
        "{a} erzählt {b}, wie gut die Ernte im Garten dieses Jahr geworden ist.",
        "{a} und {b} reden über die langen Abende und die ersten Nebelmorgen im Viertel {viertel}.",
    ),
}

# Je Charakter der Stadt
SMALLTALK_CHARACTER: dict[str, tuple[str, ...]] = {
    "hauptstadt": (
        "{a} und {b} reden über den Verkehr rund um den Rathausplatz, es ist wieder alles zugeparkt.",
        "{a} erzählt {b}, was die Politik in {stadt} schon wieder beschlossen hat.",
        "{a} und {b} schwärmen vom Theater im Viertel {viertel}, die Karten sind kaum zu bekommen.",
    ),
    "hafen": (
        "{a} und {b} schauen auf die Fähren und reden darüber, wer heute Morgen den besten Fisch am Kai hatte.",
        "{a} erzählt {b}, dass im Hafen {stadt} ein neues Schiff angelegt hat.",
        "{a} und {b} riechen den Wind aus dem Hafenviertel und sind sich einig: Morgen gibt es Regen.",
    ),
    "berg": (
        "{a} und {b} blicken zu den Bergen hinauf und reden darüber, ob es heute noch Nebel gibt.",
        "{a} erzählt {b}, dass im Stollen wieder eine neue Ader entdeckt wurde.",
        "{a} und {b} sprechen über die Schicht im Bergwerk, in {stadt} kennt jeder jemanden unter Tage.",
    ),
    "land": (
        "{a} und {b} reden über die Felder, die Ernte und ob der Regen rechtzeitig kommt.",
        "{a} fragt {b}, ob schon bekannt ist, was bei der Gemeindeversammlung beschlossen wurde.",
        "{a} und {b} stehen am Zaun in der {strasse} und tauschen Neuigkeiten aus dem ganzen Dorf aus.",
    ),
    "generic": (
        "{a} und {b} reden über die Neuigkeiten aus {stadt}.",
        "{a} erzählt {b}, was am Markt in {stadt} gerade los ist.",
    ),
}

# Klatsch und Tratsch aus dem Viertel (ohne Zahlen, ohne Namen von Firmen)
GOSSIP: tuple[str, ...] = (
    "{a} flüstert {b} zu, dass in der {strasse} schon wieder nachts Licht brennt, niemand weiß, warum.",
    "{a} hat gehört, dass im Viertel {viertel} bald ein neuer Laden aufmacht, {b} ist gespannt.",
    "{a} erzählt {b}, dass die Nachbarn in der {strasse_b} sich wohl wieder zerstritten haben.",
    "{a} und {b} rätseln, wem der große Hund gehört, der seit Tagen durch {viertel} streunt.",
    "{a} weiß von einer Hochzeit im Viertel {viertel_b}, {b} hat noch nichts davon gehört.",
    "{a} erzählt {b}, dass die Schule im Viertel {viertel} einen neuen Direktor bekommt.",
    "{a} und {b} tuscheln über das Haus in der {strasse}, das seit Monaten leer steht.",
    "{a} hat gesehen, dass vor dem Rathaus in {stadt} schon wieder Leute demonstrieren.",
    "{a} erzählt {b}, dass im Viertel {viertel} ein Fahrrad nach dem anderen verschwindet.",
    "{a} und {b} munkeln, dass die Straßenbahn bald eine neue Haltestelle in der {strasse} bekommt.",
    "{a} berichtet {b} von einem Streit auf dem Wochenmarkt, der halb {stadt} beschäftigt.",
    "{a} und {b} reden über das Gerücht, dass im Viertel {viertel} bald alle Straßenlaternen ausgetauscht werden.",
)

PRIVATE: dict[str, tuple[str, ...]] = {
    "familie": (
        "{a} und {b} sprechen beim Essen über die Familie.",
        "{a} fragt {b}, wie es den Verwandten geht.",
        "{a} und {b} planen den Sonntagsbesuch bei den Großeltern in der {strasse_b}.",
        "{a} erzählt {b} von den Schulnoten der Kinder und ist ein bisschen stolz.",
    ),
    "freund": (
        "{a} schüttet {b} das Herz aus, ein gutes Gespräch unter Freunden.",
        "{a} und {b} planen einen gemeinsamen Abend.",
        "{a} lädt {b} zum Spieleabend in die {strasse} ein.",
        "{a} und {b} erinnern sich lachend an früher im Viertel {viertel}.",
    ),
    "other": (
        "{a} erzählt {b} von den eigenen Sorgen und Plänen.",
        "{a} und {b} reden über Hobbys und Wünsche.",
        "{a} fragt {b} nach einem Rat für den Garten.",
        "{a} und {b} sprechen darüber, wohin sie im nächsten Urlaub gern fahren würden.",
    ),
}

QUARREL_REASONS: tuple[str, ...] = (
    "wegen Lärm am Abend", "wegen einer alten Geschichte", "über Geld",
    "weil einer das Wort des anderen verdreht hat",
    "wegen des Parkplatzes in der Straße", "wegen eines kaputten Gartenzauns", "wegen des Hundes des Nachbarn",
    "wegen der Mülltonnen vor der Haustür", "wegen eines nicht zurückgegebenen Werkzeugs",
    "über Politik, wie so oft", "wegen eines Gerüchts, das {b} verbreitet haben soll",
)

# Zusätzliche Gerüchttexte (Rumor.text): je Betrieb gut/schlecht, drei Stärken
RUMOR_FIRM_GOOD_ALT = ("soll fair und pünktlich zahlen", "behandelt seine Leute angeblich richtig gut",
                       "zahlt Spitzenlöhne, sagt man im ganzen Viertel")
RUMOR_FIRM_BAD_ALT = ("soll mit dem Lohn manchmal knausern", "behandelt seine Leute angeblich schlecht",
                      "soll die Löhne bald kürzen, heißt es")
RUMOR_PERSON_GOOD_ALT = ("soll immer ein offenes Ohr haben", "soll sich richtig gut um die Kleinen kümmern",
                         "gilt als der beste Chef weit und breit")
RUMOR_PERSON_BAD_ALT = ("soll ziemlich launisch sein", "soll ziemlich schlechte Laune verbreiten",
                        "soll die Leute schikanieren, wenn keiner hinsieht")
