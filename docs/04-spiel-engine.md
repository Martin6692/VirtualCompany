# Schritt 4: Die Spiel-Engine (Bürger und Firmen)

Die Spiel-Engine ist alles, was in der Welt „lebt“: **Bürger** mit Bedürfnissen in den Städten und **Firmen** mit einem Chef-Agenten und Mitarbeitern. Sie sprechen über Redis mit dem Master (Markt, Ledger, Zeittakt, siehe [Master-Software](02-master-software.md)) und ersetzen die Demo-Platzhalter.

Stand 2026-12-02: fertig und getestet, auch verteilt über ein echtes Redis mit getrennten Prozessen (135 automatische Tests). Alles lässt sich auf einem normalen PC durchrechnen.

**Grundidee:** Es gibt nicht „eine Welt auf einem Rechner“. Der **Master ist der Router**: Markt, Arbeitsmarkt, Ledger, Zeittakt, Leitstelle. **Jeder andere Rechner ist ein eigener Client** mit genau einer Rolle (eine Firma oder der Stadt-Platz), die ihm der Master zuteilt. Die Clients reden nur mit dem Master, nie untereinander.

## Intranet, kein Internet

Die Welt läuft **ausschließlich im eigenen Netz**. Das ist nicht nur Absicht, sondern im Code erzwungen:

| Was | Wie |
|---|---|
| Verbindungen (Redis, Ollama) | Der Intranet-Wächter (`virtualcompany/common/intranet.py`) lässt nur Loopback, private Adressen (10.x, 172.16–31.x, 192.168.x, fd00::/8, 169.254.x) und Rechnernamen ohne Punkt oder mit `.lan`/`.local`/`.intranet` zu. Alles andere bricht mit einer klaren Fehlermeldung ab. |
| Oberfläche | Keine CDN-Skripte, keine Web-Schriften, keine externen Links. Ein Test (`tests/test_intranet.py`) prüft das bei jeder Änderung. |
| KI-Modell | Ollama läuft lokal im Netz, ohne Proxy und ohne Internetzugriff. Die Modelle liegen vorab auf dem Master oder dem Client. |
| Installation | Mit `deploy/offline/make-wheelhouse.sh` (einmal an einem Rechner mit Internet) lässt sich der Master ganz ohne Internet installieren. |

Nur das einmalige Einrichten (Ubuntu-Updates, Python-Pakete, Modelle herunterladen) braucht Internet. Danach darf das Kabel zur Außenwelt gezogen werden.

## Wirtschaftslogik

Was die Welt ökonomisch tatsächlich abbildet:

| Baustein | Wie |
|---|---|
| **Geld** | Nur über Buchungen im Ledger (doppelte Buchführung), die Summe aller Salden ist immer 0. Geld entsteht nur aus Zentralbank (Startkapital) und Staat. |
| **Gütermarkt** | Orderbuch pro Gut. Preise entstehen aus Angebot und Nachfrage (Mitte aus Gebot und Angebot), die günstigsten Verkäufer und die zahlungsbereitesten Käufer kommen zuerst zum Zug. Eigenhandel ist verboten. |
| **Produktion** | Güter entstehen nur aus Rezepten (Zutaten plus Arbeit). Lieferketten laufen über den Markt zwischen verschiedenen Firmen (Bauernhof → Bäckerei). |
| **Arbeitsmarkt** | Firmen schreiben Stellen mit Lohn aus, arbeitslose Bürger bewerben sich mit einem Mindestlohn. Die am besten zahlende Firma stellt zuerst ein. Der Master führt echte Arbeitsverträge und zahlt die Löhne. Die Belegschaft bestimmt, wie viel eine Firma produzieren kann. Wer Personal braucht, bietet mehr Lohn; wer zu viel hat, entlässt; wer nicht zahlen kann, verliert seine Leute. Die Lohnobergrenze ist die Wertschöpfung einer Arbeitseinheit (Erlös minus Zutaten). |
| **Preissetzung** | Der Preis folgt dem Absatz (alles verkauft: teurer, Ladenhüter: billiger), liegt aber nie unter den Selbstkosten (Marktpreis der Zutaten plus Löhne), außer bei großem Lagerüberhang. |
| **Nachfrage** | Kommt aus Bedürfnissen, nicht aus Zufall. Jeder Bürger hat Geld, Sparsamkeit und Preistoleranz. Wer arm ist, kann nicht kaufen. Krise und Aufschwung verändern die Kauflust. |
| **Staat** | Lohnsteuer (vom Master am Entstehungsort einbehalten), Gewinnsteuer auf Firmenüberschüsse, Arbeitslosengeld und Rückzahlung von Überschüssen an die Bürger. So bleibt der Geldkreislauf geschlossen. |

Gemessen in der Beispielwelt über 120 simulierte Tage: Löhne, Preise, Beschäftigung (etwa 55 %) und Stimmung bleiben stabil, es entsteht echte Arbeitslosigkeit, und die Firmen erkennen von allein Marktlücken.

