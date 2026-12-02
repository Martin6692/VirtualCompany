# Schritt 4: Die Spiel-Engine (Bürger und Firmen)

Die Spiel-Engine ist alles, was in der Welt „lebt“: **Bürger** mit Bedürfnissen in den Städten und **Firmen** mit einem Chef-Agenten und Mitarbeitern. Sie sprechen über Redis mit dem Master (Markt, Ledger, Zeittakt, siehe [Master-Software](02-master-software.md)) und ersetzen die Demo-Platzhalter.

Stand 2026-12-02: fertig und getestet, auch verteilt über ein echtes Redis (106 automatische Tests). Es braucht keinen Linux-Rechner von dir, alles lässt sich auf einem normalen PC durchrechnen.

## Intranet, kein Internet

Die Welt läuft **ausschließlich im eigenen Netz**. Das ist nicht nur Absicht, sondern im Code erzwungen:

| Was | Wie |
|---|---|
| Verbindungen (Redis, Ollama) | Der Intranet-Wächter (`virtualcompany/common/intranet.py`) lässt nur Loopback, private Adressen (10.x, 172.16–31.x, 192.168.x, fd00::/8, 169.254.x) und Rechnernamen ohne Punkt oder mit `.lan`/`.local`/`.intranet` zu. Alles andere bricht mit einer klaren Fehlermeldung ab. |
| Oberfläche | Keine CDN-Skripte, keine Web-Schriften, keine externen Links. Ein Test (`tests/test_intranet.py`) prüft das bei jeder Änderung. |
| KI-Modell | Ollama läuft lokal im Netz, ohne Proxy und ohne Internetzugriff. Die Modelle liegen vorab auf dem Master oder dem Client. |
| Installation | Mit `deploy/offline/make-wheelhouse.sh` (einmal an einem Rechner mit Internet) lässt sich der Master ganz ohne Internet installieren. |

Nur das einmalige Einrichten (Ubuntu-Updates, Python-Pakete, Modelle herunterladen) braucht Internet. Danach darf das Kabel zur Außenwelt gezogen werden.

## Aufbau

```
Master (Welt, Markt, Ledger, Leitstelle)
   │  Redis (Intranet)
   ├── Firmen-Knoten (pro Client-PC)    python -m virtualcompany.firm --node client-1
   │     Chef ── plant, setzt Preise, hat Ideen, hat ein Gedächtnis
   │     Mitarbeiter 1 (Produktion), Mitarbeiter 2 (Handel), weitere helfen in der Produktion
   └── Stadt-Knoten (Stadt-PC)          python -m virtualcompany.city --node stadt-pc
         alle Städte dieses Knotens, jede mit ihren Bürgern
```

```
virtualcompany/
├── nodes/base.py        gemeinsame Basis: anmelden, Ticks, Antworten, Steuerbefehle
├── city/engine.py       Bürger, Bedürfnisse, Einkauf, Arbeit, Steuern (reine Logik)
├── city/node.py         verbindet die Stadt mit dem Master
├── firm/planner.py      Produktionsplanung rückwärts vom Endprodukt, Selbstkosten
├── firm/strategy.py     Chef-Rückblick: Regeln und lokales Sprachmodell
├── firm/llm.py          Ollama-Client (nur Intranet)
├── firm/agents.py       Mitarbeiter
├── firm/memory.py       Gedächtnis des Chefs (JSON, übersteht Neustarts)
├── firm/node.py         verbindet die Firma mit dem Master
├── engine.py            alle Knoten in einem Prozess (Ausprobieren, Tests)
└── simulate.py          Welt ohne Netzwerk durchrechnen
```

## Die Bürger

Keine KI pro Bürger, nur Regeln, damit auch tausende Bürger auf einem schwachen Rechner laufen. Jeder Bürger ist trotzdem ein Individuum:

- **Eigenschaften:** Sparsamkeit, Appetit, Geschick, Name. Sie sind je Bürger zufällig, aber mit `--seed` reproduzierbar.
- **Bedürfnisse** (Pegel 0 = satt bis 100 = dringend): Hunger, Energie, Freizeit, Kleidung. Sie steigen mit der Zeit. Welche Waren welches Bedürfnis stillen, steht in `welt.toml` (`need = "hunger"` bei einem Gut). Anstieg, Wirkung einer Einheit und Auslöser lassen sich mit `[[need]]` anpassen.
- **Tagesablauf:** Zwischen 23 und 6 Uhr schläft die Stadt: niemand kauft ein, Hunger und Freizeitwunsch steigen nur halb so schnell.
- **Kaufen:** Wer den Auslöser erreicht und nicht genug Vorrat hat, bietet am Markt. Je dringender, desto mehr zahlt er (bis +50 % über dem letzten Preis). Sparsame Bürger geben weniger aus, solange es nicht dringend ist. Bürger mit gleichem Preisgefühl bilden eine Sammelorder, damit der Markt nicht mit tausenden Einzelorders überflutet wird.
- **Verbrauch:** Was im Vorrat liegt, wird verbraucht und senkt den Pegel.
- **Ereignisse:** Bei einer Krise (Nachfrage-Faktor < 1) warten die Bürger länger und geben weniger aus, im Boom kaufen sie früher und mehr.
- **Besondere Momente:** Leidet jemand einen Tag lang große Not, steht das als Warnung im Log (später ein Anknüpfungspunkt für ein Sprachmodell als Erzähler).

### Geld, Arbeit und Steuern

- Die Geldbörsen der Bürger sind eine Unterbuchhaltung des Haushaltskontos im Ledger. Käufe belasten den Käufer genau, neue Einnahmen werden erkannt und verteilt.
- **Löhne:** Zahlen Firmen Lohn an das Haushaltskonto, verteilt die Stadt ihn an die Beschäftigten (nach Geschick gewichtet). Wie viele Bürger Arbeit haben, folgt dem Lohneinkommen: Eine Arbeitseinheit pro Tick entspricht drei Beschäftigten (Schichtbetrieb, 8 von 24 Stunden). Jeden Tag wechseln etwa 6 % die Stelle, damit niemand dauerhaft draußen bleibt.
- **Lohnsteuer** (`income_tax`, Standard 10 %) geht an die Stadtkasse. Daraus zahlt die Stadt **Arbeitslosengeld** (`unemployment_benefit`, Standard 60 % des Richtlohns). Liegt die Kasse über ihrem Startwert, wird der Überschuss langsam an alle Bürger zurückgezahlt.

## Die Firmen

Jede Firma ist ein Chef-Agent mit Mitarbeitern. Pro Tick (= Meldung des Masters) arbeitet sie diesen Zyklus ab:

1. **Preise anpassen:** Verkauft sich alles, steigt der Preis; bleibt viel liegen, sinkt er. Nie unter den Selbstkosten, außer bei großem Lagerüberhang.
2. **Planen** (Planer): Vom Endprodukt rückwärts. Wie viel Lager braucht die erwartete Nachfrage (verkaufte Menge der letzten zwei Tage), was fehlt, was lässt sich selbst herstellen, was muss am Markt gekauft werden? Passt eine ganze Kette nicht in die Arbeit eines Ticks, werden die ersten Stufen gebaut und der Rest folgt im nächsten Tick. Rezepte, die sich bei den aktuellen Preisen nicht lohnen, werden übersprungen.
3. **Ausführen** (Mitarbeiter): Die Produktions-Mitarbeiter erteilen die Produktionsaufträge, der Handels-Mitarbeiter kauft Zutaten und verkauft die Ware. Schlägt etwas fehl, steht es mit dem Namen des Mitarbeiters im Log. Hält man einen Mitarbeiter in der Leitstelle an, geht die Arbeitskraft seines Bereichs verloren.
4. **Löhne** zahlt die Firma an die Haushalte (genutzte Arbeit voll, ungenutzte zu 30 %). Wird die Kasse knapp, kürzt sie die Löhne.
5. **Gewinnsteuer** (`profit_tax`, Standard 30 %): Täglich geht ein Teil des Überschusses über dem Startkapital an die Stadtkassen. So kommt Geld, das sich in Firmen sammelt, wieder zu den Bürgern und der Kreislauf bleibt gesund.
6. **Täglicher Rückblick des Chefs:** Auslastung, Gewinn, Verkaufsquote. Daraus entstehen Ziele, Preisgefühl und **Ideen** an den Master: neues Produkt aus dem Katalog, Ausbau der Kapazität, Notizen. Der Master prüft jede Idee und berechnet die Kosten selbst; der Chef schlägt nur vor, was er sich leisten kann (höchstens 40 % des Kontostands).
7. **Gedächtnis:** Notizen, Ziele und Erfahrungen (z. B. „Idee abgelehnt, weil …“) stehen in einer JSON-Datei und überstehen Neustarts. Die Datei liegt in `--memory-dir` (Standard `data/runtime/gedaechtnis`). Auf diskless Clients sollte das Verzeichnis auf einem Netzlaufwerk liegen, sonst ist das Gedächtnis nach einem Neustart weg.

In der Beispielwelt entwickelt sich dabei Eigenes: Die Bäckerei erkennt von allein, dass für Kinokarten und Kleidung Nachfrage ohne Angebot besteht, und schaltet die Rezepte frei.

### Gehirn: Regeln oder lokales Sprachmodell

Standard ist `regeln`: deterministisch, schnell, braucht nichts. Optional kann der Chef zusätzlich ein **lokales Sprachmodell über Ollama** befragen (einmal pro Tag, im Hintergrund, damit nichts blockiert):

```bash
python -m virtualcompany.firm --node client-1 --model qwen2.5:3b --ollama-url http://127.0.0.1:11434
```

Das Modell bekommt Lage, Katalog und Vorschlag der Regeln und antwortet mit JSON: Einschätzung, Ziele, Preisfaktoren (0,8 bis 1,25) und Ideen. Es kann nichts Gefährliches tun:

- Ideen, die es nicht im Katalog gibt, unbekannte Arten oder unbezahlbare Vorschläge werden verworfen.
- Antwortet das Modell nicht oder mit Unsinn, gilt automatisch die Regel-Antwort (steht so im Log).
- Der Master prüft alles ein zweites Mal.

Welches Modell auf welche Hardware passt, hängt von der Hardware-Erfassung ab.

**Ollama ohne Internet:** Auf einem Rechner mit Internet `ollama pull <modell>`, den Ordner `~/.ollama/models` (Linux) auf den Master kopieren, per NFS an die Clients geben und dort `OLLAMA_MODELS=<pfad>` setzen. Ollama selbst ist eine einzelne Programmdatei, die ebenfalls vorab kopiert wird.

## Konfiguration

Neu in `welt.toml` (alles optional, die Vorgaben passen):

```toml
[world]
reference_wage = 250            # Cent je Arbeitseinheit und Tick (Richtwert für Löhne und Arbeitslosengeld)
income_tax = 0.10               # Anteil der Löhne, der an die Stadtkasse geht
unemployment_benefit = 0.6      # Arbeitslosengeld als Anteil des Richtlohns
profit_tax = 0.3                # täglicher Anteil des Firmen-Überschusses über dem Startkapital

[[need]]                        # Bedürfnis anpassen oder neu erfinden
id = "freizeit"
rise_per_hour = 1.0             # Pegelanstieg pro simulierter Stunde
relief_per_unit = 50.0          # so viel senkt eine Einheit den Pegel
trigger = 45                    # ab hier wird eingekauft
weight = 0.6                    # Gewicht für die Stimmung
```

