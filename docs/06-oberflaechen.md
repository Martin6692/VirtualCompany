# Schritt 6: Die Oberflächen

Stand 2026-12-02. Reines HTML, CSS und JavaScript ohne Build-Schritt und ohne externe Ressourcen (`virtualcompany/master/templates`, `virtualcompany/master/static`). Dunkles Design als Standard, helle Variante über `prefers-color-scheme`; alle Farben sind CSS-Variablen in `style.css`. Bedienbar per Tastatur (Fokusrahmen, Reiter mit Pfeiltasten, Dialoge mit Escape), Diagramme auch mit Pfeiltasten durchlaufbar und zusätzlich zur Farbe durch Strichmuster unterscheidbar.

## Firmen-Oberfläche (`/firma/<n>`, Kiosk)

Für den Client-PC im Vollbild (Knopf oder Taste F). Die Schrift skaliert mit der Bildschirmbreite, damit sie auf Distanz lesbar bleibt. Aktualisierung jede Sekunde; bricht die Verbindung ab, erscheint ein roter Hinweis mit dem Zeitpunkt des letzten Stands und die Anzeige wird abgedunkelt.

- Kopf: Firmenname, Knoten mit Status, Weltzeit, Tick und Lauf-Zustand.
- Kennzahlen: Kontostand (mit Verlaufslinie), Gewinn der letzten 24 Ticks, Auslastung, Beschäftigte/Stellen, Tageslohn.
- Diagramme (SVG, selbst gezeichnet in `common.js`): Kontostand, Preis je Produkt (mit Richtwert), Absatz je Tick. Mit der Maus oder den Pfeiltasten lassen sich Werte ablesen.
- Lager als Balken (leere Produkte rot), Markt der eigenen Produkte (Preis, Gebot, Angebot, Umsatz, eigener Verkaufspreis), Geschäftslage, Chef und Mitarbeiter mit aktueller Tätigkeit und Chatbox, Ereignisse, Aufgaben und Protokoll.
- `/stadt/<n>` nutzt dieselbe Seite mit Stadt-Kennzahlen (Geld der Haushalte, Stadtkasse, Bürger, Stimmung, Bedürfnisse).

### Verlaufspuffer

`virtualcompany/master/history.py` hält je Firma und Stadt die letzten 288 Ticks im Speicher (Kontostand, Umsatz, Absatz und Marktpreis je Produkt; Städte: Haushaltsgeld und Stadtkasse). Der Master befüllt ihn in `World.step`. `/api/view/<firm|city>/<id>` liefert zusätzlich:

| Feld | Inhalt |
|---|---|
| `history` | spaltenweise: `ticks`, `balance`, `revenue`, `treasury`, `sales{gut:[…]}`, `prices{gut:[…]}` |
| `products` | Güter, die die Firma herstellen darf |
| `market` | Marktübersicht (Preis, Richtwert, Gebot, Angebot) ohne Verlauf |
| `minutes_per_tick` | für die Zeitachse |

Der Puffer ist nicht Teil des Spielstands und füllt sich nach einem Neustart neu.

## Leitstelle (`/`)

Reiter (URL-Anker, z. B. `/#rechner`), Kopf mit Weltzeit, Phase, Warnungszähler und Start/Pause/Beenden:

