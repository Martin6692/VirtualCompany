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
| Übersicht | Kennzahlen, Steuerung mit Tempo, Geldkreislauf mit Ledger-Prüfung, Sicherung, neueste Warnungen, Knoten |
| Rechner | Warteschlange neuer Rechner (Hardware, Freigeben mit optionalem Platz, Ablehnen), zugeteilte Rechner mit Status, Rolle, Sicherungsstand und Umsetzen |
| Firmen und Städte | Karten mit Kennzahlen, Klick öffnet die Kiosk-Ansicht; Ideen der Chefs |
| Markt | Preise, Richtwert, Gebote, Nachfrage, Verlauf und Umsatz je Gut |
| Arbeitsmarkt | Quote, Löhne, Einstellungen/Kündigungen, Firmen als Arbeitgeber |
| Ereignisse | Auslösen (mit optionaler Dauer), aktiv, Verlauf |
| Spielstände | Stichtag, letzte Sicherung, Speichern, Laden, Löschen |
| Warnungen | Liste mit Wegklicken (einzeln oder alle) |
| Logs | Filter nach Knoten, Stufe und Text |

Bestätigungsdialoge (`<dialog>`) gibt es für Beenden (mit Wipe und Herunterfahren; man muss „BEENDEN“ eintippen), Savegame laden und löschen, Rechner umsetzen oder ablehnen und Knoten zurücksetzen.

### Schnittstelle zum Backend

Die Oberfläche ist tolerant: Fehlt ein Feld, zeigt der Bereich „noch nicht verfügbar“, eine Aktion mit 404 meldet „vom Master noch nicht unterstützt“. Erwartet werden zusätzlich zum bisherigen `/api/state`:

- `phase` (`lobby|running|paused|ending|ended`; fehlt es, wird es aus `running` abgeleitet),
- `machines[]`: `machine, mac, hostname, hardware{cpu,cores,ram_gb,gpu}, status (waiting|approved|online|offline), node, role, online, seen, checkpoint_tick, checkpoint_age`,
- `checkpoint`: `last_tick, last_time, interval_minutes, pending` (Zeiten als ISO-Text oder Sekunden seit 1970),
- `warnings[]`: `id, level (info|warn|error), text, ts, node`,
- `saves[]`: `id, name, tick, sim_time, created, kind (auto|manual), size`, und `free_slots`.

Aktionen: `POST /api/sim/start` (in der Phase `lobby`; sonst `/api/world/start` als „Weiter“, bei 404 auch dort), `POST /api/sim/stop`, `POST /api/machines/<id>/approve|reject|assign`, `POST /api/saves`, `POST /api/saves/<id>/load`, `DELETE /api/saves/<id>`, `POST /api/warnings/<id>/dismiss`. Fehler: `{"ok": false, "error": …}`.

## Zum Ansehen ohne fertiges Backend

```bash
PYTHONPATH=. python tests/ui_mock_server.py --port 8097 [--phase lobby]
```

startet die echte Welt mit Engine und ergänzt Rechner, Spielstände, Warnungen und Sicherung mit Beispieldaten samt den Aktionen (`tests/ui_mock_server.py`, wird nicht ausgeliefert). Tests: `tests/test_ui.py` (Seiten, Verlauf, Reiter, Attrappe) und `tests/test_intranet.py` (keine externen Ressourcen).

## Offen

- Verlauf überlebt keinen Master-Neustart (bewusst, nur Anzeige).
- Die Stadt-Kiosk-Ansicht ist funktional, aber weniger ausgebaut als die der Firma (keine Karte der Bürger).
- Die Leitstelle zeigt keine einzelnen Gebote (der Markt liefert nur bestes Gebot und Angebot mit Menge).
