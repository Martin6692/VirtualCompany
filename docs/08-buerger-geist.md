# Schritt 8: Bürger-Geist

Individuelles Bewusstsein jedes Bürgers (siehe [Grundidee](05-grundidee.md), Punkt "Das Bewusstsein eines Bürgers"). Code: `virtualcompany/city/mind.py` und `virtualcompany/city/memory.py`, Tests: `tests/test_mind.py`. Reine Logik wie die Stadt-Engine: kein Redis, kein Master, kein Internet.

## Bausteine

| Teil | Inhalt |
|---|---|
| **Gedächtnis** (`Memory`) | Ereignisse mit Weltzeit, Wichtigkeit (0 bis 1) und Gefühlswert (-1 bis +1). Sie verblassen (Halbwertszeit 3 bis 23 Tage, je wichtiger desto langsamer). Verblasste oder überzählige Ereignisse werden zu **Tagebuch-Einträgen verdichtet** ("5× Streit, am wichtigsten: ..."). Grenzen: 40 Ereignisse, 30 Tagebuch-Einträge, 160 Zeichen je Text. |
| **Persönlichkeit** | Big Five (Offenheit, Gewissenhaftigkeit, Extraversion, Verträglichkeit, Neurotizismus), Werte (Sicherheit, Geld, Familie, Freiheit, Gemeinschaft), Träume und **Ziele**, die sich ändern (arbeitslos: "Stelle finden", knapp bei Kasse: "sparen", einsam: "Freunde finden"; verblassen, wenn die Lage vorbei ist). Erzeugt deterministisch aus Stadt-Seed und Bürger-Nr.; Gewissenhaftigkeit folgt der Sparsamkeit. |
| **Gefühle** | Freude, Ärger, Angst, Einsamkeit (0 bis 100). Sie driften stündlich zu einem Zielwert aus Bedürfnissen, Stimmung und Persönlichkeit und werden von Ereignissen angestoßen. |
| **Beziehungen** | Je anderem Bürger: Art (Familie, Partner, Freund, Kollege, Nachbar, Bekannter, Feind), Zuneigung (-100 bis 100), Vertrauen (0 bis 100). Begegnungen verändern sie, aus Bekannten werden Freunde oder Feinde, Familie und Partner nie. Höchstens 40 je Bürger. |
| **Weltbild** | Meinungen (`firma:<id>`, `stadt`, später z. B. Zentralbank) von -1 bis +1, die sich aus Lohn und Stimmung entwickeln. **Gerüchte** tragen einen Wahrheitsgehalt, den der Bürger nicht kennt; ob er es glaubt, hängt vom Vertrauen zur Quelle und seiner Persönlichkeit ab. Geglaubte Gerüchte verschieben Meinungen und wandern bei Begegnungen weiter. |

Pro Bürger kostet das etwa 5 KB im Speicherstand (gemessen nach 30 Tagen). Köpfe werden erst beim ersten Zugriff angelegt.

## Alltag nach Regeln, Großes per Entscheidungsanfrage

- **Stündlich** (`CityMind.on_tick`, von `tick_needs` gerufen): Gefühle.
- **Täglich** (`CityMind.on_day`, von `day_reset` gerufen): neue Stelle oder Verlust merken, Meinungen anpassen, Ziele, Gedächtnis verdichten, eine zufällige Begegnung je Bürger (inkl. Gerüchte), Auslöser für große Entscheidungen.
- **Große Entscheidungen** als `DecisionRequest`: Jobwechsel, Umzug, Kredit, Kind, Firmengründung, Vertrauen (`ask_trust`). Jede Anfrage hat `llm_prompt()` (kompakter Kontext, etwa 600 Zeichen: Lage, Charakter, Ziele, Nahestehende, zwei Erinnerungen, Optionen; die Antwort ist ein Wort aus der Optionsliste) und einen **Regel-Fallback** (`fallback`): Die Regel berechnet eine Neigung 0 bis 1 aus Persönlichkeit, Gefühlen und Lage und handelt ab einer Schwelle (z. B. Kind nur mit Partner, Gründung nur mit Ersparnissen).
- **Denkbudget:** `CityMind.llm` (Chatter wie in `common/persona.py`) und `think_per_hour` (Modellaufrufe je Weltstunde). Das Modell bekommt die dringendsten Anfragen; der Rest wartet höchstens 2 Weltage und wird dann per Regel entschieden. Ohne Modell, ohne Budget, bei Fehler oder unverständlicher Antwort entscheidet sofort die Regel. Vorgabe: `llm = None`, `think_per_hour = 0`, also reine Regeln. Der Stadt-Knoten setzt `llm` und `think_per_hour` und hängt zusätzlich den Denk-Läufer ein (`CityMind.thinker`, siehe [Denk-Planer](07-denkplaner.md)): Dann gehen die Anfragen über den Planer, das Modell läuft im Hintergrund-Thread und blockiert nie den Tick.
- **Wirkung:** Ergebnis als `Outcome` (`take_outcomes()`), außerdem Erinnerung und Zielwechsel beim Bürger. Der Stadt-Knoten setzt es um (nächster Abschnitt).