| Reiter | Inhalt |
|---|---|
| Übersicht | Kennzahlen, Steuerung mit Tempo und Platzhalter-Regler für die Weltgeschwindigkeit, Geldkreislauf mit Ledger-Prüfung, Sicherung, neueste Warnungen, Knoten |
| Rechner | Warteschlange neuer (und abgelehnter) Rechner mit Hardware und Messwerten, Freigeben mit optionalem Platz, Ablehnen; zugeteilte Rechner mit Status, Rolle, Sicherungsstand, Token/s, freiem RAM, Denkbudget und Umsetzen; Karte „Denkbudget und Hardware“ |
| Firmen und Städte | Karten mit Kennzahlen, Klick öffnet die Kiosk-Ansicht; Ideen der Chefs |
| Markt | Preise, Richtwert, Gebote, Nachfrage, Verlauf und Umsatz je Gut |
| Arbeitsmarkt | Quote, Löhne, Einstellungen/Kündigungen, Firmen als Arbeitgeber |
| Vermögen | `/api/wealth`: reichste Familien und Personen, je Stadt wählbar, Summen (Haushaltskonten, Taschen) |
| Katalog und Patente | Patentregister, Wettbewerb (mehrere Hersteller), durchsuchbarer Materialkatalog (`/api/catalog`) |
| Gericht | Insolvenz: Firmen in Not, freie Firmenplätze, Verfahren mit Schritten (aufklappbar) |
| Bank | Leitzins, Kredite, Sparkonten, Eingriffe (siehe `10-bank.md`) |
| Ereignisse | Auslösen (mit optionaler Dauer), aktiv, Verlauf |
| Zentralfirmen | Konten, Gebühren, Meldungen (siehe `12-zentralfirmen.md`) |
| Spielstände | Stichtag, letzte Sicherung, Speichern, Laden, Löschen |
| Warnungen | Liste mit Wegklicken (einzeln oder alle) |
| Logs | Filter nach Knoten, Stufe und Text |

Bestätigungsdialoge (`<dialog>`) gibt es für Beenden (mit Wipe und Herunterfahren; man muss „BEENDEN“ eintippen), Savegame laden und löschen, Rechner umsetzen oder ablehnen und Knoten zurücksetzen.

### Schnittstelle zum Backend

Die Oberfläche läuft gegen den echten Master; Abweichungen von früheren Annahmen sind eingearbeitet:

- `/api/state` liefert `phase`, `machines[]` (`machine, mac, hostname, hardware, status, node, role, online, rejected, seen, checkpoint_tick, checkpoint_age`), `checkpoint` (`last_tick, last_time, interval_minutes, pending` als **Liste** der noch fehlenden Knoten), `warnings[]` (`ts` als ISO-Text), `saves[]` (zusätzlich `nodes`, `carried`), `free_slots`, `think` (`minutes_per_world_hour, budget_per_hour`), `catalog`, `patents`, `insolvency`. `/api/saves` liefert eine blanke Liste. Zeitstempel sind ISO-Text oder Sekunden, beides wird gelesen.
- Ein abgelehnter Rechner behält Status `waiting` mit `rejected: true`; die Leitstelle zeigt ihn als „abgelehnt“ in der Warteschlange (ohne Ablehnen-Knopf), der Zähler am Reiter zählt nur neue.
- Neue Lese-Routen: `GET /api/catalog?q=&category=&limit=`, `GET /api/patents`, `GET /api/insolvency`; vorhanden: `GET /api/wealth?city=&top=`, `GET /api/wealth/<id>`.
- Aktionen: `POST /api/sim/start` (Lobby, Pause, Ende), `POST /api/sim/stop`, `POST /api/world/start|pause|step|speed` (`ticks_per_second`), `POST /api/machines/<machine>/approve|reject|assign` (`node`), `POST /api/saves` (`name`), `POST /api/saves/<id>/load`, `DELETE /api/saves/<id>`, `POST /api/warnings/<id>/dismiss`, `POST /api/events`, `POST /api/nodes/<node>/<cmd>`, `POST /api/ask` (`node, agent, question`), `GET /api/chat?node=&agent=`. Fehler: `{"ok": false, "error": …}`.
- Denkbudget je Rechner: aus `hardware.tokens_per_s` und `think.minutes_per_world_hour` nach der Formel von `common/thinkbudget.py` (80 % Auslastung, 120 Token je Entscheidung); ein festes `budget_per_hour` aus der Konfiguration hat Vorrang.
- Regler Weltgeschwindigkeit (`minutes_per_world_hour`, Übersicht): schickt beim Loslassen `POST /api/sim/speed {"minutes_per_world_hour": x}`; die Anzeige folgt dem Wert des Masters (`think.minutes_per_world_hour`), Fehler stehen unter dem Regler und als Hinweis. Der Browser-Rauchtest deckt Setzen, Anzeige und Fehlerfall ab.

