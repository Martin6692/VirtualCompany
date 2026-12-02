# Schritt 4: Die Spiel-Engine (Bürger und Firmen)

Die Spiel-Engine ist alles, was in der Welt „lebt“: **Bürger** mit Bedürfnissen in den Städten und **Firmen** mit einem Chef-Agenten und Mitarbeitern. Sie sprechen über Redis mit dem Master (Markt, Ledger, Zeittakt, siehe [Master-Software](02-master-software.md)) und ersetzen die Demo-Platzhalter.

Stand 2026-12-02: fertig und getestet, auch verteilt über ein echtes Redis mit getrennten Prozessen (187 automatische Tests). Alles lässt sich auf einem normalen PC durchrechnen.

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
├── client.py            allgemeiner Client: meldet sich (MAC-Adresse), wartet auf Freigabe, holt Rolle, Stand, Modell; löscht und fährt am Ende herunter
├── common/identity.py   MAC-Adresse und Rechner-Kennung (pc-<mac>)
├── common/modelstore.py KI-Modelle: Katalog auf dem Master, Download und Anmeldung beim Client
├── master/machines.py   Rechner-Verzeichnis (Anmeldung, Freigabe, Hardware) in der Datenbank
├── master/lifecycle.py  Phasen, gemeinsamer Stichtag, Savegame laden, geordnetes Beenden, Wächter
├── master/saves.py      Savegames (Datei + Angaben, atomar), master/backup.py: tägliche Sicherung
├── master/warnings.py   Warnungen für die Leitstelle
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
- **Löhne** zahlt der Master jeden Tick von der Firma an die Haushalte und behält die **Lohnsteuer** (`income_tax`, Standard 10 %) für die Stadtkasse ein. Daraus zahlt die Stadt **Arbeitslosengeld** (`unemployment_benefit`, Standard 60 % des Richtlohns). Liegt die Kasse über ihrem Startwert, wird der Überschuss langsam an alle Bürger zurückgezahlt. Steuer und Arbeitslosengeld werden über Finanzamt und Harz-IV-Bank gebucht (ohne das Ergebnis zu ändern, siehe [Bank](10-bank.md)).
- Mit einer Demo-Firma (ohne Arbeitsmarkt) fällt die Stadt auf die alte Näherung zurück: Geldeingang gilt als Lohn.

## Die Firmen

Jede Firma ist ein Chef-Agent mit Mitarbeitern. Pro Tick (= Meldung des Masters) arbeitet sie diesen Zyklus ab:

1. **Preise anpassen:** Verkauft sich alles, steigt der Preis; bleibt viel liegen, sinkt er. Nie unter den Selbstkosten, außer bei großem Lagerüberhang.
2. **Planen** (Planer): Vom Endprodukt rückwärts. Wie viel Lager braucht die erwartete Nachfrage (verkaufte Menge der letzten zwei Tage), was fehlt, was lässt sich selbst herstellen, was muss am Markt gekauft werden? Passt eine ganze Kette nicht in die Arbeit eines Ticks, werden die ersten Stufen gebaut und der Rest folgt im nächsten Tick. Rezepte, die sich bei den aktuellen Preisen nicht lohnen, werden übersprungen.
3. **Ausführen** (Mitarbeiter): Die Produktions-Mitarbeiter erteilen die Produktionsaufträge, der Handels-Mitarbeiter kauft Zutaten und verkauft die Ware. Schlägt etwas fehl, steht es mit dem Namen des Mitarbeiters im Log. Hält man einen Mitarbeiter in der Leitstelle an, geht die Arbeitskraft seines Bereichs verloren.
4. **Personal und Löhne:** Die Firma schreibt jeden Tick Stellen aus (so viele, wie die Auslastung rechtfertigt) und bietet einen Lohn, der Bewerber anzieht. Bleiben Stellen leer, bietet sie mehr; gibt es genug Bewerber, sinkt der Lohn langsam; nie über der Wertschöpfung. Den Lohn zahlt der Master automatisch an die Beschäftigten.
5. **Gewinnsteuer** (`profit_tax`, Standard 30 %): Täglich geht ein Teil des Überschusses über dem Startkapital an die Stadtkassen. So kommt Geld, das sich in Firmen sammelt, wieder zu den Bürgern und der Kreislauf bleibt gesund.
6. **Täglicher Rückblick des Chefs:** Auslastung, Gewinn, Verkaufsquote. Daraus entstehen Ziele, Preisgefühl und **Ideen** an den Master: neues Produkt aus dem Katalog, Ausbau der Kapazität, Notizen. Der Master prüft jede Idee und berechnet die Kosten selbst; der Chef schlägt nur vor, was er sich leisten kann (höchstens 40 % des Kontostands).
7. **Gedächtnis:** Notizen, Ziele und Erfahrungen (z. B. „Idee abgelehnt, weil …“). Im verteilten Betrieb liegt das Gedächtnis **auf dem Master**: Es gehört zum Stand der Firma, den der Master bei jedem Stichtag sichert und dem Client beim Beitritt zurückgibt (`FirmMemory.to_state()/from_state()`). Eine lokale Datei braucht der Client nicht. Nur im Ein-Prozess-Betrieb (`--engine`, `python -m virtualcompany.firm`) gibt es weiter eine JSON-Datei in `--memory-dir` (Standard `data/runtime/gedaechtnis`).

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