Beim Zusammenstellen einer Welt gilt: **Ein Rezept darf pro Durchlauf nicht mehr Arbeit brauchen, als die Firma pro Tick hat** (`labor` ≤ `labor_per_tick`), sonst läuft es nie. Der Chef merkt das und schlägt dann selbst einen Ausbau vor. Ein Beispiel mit fünf Firmen und zwei Städten steht in `config/welt-voll.toml`.

## Ausprobieren (ohne Linux, ohne Redis)

Welt durchrechnen und Kennzahlen ansehen (rechnet 30 Tage in etwa 30 Sekunden):

```powershell
C:\dev\vc-venv\Scripts\python.exe -m virtualcompany.simulate --config config/welt-voll.toml --days 30
```

Mit Leitstelle und Browser, Bürger und Chefs live (<http://127.0.0.1:8080/>, Kiosk-Ansichten `/stadt/1`, `/firma/2` usw.):

```powershell
C:\dev\vc-venv\Scripts\python.exe -m virtualcompany.master --broker memory --engine --autostart --host 127.0.0.1 --config config/welt-voll.toml --db C:\dev\vc-engine.sqlite
```

Ereignisse (Krise, Aufschwung, Kältewelle, Staatsauftrag) lassen sich in der Leitstelle auslösen. Tests: `python -m pytest -q`.

Gemessen in der Beispielwelt (120 simulierte Tage): Stimmung stabil um 65 von 100, rund die Hälfte der Bürger in Arbeit, Preise stabil, die Summe aller Salden bleibt immer 0.

## Verteilt betreiben (die echte Welt)

Auf jedem Client läuft ein Dienst, auf dem Master Redis und der Master-Dienst. Vorlagen:

| Datei | Zweck |
|---|---|
| `deploy/client/virtualcompany-firma.service` | Firmen-Knoten (ein Client pro Firma) |
| `deploy/client/virtualcompany-stadt.service` | Stadt-Knoten (Stadt-PC) |
| `deploy/client/client.env.example` | Einstellungen je Client: `VC_NODE`, `VC_REDIS_URL`, optional `VC_MODEL` |

Die Programmdateien liegen auf dem Master unter `/opt/virtualcompany` und werden den diskless Clients per NFS (nur lesen) bereitgestellt. Der Knotenname (`VC_NODE`) muss mit `node` in `welt.toml` übereinstimmen. Anzahl Firmen und Städte folgt aus der Konfiguration, ein neuer Client braucht also nur einen Eintrag `[[firm]]` und einen Dienst. Startet der Master neu, arbeiten die Knoten ohne Eingriff weiter: Der Master macht beim gespeicherten Tick weiter und die Knoten sind nach wenigen Sekunden wieder online (so geprüft).

Die Engine wurde zusätzlich mit sechs getrennten Prozessen über ein echtes Redis geprüft (Master, fünf Firmen, Stadt-PC): alle Knoten online, Ledger in Ordnung, Neustart eines Knotens inklusive Gedächtnis funktioniert.

## Grenzen und offene Punkte

- Die Zahlen der Beispielwelt (Preise, Löhne, Rezepte) sind Spielwerte und werden nach der Hardware-Erfassung mit den echten Firmen abgestimmt (`simulate` hilft dabei).
- Die Beschäftigung ist ein Näherungswert aus dem Lohneinkommen, es gibt keine einzelnen Arbeitsverträge.
- Bei sehr hoher Taktrate (50 Ticks/s) kann es durch die Redis-Laufzeiten zu kleinen Abweichungen zwischen Bürgerbörsen und Haushaltskonto kommen. Die Stadt gleicht das bei jeder Meldung aus, es geht kein Geld verloren (der Ledger ist die Wahrheit).
- Noch nicht gebaut: Erzähler (Sprachmodell für besondere Bürger), Kiosk-Autostart auf den Clients, 2D-Ansicht der Stadt mit einzelnen Bürgern.