Fehlt ein Feld, zeigt der Bereich „noch nicht verfügbar“.

## Stadt-Kiosk: Bürgerliste und Chatbox

`/stadt/<n>` zeigt die vom Stadt-Knoten gemeldeten Personen (die ersten `[ui] status_people`, Standard zehn, mit Tätigkeit), ein Suchfeld über Name und Tätigkeit sowie die Eingabe einer Bürger-Nummer für alle übrigen. Die Chatbox nutzt `POST /api/ask` und `GET /api/chat`; Antworten kommen vom Bürger-Geist (bei fehlendem Modell als Kurzantwort nach Regeln).

## Zum Ansehen und Testen

```bash
PYTHONPATH=. python tests/ui_mock_server.py --port 8097 [--phase lobby] [--ticks 60]
```

startet den **echten** Master (Welt, Engine-Knoten im Prozess, `config/welt-voll.toml`) und trägt nur Beispielrechner mit Hardware-Messwerten, Warnungen, Spielstände, ein Patent und ein Insolvenzverfahren ein (`seed_demo`). Alle Routen sind die des Masters.

Tests: `tests/test_ui.py` (Seiten, Verlauf, Reiter, Lese-Routen), `tests/test_intranet.py` (keine externen Ressourcen) und `tests/test_ui_browser.py`: Playwright-Rauchtest (`tests/ui_smoke.js`, über Node) gegen den echten Master in der Lobby. Er klickt alle Reiter und beide Kiosk-Seiten bei 1280 und 390 px durch, prüft Konsolenfehler, fehlgeschlagene und externe Anfragen, Überlauf und Platzhalter und führt die Aktionen aus (Freigeben, Ablehnen, Umsetzen, Start, Spielstand speichern/laden/löschen, Warnungen, Ereignis, Leitzins, Bürger-Chat). Ohne Node, Playwright oder Browser wird er übersprungen. Bilder neu erzeugen: `node tests/ui_smoke.js <url> --shots docs/screenshots`.

## Bilder

Leitstelle, Desktop (hell): [Übersicht](screenshots/desktop-hell-uebersicht.png), [Rechner](screenshots/desktop-hell-rechner.png), [Vermögen](screenshots/desktop-hell-vermoegen.png), [Katalog und Patente](screenshots/desktop-hell-katalog.png), [Gericht](screenshots/desktop-hell-gericht.png).
Desktop (dunkel): [Übersicht](screenshots/desktop-dunkel-uebersicht.png), [Rechner](screenshots/desktop-dunkel-rechner.png).
Kiosk: [Firma hell](screenshots/desktop-hell-kiosk-firma.png), [Firma dunkel](screenshots/desktop-dunkel-kiosk-firma.png), [Stadt hell](screenshots/desktop-hell-kiosk-stadt.png).
Handy (390 px): [Übersicht hell](screenshots/handy-hell-uebersicht.png), [Rechner hell](screenshots/handy-hell-rechner.png), [Stadt-Kiosk hell](screenshots/handy-hell-kiosk-stadt.png), [Übersicht dunkel](screenshots/handy-dunkel-uebersicht.png), [Firma dunkel](screenshots/handy-dunkel-kiosk-firma.png).

## Offen

- Verlauf überlebt keinen Master-Neustart (bewusst, nur Anzeige).
- Der Stadt-Knoten meldet standardmäßig zehn Personen je Stadt (`[ui] status_people`, 1 bis 500); weitere Bürger sind über die Nummer erreichbar.
- Die Leitstelle zeigt keine einzelnen Gebote (der Markt liefert nur bestes Gebot und Angebot mit Menge).