## Verteilt betreiben (die echte Welt): Rechner melden sich, warten auf die Freigabe

Auf **allen** Client-PCs läuft derselbe Dienst, ohne rechnerspezifische Einstellung:

```bash
python -m virtualcompany.client --redis redis://:passwort@10.10.0.1:6379/0
```

1. Der Client meldet sich mit der **MAC-Adresse** seiner Netzwerkkarte (Kennung `pc-<mac ohne Doppelpunkte>`; `/etc/machine-id` taugt nicht, diskless Clients teilen sie sich) und seiner **Hardware** (CPU, Kerne, RAM, Grafikkarte) beim Master. Der Master merkt sich jeden Rechner dauerhaft (Tabelle `machines` der Datenbank).
2. Ein neuer Rechner steht in der Leitstelle als **wartend**: Er bekommt **keine Rolle und keine Weltkonfiguration**. Erst die **Freigabe** (`POST /api/machines/<id>/approve`, optional mit `{"node": "client-2"}`, sonst der nächste freie Platz: zuerst die Firmen in der Reihenfolge der Konfiguration, dann der Stadt-Platz) teilt eine Rolle zu. Die Rolle bleibt dauerhaft (auch nach einem Neustart von Client oder Master). `/reject` lehnt ab bzw. entzieht die Rolle, `/assign` setzt einen Rechner um oder gibt ihn frei (dann wartet er wieder).
3. Nach der Freigabe schickt der Master die **Weltkonfiguration**, den **Spielstand** der Rolle (Stadt: dieselben Bürger mit demselben Geld; Firma: das Chef-Gedächtnis) und das **KI-Modell** (siehe unten). Der Client braucht keine eigene `welt.toml`.
4. Sind alle Plätze vergeben, bleibt der Rechner wartend. Wird ein Platz frei, kann er ihn bekommen. Ein freigegebener Rechner schickt alle 10 Sekunden ein Lebenszeichen.

Status eines Rechners in der Leitstelle: `waiting` (wartet auf Freigabe), `approved` (Rolle zugeteilt, Knoten noch nicht gestartet), `online`, `offline` (Rolle zugeteilt, Rechner meldet sich nicht).

| Datei | Zweck |
|---|---|
| `deploy/client/virtualcompany-client.service` | derselbe Dienst für alle Clients (läuft als root, damit er herunterfahren darf) |
| `deploy/client/client.env.example` | Redis-Adresse, Arbeitsordner, Befehl zum Herunterfahren, weitere zu löschende Pfade |

Die Programmdateien liegen auf dem Master unter `/opt/virtualcompany` und werden den diskless Clients per NFS (nur lesen) bereitgestellt. Wer Rechner lieber fest benennt, kann weiterhin `python -m virtualcompany.firm --node client-1` bzw. `python -m virtualcompany.city --node stadt-pc` mit einer eigenen `welt.toml` starten.

## Lebenszyklus einer Simulation

Der Ablauf von „nur der Master läuft“ bis „alle Clients sind weg“ (Zielbild: [Grundidee](05-grundidee.md)). Die Phase steht in `GET /api/state` unter `phase`.

