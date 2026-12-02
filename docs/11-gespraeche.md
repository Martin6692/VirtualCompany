# Schritt 11: Gespräche untereinander

Stand 2026-12-02. Bürger reden miteinander (Zielbild siehe [Grundidee](05-grundidee.md), Abschnitt Gespräche). Code: `virtualcompany/city/social.py`, Anbindung in `city/node.py`, Tests `tests/test_social.py`.

## Prinzip

- **Alltag per Regeln und Vorlagen**, kein Sprachmodell: pro Tick fängt ein kleiner Anteil der wachen Bürger ein Gespräch an (`SocialConfig.meet_share`, höchstens `max_meetings` je Tick als Denkbudget). Nachts (23 bis 7 Uhr) wird nicht geredet.
- **Nur wichtige Gespräche per Sprachmodell** (Streit, Versöhnung, übertriebenes Gerücht, Jobtipp mit Wirkung), höchstens `llm_per_day` je Weltag. Das Modell formuliert einen Satz (Textmodus, keine Fakten erfinden); bei Fehler oder ohne Modell bleibt die Vorlage. Im Knoten läuft der Aufruf über den Denk-Läufer im Hintergrund (Art `gespraech`, siehe [Denk-Planer](07-denkplaner.md)): Die Vorlage steht sofort im Protokoll und wird ersetzt, sobald der Satz fertig ist.
- Alles ist mit Seed reproduzierbar; `to_state()`/`from_state()` sichern Protokolle, Gerüchte, Meinungen und den Zufallsstand.

## Begegnungen

| Art | Wer |
|---|---|
| nachbar | Bürger mit nahen Nummern |
| kollege | gleicher Arbeitgeber |
| familie | gleicher Nachname |
| freund | Beziehungswert >= 0,5 (wächst durch nette Gespräche) |

Themen: Smalltalk, Gerücht, Jobtipp, Privates (Familie/Freunde), Streit. Die Gewichte hängen von der Art ab; bei Beziehungswert unter -0,3 überwiegt Streit (mit kleiner Chance auf Versöhnung).

## Gerüchte

Ein Gerücht hat Gegenstand (Firma, Chef, Preis), Vorzeichen (gut/schlecht), Stärke 1 bis 3 und einen **Wahrheitsgehalt** (0 erfunden, 1 stimmt). Entstehung: eigene Erfahrung (Lohn im Betrieb weicht vom Schnitt ab, Preis weicht über 15 % vom Richtpreis ab) oder von außen (`new_rumor`, z. B. aus Ereignissen).

- **Verfälschung** beim Weitererzählen: mit 25 % stärker oder schwächer, mit 5 % ins Gegenteil; der Wahrheitsgehalt sinkt dabei.
- **Glaube**: jeder Zuhörer glaubt mit einer Stärke, die vom Vertrauen zum Erzähler abhängt; unter 0,12 winkt er ab.
- **Verblassen**: täglich mal 0,88; unter 0,12 wird es vergessen.
- **Wirkung**: die Meinung über Firma oder Chef verschiebt sich.

## Wirkung auf Stimmung und Entscheidungen

- **Stimmung**: nette Gespräche senken den Freizeitbedarf und geben einen verblassenden Stimmungsbonus (`mood_bonus`), Streit zieht ihn ins Minus.
- **Jobtipp zur Bewerbung**: Wer hört „bei X werden Leute gesucht“, bewirbt sich gezielt (`prefer` in der Bewerbermeldung; der Master vermittelt Wunschbewerber bei dieser Firma zuerst und sperrt sie für andere Firmen, solange die Wunschfirma freie Stellen und den Mindestlohn hat) und verlangt bis zu 15 % weniger Mindestlohn. Unzufriedene Beschäftigte (schlechte Meinung über Firma oder Chef) mit Tipp für eine andere Firma kündigen beim Tageswechsel (`job_changers`, geht in `T_QUIT`).
- Die Firmenliste (Name, Durchschnittslohn) kommt aus der Lohnabrechnung des Masters.

## Städteübergreifend

Ein Gerücht, das schon weitergetragen und stark genug ist, zieht mit kleiner Chance (`travel_chance`) in eine andere Stadt. Der Stadt-Knoten schickt den Nachrichtentyp **`gossip`** (`{from_city, items:[{rumor, from_name}]}`, `common/messages.py`) an den Master. `Master._forward_gossip` (`master/world.py`) prüft, dass der Absender die Stadt besitzt, und leitet an alle anderen Städte weiter (`{to_city, from_city, items}`). Die Zielstadt lässt eine zufällige Person es „aus {Stadt}“ hören (Wahrheitsgehalt mal 0,9, Glaube 0,5).

## Protokoll und Chat

Jede Person führt ein Gesprächsprotokoll (30 Einträge: Zeit, Gegenüber, Art, Thema, Text, Quelle regeln oder modell). Im Chat (`persona` des Stadt-Knotens) kommen die letzten Gespräche als Fakten dazu, und das Thema `gespraech` beantwortet „Worüber hast du zuletzt gesprochen?“ (Schlüsselwörter: gespräch, gesprochen, geredet, unterhal, erzähl, gerücht, klatsch, neuigkeit).

## Schnittstelle zum Bürger-Geist (`city/mind.py`)

Duck typing, alles optional: `person.remember(text, importance)` (jedes Gespräch wird mit Wichtigkeit 0,1 bis 0,9 gemeldet), `person.relations` (dict Id zu Wert; falls vorhanden, werden Beziehungen dort gelesen und geschrieben, sonst verwaltet `social.py` sie selbst), `person.needs`.

## Speicherstand

`CityNode.social_state()` und `restore_social()` liefern und laden den Zustand aller Städte des Knotens (JSON-fähig). Noch nicht an den 10-Minuten-Stichtag angeschlossen.