**Was (noch) fehlt**, damit es eine vollständige Volkswirtschaft wird: Banken, Kredite und Zinsen; Eigentümer, die Gewinne als Dividende bekommen; Insolvenz und Neugründungen; Abschreibung von Anlagen; mehrere konkurrierende Firmen je Produkt in der Beispielwelt (der Markt kann es, die Beispielwelt hat je Gut nur einen Anbieter); Geldpolitik; Außenhandel; knappe Rohstoffe. Diese Punkte sind als nächste Ausbaustufen vorgesehen.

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
├── client.py            allgemeiner Client: meldet sich beim Master, bekommt Rolle und Konfiguration
├── nodes/base.py        gemeinsame Basis: anmelden, Ticks, Antworten, Steuerbefehle, Gespräche
├── common/persona.py    Gespräche mit Personen (Sprachmodell oder Regeln)
├── master/labor.py      Arbeitsmarkt: Stellen, Bewerber, Verträge, Lohnabrechnung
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
- **Arbeit:** Arbeitslose Bürger bewerben sich über den Master (Mindestlohn je nach Sparsamkeit, wer arm ist, nimmt auch weniger). Die Verträge führt der Master (siehe Arbeitsmarkt oben). Täglich kündigen etwa 3 % der Beschäftigten und suchen neu, damit der Arbeitsmarkt in Bewegung bleibt. Eine Arbeitseinheit pro Tick entspricht drei Beschäftigten (Schichtbetrieb, 8 von 24 Stunden, `workers_per_labor`).
- **Löhne** zahlt der Master jeden Tick von der Firma an die Haushalte und behält die **Lohnsteuer** (`income_tax`, Standard 10 %) für die Stadtkasse ein. Daraus zahlt die Stadt **Arbeitslosengeld** (`unemployment_benefit`, Standard 60 % des Richtlohns). Liegt die Kasse über ihrem Startwert, wird der Überschuss langsam an alle Bürger zurückgezahlt.
- Mit einer Demo-Firma (ohne Arbeitsmarkt) fällt die Stadt auf die alte Näherung zurück: Geldeingang gilt als Lohn.

## Die Firmen

Jede Firma ist ein Chef-Agent mit Mitarbeitern. Pro Tick (= Meldung des Masters) arbeitet sie diesen Zyklus ab:

1. **Preise anpassen:** Verkauft sich alles, steigt der Preis; bleibt viel liegen, sinkt er. Nie unter den Selbstkosten, außer bei großem Lagerüberhang.
2. **Planen** (Planer): Vom Endprodukt rückwärts. Wie viel Lager braucht die erwartete Nachfrage (verkaufte Menge der letzten zwei Tage), was fehlt, was lässt sich selbst herstellen, was muss am Markt gekauft werden? Passt eine ganze Kette nicht in die Arbeit eines Ticks, werden die ersten Stufen gebaut und der Rest folgt im nächsten Tick. Rezepte, die sich bei den aktuellen Preisen nicht lohnen, werden übersprungen.
3. **Ausführen** (Mitarbeiter): Die Produktions-Mitarbeiter erteilen die Produktionsaufträge, der Handels-Mitarbeiter kauft Zutaten und verkauft die Ware. Schlägt etwas fehl, steht es mit dem Namen des Mitarbeiters im Log. Hält man einen Mitarbeiter in der Leitstelle an, geht die Arbeitskraft seines Bereichs verloren.
4. **Personal und Löhne:** Die Firma schreibt jeden Tick Stellen aus (so viele, wie die Auslastung rechtfertigt) und bietet einen Lohn, der Bewerber anzieht. Bleiben Stellen leer, bietet sie mehr; gibt es genug Bewerber, sinkt der Lohn langsam; nie über der Wertschöpfung. Den Lohn zahlt der Master automatisch an die Beschäftigten.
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

## Gespräche: jede Person hat eine Chatbox

In den Kiosk-Ansichten (`/firma/2`, `/stadt/1`) gibt es die Karte **Personen**: Jede Person zeigt, **was sie gerade tut** (ihr Workflow), und lässt sich **anklicken und befragen**.

- **Firma:** der Chef (Ziel, Kontostand, Preise, Lager, Beschäftigte, was er zuletzt gelernt hat) und jeder Mitarbeiter (aktuelle Aufgabe, erledigte und fehlgeschlagene Aufträge).
- **Stadt:** die ersten zehn Bewohner sind immer sichtbar, über „Bürger suchen“ lässt sich jeder Bürger per Nummer ansprechen. Ein Bürger sagt, ob er schläft, arbeitet, isst oder einkauft, wie viel Geld er hat, wo er arbeitet und wie es ihm geht.
- **Weg der Frage:** Browser → Master (Router) → Knoten, auf dem die Person lebt → Antwort zurück über den Master. Der Master merkt sich das Gespräch (je Person die letzten 60 Nachrichten), bei einem Knoten ohne Antwort steht nach drei Minuten „Keine Antwort erhalten“.
- **Antworten:** Mit lokalem Sprachmodell (`--model` / `VC_MODEL`) antwortet die Person in Ich-Form und darf **nur** ihre eigenen Fakten benutzen (kein Erfinden von Zahlen). Ohne Modell oder bei einem Fehler antworten Regeln aus denselben Fakten, kurz und mit dem Hinweis „(Kurzantwort)“. Das Sprachmodell wird nur gefragt, wenn jemand etwas fragt, nicht pro Bürger und Tick. So bleibt es auch auf schwacher Hardware machbar.
- **Sicherheit:** Fragen sind auf 500 Zeichen und höchstens 30 offene Fragen begrenzt, ein Knoten kann nur auf Fragen an sich selbst antworten.