| Phase | Bedeutung |
|---|---|
| `lobby` | Beim Start des Masters. Die **Uhr steht**. Clients melden sich und warten auf die Freigabe, bekommen ihre Rolle und laden Konfiguration, Stand und Modell. |
| `running` | Die Welt läuft. Beginnt mit `POST /api/sim/start` („Start“ in der Leitstelle). |
| `paused` | Von Hand angehalten (`POST /api/world/pause`). |
| `ending` | `POST /api/sim/stop`: Endstand wird geholt, Clients werden gelöscht. |
| `ended` | Fertig. `POST /api/sim/start` startet eine neue Runde (die Clients müssen neu gebootet werden). |

`POST /api/world/start` tut dasselbe wie `/api/sim/start`. Die CLI-Option `--autostart` überspringt die Lobby (für Tests und `--engine`) und friert keine Rollen ein.

**Fehlende Rollen pausieren.** Nach dem Start friert jede Rolle ein, deren Client fehlt oder ausfällt (kein Lebenszeichen seit 30 Sekunden): Der Master tickt weiter, aber diese Firma bzw. Stadt bekommt keine Zeit (keine Tick-/Konten-Meldungen, keine Lohnabrechnung, keine Neueinstellungen, keine Rückstände bei Verträgen). Kommt der Client zurück, läuft die Rolle mit dem Stand vom Master weiter. Im laufenden Spiel pausiert **nur** diese Rolle, nie die ganze Welt. Im Zustand steht das als `frozen` bei Firma, Stadt und Knoten, dazu eine Warnung „Client … antwortet nicht mehr“.

### Gemeinsamer Stichtag und Savegames

Alle `checkpoint_minutes` **Echt-Minuten** (Standard 10, `[savegame]` in `welt.toml`) sagt der Master „**Stichtag bei Tick N**“ (Nachricht `checkpoint` auf dem Antwortkanal jedes Knotens, also nach der Kontenmeldung von Tick N). Die Uhr steht, bis der Stichtag fertig ist (Barriere, in der Regel Sekundenbruchteile). Jeder Knoten antwortet mit `state`:

- **Stadt:** jeder Bürger mit Geldbörse, Vorrat, Bedürfnissen, Arbeitgeber, Lohn und Eigenschaften, dazu Tageszähler und Zufallszustand (`CityEngine.to_state()` / `from_state()`).
- **Firma:** Chef-Gedächtnis (Notizen, Ziele, Erfahrungen, Preisgefühl), Verkaufspreise, Absatzverlauf, Löhne und Belegschaftsziel, Auslastung, Rückblick-Zeitplan, Mitarbeiter (`FirmNode.to_state()` / `load_state()`).

Haben alle geantwortet, kopiert der Master die Datenbank (Konten, Lager, Arbeitsverträge, Anlagen **und die Knotenstände**, Tabelle `node_states`) als **ein** Savegame. Fehlt ein Knoten bis zur Zeitüberschreitung (`checkpoint_timeout_seconds`, Standard 30), **zählt der Stichtag nicht**: Es wird nichts Halbes gespeichert, eine Warnung „Stichtag unvollständig“ erscheint, der letzte vollständige Stichtag bleibt gültig und die Uhr läuft weiter. Eingefrorene Rollen nehmen nicht teil; ihr letzter vollständiger Stand bleibt erhalten (im Savegame unter `carried`).

Ein Savegame besteht aus `<id>.vcsave` (Datenbankkopie) und `<id>.json` (Name, Tick, Zeit, Art, beteiligte Knoten) im Ordner `saves/` neben der Datenbank (`[savegame] dir`). Beide Dateien entstehen unter vorläufigem Namen und werden umbenannt, die `.json` zuletzt: Ein Savegame zählt erst, wenn sie da ist. Art `auto` (die letzten `keep_auto`, Standard 6, bleiben) oder `manual` (nie automatisch gelöscht).

- **Absturz oder Neustart des Masters:** Der Master startet vom **letzten vollständigen Stichtag** (höchstens die Zeit seit dem Stichtag geht verloren, in der Regel 10 Minuten). Knoten bekommen ihren Stand beim Anmelden (`restore`) bzw. in der Zuteilung. Beim Beenden des Masters (Strg+C) sichert er noch einen Stichtag.
- **Beitritt eines Clients:** Die Zuteilung enthält den Stand der Rolle. Eine Stadt hat danach **dieselben Bürger mit demselben Geld** statt neu erzeugter; die Firma hat ihr Gedächtnis aus dem Master, nicht aus einer lokalen Datei.
- **Savegames in der Leitstelle:** benennen (`POST /api/saves {"name": "..."}` löst einen Stichtag aus), auflisten, **laden** (zurückspringen; die Welt ist danach pausiert, alle Knoten bekommen ihren Stand von damals, offene Orders und laufende Ereignisse verfallen), löschen. Rechnerliste und Zuteilungen bleiben beim Laden erhalten.

