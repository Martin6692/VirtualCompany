# Haushalte und Lebenslauf

Gebaut in `virtualcompany/city/life.py`, eingehängt in die Stadt-Engine (`city/engine.py`) und den Stadt-Knoten (`city/node.py`). Tests: `tests/test_life.py`. Das Leitbild steht in [05-grundidee.md](05-grundidee.md).

## Was passiert

Jeder Bürger der Stadt ist zugleich eine `Person` (gleiche ID) mit Geschlecht, Geburtstag, Eltern, Partner und Haushalt. Einmal je Weltag (`CityEngine.life_day`, vom Knoten am Tagesende aufgerufen) läuft:

1. **Altern und Lebensphasen:** Kind (unter 6), Schule (bis 17), Arbeitsalter (18 bis 66), Rente (ab 67). Kinder arbeiten und bewerben sich nicht. Wer in Rente geht, verliert die Stelle (Meldung `quit` an den Master) und bekommt wie Arbeitslose Geld aus der Stadtkasse.
2. **Krankheit und Tod:** Alterssterblichkeit `q(a) = mortality_base * exp(mortality_growth * a)` pro Jahr, Säuglingssterblichkeit im ersten Jahr, Krankheitsfälle (häufiger mit dem Alter) mit eigenem Sterberisiko.
3. **Erbe:** Das Taschengeld des Toten geht an den Partner, sonst an die Kinder, Eltern, Geschwister, zuletzt an die Haushaltsmitglieder (zu gleichen Teilen). War er der letzte im Haushalt, erbt man das Haushaltskonto mit. Ohne Erben und als Erbschaftssteuer (`inheritance_tax`) fließt das Geld an die Stadtkasse. Kinder ohne Erwachsene im Haushalt ziehen zu einem anderen Haushalt.
4. **Partnerschaft:** Singles ab 20 finden sich (höchstens 10 Jahre Altersunterschied, nicht verwandt). Beide Haushalte werden zusammengelegt (Konten addiert). **Trennung:** das Haushaltskonto wird halbiert, einer zieht aus, Kinder bleiben beim anderen.
5. **Kinder:** Paare mit einer Frau von 18 bis 42 (höchstens 4 Kinder). Das Kind erbt Geschick und Sparsamkeit der Eltern mit etwas Zufall und trägt den Familiennamen. Mit 20 ziehen Kinder aus (Starthilfe vom Haushaltskonto).
6. **Geld im Haushalt:** siehe unten.
7. **Umzug:** siehe unten.

## Haushaltskonto und Taschengeld (Unterbuchhaltung)

Das Ledger kennt je Stadt weiter nur das Konto `<stadt>:haushalte`. Dahinter liegt die Unterbuchhaltung der Stadt-Engine:

- **Haushaltskonto** je Haushalt (`Household.balance`) und
- **persönliches Taschengeld** je Person (`Citizen.cash`; hier landen Löhne, Arbeitslosengeld und Renten, und davon wird eingekauft).

`CityEngine.wallet_sum()` ist die Summe aus beidem und muss immer dem Ledger-Konto entsprechen (der Knoten gleicht sie jeden Tick ab). Täglich legen Erwachsene `pool_share` (30 %) ihres Taschengelds über `pocket_reserve` ins Haushaltskonto, und das Haushaltskonto füllt Taschengeld unter `topup_floor` auf (Kinder, Rentner, Arbeitslose). Alle Buchungen verschieben Geld nur zwischen diesen Konten oder zur Stadtkasse (`escheat`), also bleibt die Summe aller Konten 0. Das prüfen die Tests über Jahre mit Geburten, Toden, Trennungen und Erbe.

## Zentralbank-Sicht

Die Stadt meldet täglich (und beim ersten Abgleich) die Unterkonten mit der Nachricht `wealth` (`{city, parent_balance, rows}`). Der Master speichert sie in der Tabelle `sub_accounts` des Ledgers. `Ledger.sub_replace` lehnt eine Meldung ab, deren Summe nicht genau dem gemeldeten Saldo entspricht; `Ledger.sub_check()` prüft das nachträglich. Ledger-Funktionen: `sub_accounts`, `person_wealth`, `family_wealth`, `wealth_overview`.

| Abruf | Inhalt |
|---|---|
| `GET /api/wealth[?city=<id>&top=<n>]` | Summen, reichste Familien und Personen, je Stadt oder insgesamt |
| `GET /api/wealth/<stadt>:h<N>` | eine Familie: Haushaltskonto, Taschengeld, Gesamtvermögen, Mitglieder |
| `GET /api/wealth/<stadt>:p<N>` | eine Person |

Die künftige Zentralbank (Schritt 4 der Reihenfolge) nutzt dieselben Ledger-Funktionen.

## Umzug zwischen Städten