## Entscheidungen ausführen (`city/outcomes.py`)

Der Stadt-Knoten holt `take_outcomes()` nach jedem Denk-Schritt ab. Alles ist best effort: Misslingt etwas, merkt sich der Bürger es als Erinnerung.

| Entscheidung | Wirkung |
|---|---|
| `kuendigen` | `quit` an den Master; die Bewerbung trägt `prefer` = empfohlene Firma (beste Mischung aus Durchschnittslohn der Lohnabrechnung und eigener Meinung, nicht der bisherige Arbeitgeber), 72 Ticks lang. Der Master vermittelt Wunschbewerber dort zuerst (siehe [Gespräche](11-gespraeche.md)). |
| `umziehen` | ganzer Haushalt zieht in eine zufällige andere Stadt: `LifeModel.emigrate`, Nachricht `move` (Master prüft, bei Ablehnung kehrt die Familie zurück, `life._move_result`) |
| `kredit` | `request_credit` an die Zentralbank (Betrag 80 Referenzlöhne, 14 Tage) |
| `kind` | `LifeModel.request_child`: Paar mit Mutter im gebärfähigen Alter und Platz für ein Kind bekommt eines, sonst Absage als Erinnerung |
| `gruenden` | `CityNode.found_firm_for` (wie die zufällige Gründung): nur bei freiem Platz nach Insolvenz und genug Ersparnissen, sonst Vermerk |

Dazu überträgt `LifeModel._sync_minds` täglich Paare und Eltern/Kinder in den Bürger-Geist (`relate`), damit die Kind-Entscheidung einen Partner kennt; getrennte Paare werden zu Bekannten. `CityEngine.remove_citizen` entfernt jetzt auch Kopf und offene Anfragen.

## Schnittstellen für andere Bausteine

| Aufruf | Zweck |
|---|---|
| `engine.minds.get(cid)` | Kopf eines Bürgers (`Mind`) |
| `minds.relate(a, b, kind, affection, trust)` | Familie, Partner usw. festlegen (beidseitig), z. B. Haushalte und Lebenslauf |
| `minds.converse(a, b, tone, topic)` | ein Gespräch verbuchen (Gesprächs-Motor) |
| `minds.spread_rumor(Rumor, [cids])` | Gerücht streuen (Ereignisse, Medien) |
| `mind.remember(now, kind, text, importance, valence)` | beliebiges Ereignis eintragen |
| `minds.request(cid, kind)` / `ask_trust(...)` | Entscheidung anstoßen |
| `minds.take_outcomes()` | Ergebnisse abholen |

## Chat

`CityEngine.persona()` hängt Gefühl, Charakter, Ziele, Erinnerungen, nahestehende Menschen, Meinungen und ein geglaubtes Gerücht als Fakten an (damit weiß das Sprachmodell nur, was der Bürger weiß) und liefert Regel-Antworten für neue Themen: `erinnerung`, `gefuehl`, `beziehung`, `meinung` (Schlüsselwörter in `common/persona.py`; "ziel" gibt es nun auch für Bürger).

## Speicherstand

`engine.minds.to_state()` liefert reines JSON (Köpfe, offene Anfragen), `engine.minds.from_state(state)` lädt es in eine frische Engine derselben Stadt zurück (Test: verlustfreier Rundlauf). Das Speichern läuft auf dem Master; der Knoten muss den Stand beim Stichtag mitschicken und beim Start laden (offen).

## Eingriffe in bestehende Dateien (klein gehalten)

- `city/engine.py`: `self.minds = CityMind(self)`, Aufruf von `minds.on_tick` in `tick_needs`, `minds.on_day` in `day_reset`, `minds.persona_extras` in `persona()`.
- `city/node.py`: eine Zeile bei den Tageskündigungen.
- `common/persona.py`: vier neue Themen mit Schlüsselwörtern.

## Offen

- Speicherstand ist nicht an den Stichtag/Master angebunden; Meinungen zu Zentralbank und Chefs brauchen deren Bausteine.
- Familien, Partner, Geburt und Tod kommen vom Lebenslauf-Baustein (`relate`); Gespräche vom Gesprächs-Motor (`converse`, `spread_rumor`).
- Umzugsziel ist zufällig (keine Meinung zur Zielstadt); Bürgerkredite nutzen einen festen Betrag.
- Tagebuch ist nachlesbar (`memory.diary_lines()`), aber noch nicht in der Oberfläche.