### Tägliche Sicherung

Der Master kopiert die Datenbank einmal am Tag (`[backup] interval_hours`) nach `[backup] path` (Standard `data/backup`, gedacht für ein zweites Laufwerk oder einen USB-Stick, z. B. `/mnt/backup`) als `welt-JJJJMMTT-HHMMSS.sqlite`. Dateien älter als `keep_days` (Standard 14) werden gelöscht, die neueste bleibt immer. Schlägt die Sicherung fehl (Stick nicht eingesteckt, Platte voll), erscheint die Warnung „Sicherung der Datenbank … fehlgeschlagen“; sie verschwindet, sobald es wieder klappt. Die erste Sicherung kommt ein Intervall nach dem Start des Masters.

### KI-Modelle

Der Master hält **alle** Modelle im Ordner `models/` (`[models] dir`). Ein Client holt sich beim Beitritt (nach der Freigabe) das Modell aus `[models] file` per HTTP vom Master-Webserver (`/models/<datei>`, nur Intranet-Adressen), prüft die **SHA-256-Prüfsumme** und meldet eine `.gguf`-Datei mit `ollama create <name>` bei Ollama an (`name` aus `[models]`, der Befehl lässt sich mit `VC_MODEL_IMPORT_CMD` ersetzen). Die Prüfsumme steht in `<datei>.sha256` neben dem Modell (Format wie `sha256sum`) oder wird einmal berechnet. Schlägt das fehl, arbeitet der Client mit Regeln weiter und meldet eine Warnung ins Log. Ein ausdrücklich gesetztes `VC_MODEL` hat Vorrang vor dem Namen aus dem Master. Die Clients dürfen ihre lokale Platte frei nutzen; beim Beenden wird alles gelöscht. `GET /api/models` listet den Katalog. Getestet mit einer Attrappe (hier ist kein Ollama installiert), der HTTP-Download selbst mit einem echten Webserver.

### Geordnetes Beenden

`POST /api/sim/stop` (Phase `ending`):

1. Der Master hält die Uhr an und fordert von allen Knoten den **Endstand** (ein letzter Stichtag), den er als Savegame „Endstand …“ (Art `manual`) speichert. Wer nicht antwortet, wird übersprungen; der letzte Stichtag bleibt für ihn gültig.
2. Er befiehlt jedem erreichbaren Client **„löschen und herunterfahren“** (`wipe`). Der Client stoppt seinen Knoten, löscht **alle lokalen Daten** (Arbeitsordner `--data-dir` mit Modell, Zwischenspeicher und Logs sowie alle `--wipe-path`/`VC_WIPE_PATHS`, z. B. den Ollama-Modellordner), meldet das dem Master (`wiped`) und fährt herunter (Standard `systemctl poweroff`, einstellbar mit `--shutdown-cmd`). Zu allgemeine Pfade (`/`, Home, Arbeitsverzeichnis, oberste Ebene) löscht er nie.
3. Clients, die nicht antworten, erscheinen als **Warnung** („Client … beim Beenden nicht erreichbar“). Sie löschen und fahren herunter, **sobald sie den Master wieder erreichen** (Merker `wipe_pending` in der Datenbank).
4. Danach steht die Phase auf `ended`.

### Warnungen

Der Master führt eine Liste (`warnings` im Zustand, `POST /api/warnings/<id>/dismiss` zum Wegklicken): Client verstummt, Stichtag unvollständig, Client beim Beenden nicht erreichbar, Sicherung fehlgeschlagen, Endstand nicht geholt. Warnungen, deren Ursache verschwindet (Client kommt zurück, Sicherung klappt wieder), räumt der Master selbst ab. Die Liste liegt im Speicher des Masters und ist nach einem Neustart leer.

### Schnittstelle der Leitstelle