Ein Haushalt zieht mit Wahrscheinlichkeit `move_chance_per_year` in eine zufällige andere Stadt der Konfiguration. Ablauf (neue Nachrichtentypen `move` und `migrant` in `common/messages.py`, Routing in `World._handle_life`):

1. Die Quellstadt nimmt den Haushalt aus ihrer Engine und schickt `move` mit allen Personen (Alter, Eigenschaften, Beziehungen, Taschengeld) und dem Gesamtbetrag.
2. Der Master prüft: Quellstadt gehört dem Absender, Zielstadt ist konfiguriert und ihr Stadt-PC ist **online**. Sonst antwortet er mit Fehler, und die Quellstadt nimmt die Familie wieder auf (ein Jahr kein neuer Umzugsversuch).
3. Der Master überweist den Betrag von `<quelle>:haushalte` nach `<ziel>:haushalte` (Buchungsart `migration`), beendet die Arbeitsverträge der Personen und schickt `migrant` an den Ziel-PC.
4. Die Zielstadt nimmt die Familie mit neuen Bürger-IDs auf (`LifeModel.immigrate`, Beziehungen werden umgeschrieben). Der Haushalt ist dort arbeitslos und bewirbt sich neu.

## Konfiguration (`[life]` in welt.toml, alles optional)

| Schlüssel | Vorgabe | Bedeutung |
|---|---|---|
| `enabled` | true | Lebenslauf an/aus |
| `start_age_min` / `start_age_max` | 0 / 85 | Altersspanne beim Start |
| `start_couple_share` | 0.6 | Anteil Erwachsener in Partnerschaft beim Start |
| `school_age`, `work_age`, `retirement_age`, `leave_home_age` | 6, 18, 67, 20 | Lebensphasen |
| `birth_chance_per_year` | 0.14 | je Paar mit Frau im Alter `birth_age_min`..`birth_age_max` (18..42) |
| `max_children` | 4 | je Frau |
| `partner_chance_per_year` / `separation_chance_per_year` | 0.18 / 0.02 | je Single / je Paar |
| `mortality_base`, `mortality_growth` | 0.0000855, 0.082 | Alterssterblichkeit pro Jahr (Gompertz) |
| `infant_mortality` | 0.004 | erstes Lebensjahr |
| `illness_per_year`, `illness_days`, `illness_death_chance` | 0.3, 12, 0.002 | Krankheit |
| `inheritance_tax` | 0.0 | Anteil des Erbes an die Stadtkasse |
| `move_chance_per_year` | 0.03 | je Haushalt |
| `pool_share`, `pocket_reserve`, `topup_floor`, `leave_home_gift` | 0.3, 10000, 3000, 0.1 | Geld im Haushalt (Cent) |
| `child_benefit` | 0.5 | Kindergeld aus der Stadtkasse: Anteil des Arbeitslosengelds je Kind und Schüler und Tick (0 = aus), siehe [Balance](14-balance.md) |
| `birth_unemployment_limit` | 0.3 | Arbeitslosenquote (im Arbeitsalter), ab der es keine Geburten mehr gibt; ab der Hälfte davon sinkt die Rate linear (0 = aus) |
| `housing_capacity` | 1.5 | Wohnraum als Vielfaches der Startbevölkerung der Stadt; ab 80 % davon sinken die Geburten linear auf 0 (0 = unbegrenzt) |

Raten sind Jahreswahrscheinlichkeiten und werden je Tag umgerechnet. Unbekannte Schlüssel und unsinnige Werte lehnt die Konfiguration ab.

## Zustand sichern

`LifeModel.to_state()/from_state()`, `Person`/`Household.to_state()/from_state()` und `CityEngine.to_state()/from_state()/restore()` liefern JSON-fähige Wörterbücher (inklusive Zufallsgenerator, daher läuft eine wiederhergestellte Stadt bitgleich weiter). Der Knoten speichert sie noch nicht in die Master-Datenbank; das ist der nächste Schritt für die Dauerhaftigkeit.

## Anbindung an den Bürger-Geist

Umzug und Kind können auch aus einer Entscheidung eines Bürgers kommen (`LifeModel.emigrate` über `city/outcomes.py`, `LifeModel.request_child`); `_sync_minds` hält Partner und Familie im Bürger-Geist aktuell (siehe [Bürger-Geist](08-buerger-geist.md)).

## Für andere Bausteine

- `engine.life.describe(citizen_id)` liefert Alter, Phase, Partner, Eltern, Kinder und Haushalt für Gespräche und Persona.
- `engine.life.drain_events()` liefert Ereignisse (Geburt, Tod, Paar, Umzug) als Text, der Knoten schreibt sie ins Log.
- Bürger werden jetzt geboren und sterben: Code darf `engine.citizens` nicht mehr als Liste mit Index `id - 1` ansprechen, sondern über `engine.by_id(id)`.