## Konfiguration

Neu in `welt.toml` (alles optional, die Vorgaben passen):

```toml
[world]
reference_wage = 250            # Cent je Arbeitseinheit und Tick (Richtwert für Löhne und Arbeitslosengeld)
income_tax = 0.10               # Anteil der Löhne, der an die Stadtkasse geht
unemployment_benefit = 0.6      # Arbeitslosengeld als Anteil des Richtlohns
profit_tax = 0.3                # täglicher Anteil des Firmen-Überschusses über dem Startkapital
workers_per_labor = 3           # Beschäftigte je Arbeitseinheit pro Tick (Schichtbetrieb)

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

## Verteilt betreiben (die echte Welt): Rechner werden vom Master zugeteilt

Auf **allen** Client-PCs läuft derselbe Dienst, ohne rechnerspezifische Einstellung:

```bash
python -m virtualcompany.client --redis redis://:passwort@10.10.0.1:6379/0
```

1. Der Client meldet sich mit seiner Rechner-Kennung (aus `/etc/machine-id`) und seiner **Hardware** (CPU, Kerne, RAM, Grafikkarte) beim Master. So entsteht nebenbei die Hardware-Erfassung.
2. Der Master teilt ihm den **nächsten freien Platz** zu: zuerst die Firmen in der Reihenfolge der Konfiguration, dann der Stadt-Platz. Die Zuteilung ist dauerhaft (derselbe Rechner bekommt nach einem Neustart dieselbe Rolle) und überlebt einen Master-Neustart.
3. Der Master schickt die **Weltkonfiguration** gleich mit. Der Client braucht keine eigene `welt.toml`.
4. Sind alle Plätze vergeben, wartet der Client und fragt alle paar Sekunden nach. Wird ein Platz frei, übernimmt er ihn.
5. In der Leitstelle (Karte **Rechner und Arbeitsmarkt**) lässt sich jeder Rechner umsetzen oder freigeben. Der Client wechselt dann von selbst die Rolle, ohne Neustart.

Anzahl Firmen und Städte folgt aus `welt.toml`: Eine neue Firma ist ein Eintrag `[[firm]]` plus ein weiterer Client-PC.

| Datei | Zweck |
|---|---|
| `deploy/client/virtualcompany-client.service` | derselbe Dienst für alle Clients |
| `deploy/client/client.env.example` | Redis-Adresse, optional `VC_MODEL` für das lokale Sprachmodell |

Die Programmdateien liegen auf dem Master unter `/opt/virtualcompany` und werden den diskless Clients per NFS (nur lesen) bereitgestellt. Wer Rechner lieber fest benennt, kann weiterhin `python -m virtualcompany.firm --node client-1` bzw. `python -m virtualcompany.city --node stadt-pc` mit einer eigenen `welt.toml` starten.

Startet der Master neu, arbeiten die Knoten ohne Eingriff weiter: Der Master macht beim gespeicherten Tick weiter und die Knoten sind nach wenigen Sekunden wieder online. Auch das wurde mit getrennten Prozessen über ein echtes Redis geprüft (Master, sieben Clients mit automatischer Zuteilung, Chat über den Master, Umsetzen eines Rechners).

## Grenzen und offene Punkte

- Die Zahlen der Beispielwelt (Preise, Löhne, Rezepte) sind Spielwerte und werden nach der Hardware-Erfassung mit den echten Firmen abgestimmt (`simulate` hilft dabei).
- Der Arbeitsmarkt kennt keine Berufe und Qualifikationen, nur Geschick und Mindestlohn. Eine Firma, die nicht zahlen kann, verliert ihre Beschäftigten, geht aber noch nicht insolvent (siehe „Was fehlt“).
- Bei Hunderten Bürgern pro Stadt sind die Bewerbungsmeldungen unkritisch; bei mehreren tausend sollte die Bewerbungsrate gesenkt werden.
- Bei sehr hoher Taktrate (50 Ticks/s) kann es durch die Redis-Laufzeiten zu kleinen Abweichungen zwischen Bürgerbörsen und Haushaltskonto kommen. Die Stadt gleicht das bei jeder Meldung aus, es geht kein Geld verloren (der Ledger ist die Wahrheit).
- Noch nicht gebaut: Kiosk-Autostart auf den Clients, 2D-Ansicht der Stadt mit einzelnen Bürgern auf einer Karte, Gespräche von Personen untereinander. Das Sprachmodell wurde nur gegen eine Attrappe getestet (hier ist kein Ollama installiert); der Ollama-Aufruf selbst ist einfach gehalten.