| Aufruf | Zweck |
|---|---|
| `GET /api/state` | zusätzlich `phase`, `machines` (mit `mac`, `hostname`, `hardware`, `status`, `node`, `role`, `online`, `seen`, `checkpoint_tick`, `checkpoint_age`), `checkpoint` (`last_tick`, `last_time`, `interval_minutes`, `pending`), `warnings`, `saves`, `free_slots` |
| `POST /api/sim/start`, `/api/sim/stop` | Simulation starten bzw. geordnet beenden |
| `POST /api/machines/<id>/approve` (`{"node"}` optional), `/reject`, `/assign` | Rechner freigeben, ablehnen, umsetzen/freigeben |
| `GET /api/saves` (Liste), `POST /api/saves {"name"}`, `POST /api/saves/<id>/load`, `DELETE /api/saves/<id>` | Savegames |
| `POST /api/warnings/<id>/dismiss` | Warnung wegklicken |
| `GET /api/models`, `GET /models/<datei>` | Modell-Katalog und Download (für die Clients) |

Fehler kommen als `{"ok": false, "error": "..."}` mit passendem Status (404 unbekannt, 409 geht in dieser Phase nicht bzw. alle Plätze vergeben, 504 Stichtag unvollständig).

Neue Einstellungen in `welt.toml` (alle optional): `[savegame]` (`checkpoint_minutes`, `checkpoint_timeout_seconds`, `end_timeout_seconds`, `keep_auto`, `dir`), `[backup]` (`path`, `keep_days`, `interval_hours`), `[models]` (`dir`, `file`, `name`). Umgebungsvariablen `VC_SAVES_DIR`, `VC_BACKUP_PATH`, `VC_MODELS_DIR` haben Vorrang.

Startet der Master neu, kommt er in die Lobby, mit dem Stand des letzten Stichtags; „Start“ lässt die Welt weiterlaufen. Das Ganze (Anmeldung, Freigabe, Stichtag, Wiederkehr eines Clients mit seinem Stand, Zurückspringen, Beenden mit Löschen) wird auch mit getrennten Prozessen über ein echtes Redis geprüft (`tests/test_redis_lifecycle.py`).

## Denk-Planer und Tempo

Jeder Knoten hat einen Denk-Läufer (Modell im Hintergrund-Thread, Regel-Fallback; [Denk-Planer](07-denkplaner.md)). Der Master meldet `minutes_per_world_hour` in jeder Tick-Nachricht; `POST /api/sim/speed {"minutes_per_world_hour": 2}` ändert den Tick-Takt live. `/api/state` und die Zuteilung nennen je Rechner die empfohlene Höchstzahl Bürger (`max_citizens`).

## Grenzen und offene Punkte

- Die Zahlen der Beispielwelt (Preise, Löhne, Rezepte) sind Spielwerte und werden nach der Hardware-Erfassung mit den echten Firmen abgestimmt (`simulate` hilft dabei).
- Der Arbeitsmarkt kennt keine Berufe und Qualifikationen, nur Geschick und Mindestlohn. Eine Firma, die nicht zahlen kann, verliert ihre Beschäftigten, geht aber noch nicht insolvent (siehe „Was fehlt“).
- Bei Hunderten Bürgern pro Stadt sind die Bewerbungsmeldungen unkritisch; bei mehreren tausend sollte die Bewerbungsrate gesenkt werden.
- Bei sehr hoher Taktrate (50 Ticks/s) kann es durch die Redis-Laufzeiten zu kleinen Abweichungen zwischen Bürgerbörsen und Haushaltskonto kommen. Die Stadt gleicht das bei jeder Meldung aus, es geht kein Geld verloren (der Ledger ist die Wahrheit).
- Beim Laden eines Savegames (und nach einem Absturz) verfallen offene Orders und laufende Ereignisse; der Preisverlauf im Speicher des Masters wird nicht zurückgesetzt. Die Datenbank (samt allen Buchungen) wird bei jedem Stichtag komplett kopiert: bei sehr langen Läufen wächst das; dann `keep_auto` senken oder alte Buchungen auslagern.
- Ein Client, der beim Beenden ausfällt, löscht erst beim nächsten Kontakt mit dem Master. Wer den Rechner vorher ausschaltet, hat die Daten (Modell) noch auf der Platte, bis er wieder gebootet wird.
- Noch nicht gebaut: Kiosk-Autostart auf den Clients, 2D-Ansicht der Stadt mit einzelnen Bürgern auf einer Karte, Gespräche von Personen untereinander. Das Sprachmodell wurde nur gegen eine Attrappe getestet (hier ist kein Ollama installiert); der Ollama-Aufruf selbst ist einfach gehalten.
