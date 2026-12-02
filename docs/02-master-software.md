# Schritt 2: Master-Software

Die Master-Software ist das Herz der Welt: Ledger, Markt, Produktion, Ereignisse, Zeittakt und Leitstelle. Sie läuft als Dienst auf dem Master-PC. Firmen und Städte sind eigene Knoten, die über Redis mit ihr sprechen.

Stand 2026-12-02: fertig und getestet. Die echten Firmen- und Stadt-Knoten (Chef-Agenten, Bürger mit Bedürfnissen) stehen in [Schritt 4: Spiel-Engine](04-spiel-engine.md). Zum schnellen Ausprobieren gibt es weiterhin die **Demo-Knoten** (`--demo`), regelbasierte Platzhalter.

## Aufbau

```
config/welt.toml                 Weltkonfiguration: Güter, Rezepte, Firmen, Städte, Ereignisse
virtualcompany/
├── common/
│   ├── config.py                Konfiguration laden und prüfen
│   └── messages.py              Nachrichtenformat und Kanäle (auch für die Clients)
├── master/
│   ├── ledger.py                Konten und Lager (SQLite), Geld nur über Buchungen
│   ├── market.py                Orderbuch, Abrechnung pro Tick
│   ├── production.py            Rezepte, Arbeitskapazität pro Firma
│   ├── ideas.py                 Prüfung der Chef-Ideen
│   ├── events.py                Krise, Aufschwung, Staatsauftrag …
│   ├── broker.py                Redis (Betrieb) oder Speicher (Tests)
│   ├── world.py                 Zeittakt, Anfragen der Knoten, Steuerung
│   ├── app.py                   Web-Oberfläche und API
│   ├── templates/, static/      Leitstelle und Kiosk-Ansichten
│   └── __main__.py              Start: python -m virtualcompany.master
└── demo.py                      Demo-Firma und Demo-Stadt (Platzhalter)
deploy/master/                   Installation auf dem Master (Ubuntu)
tests/                           automatische Tests (pytest)
```

Konvention: Bezeichner im Code sind englisch, Kommentare, Oberfläche und Doku deutsch.

## Grundregeln (im Code erzwungen)

- **Geld** bewegt sich nur über Buchungen. Neues Geld kommt nur aus den System-Konten `system:zentralbank` (Startkapital) und `system:staat` (Staatsaufträge, nimmt Kosten von Ideen ein). Deshalb ist die Summe aller Salden immer **0**. Die Leitstelle zeigt das unter „Geld → Ledger-Prüfung“.
- **Güter** entstehen nur über Rezepte und verschwinden nur durch Verbrauch.
- **Beträge** sind ganze Cent (`250` = 2,50 €).
- Ein **Knoten** darf nur über die Konten verfügen, die ihm laut `welt.toml` gehören.
- **Ideen** der Chefs wirken erst, wenn der Master sie geprüft hat. Die Kosten rechnet immer der Master aus, nicht die Firma.

## Konten

| Konto | Wem | Zweck |
|---|---|---|
| `system:zentralbank` | Master | Startkapital, darf ins Minus |
| `system:staat` | Master | Staatsaufträge, nimmt Kosten von Ideen ein, darf ins Minus |
| `firma-1` | Knoten der Firma | Firmenkonto und Lager |
| `stadt-1` | Stadt-PC | Stadtkasse |
| `stadt-1:haushalte` | Stadt-PC | Geld und Vorräte aller Bürger zusammen |

## Nachrichten (Redis Pub/Sub)

Jede Nachricht ist JSON: `{id, type, sender, tick, ts, reply_to, data}` (siehe `virtualcompany/common/messages.py`).

| Kanal | Richtung | Inhalt |
|---|---|---|
| `master.inbox` | Knoten → Master | alle Anfragen |
| `reply.<knoten>` | Master → Knoten | Antworten (`result`), Kontostände nach jedem Tick (`accounts`), Ausführungen (`fill`), abgelaufene Orders (`order_closed`), Stichtag (`checkpoint`: „Stand zu Tick N schicken“), Stand vorgeben (`restore`) |
| `reply.<rechner>` | Master → Rechner | Zuteilung (`assignment`: Rolle, Konfiguration, Stand, Modell; vor der Freigabe nur „wartet“), Befehl „löschen und herunterfahren“ (`wipe`) |
| `control.<knoten>` | Master → Knoten | `pause`, `resume`, `reset` |
| `world.tick` | Master → alle | Tick, Simzeit, Preise, aktive Ereignisse, Nachfrage-Faktoren |
| `world.event` | Master → alle | Ereignis gestartet/beendet |
| `world.trades` | Master → alle | Abschlüsse des letzten Ticks |

Anfragen an `master.inbox` (`type` → `data`):

| type | data | Wirkung |
|---|---|---|
| `hello` | `{role, agents}` | anmelden |
| `status` | `{tasks, agents, …}` | erscheint in der Kiosk-Ansicht |
| `log` | `{text, level, agent}` | erscheint im Log der Leitstelle |
| `order` | `{account, good, side: buy/sell, qty, limit, ttl}` | Order in den Markt |
| `cancel` | `{account, order_id}` | Order zurückziehen |
| `produce` | `{account, recipe, runs}` | nach Rezept produzieren |
| `consume` | `{account, good, qty}` | verbrauchen (Bürger essen …) |
| `transfer` | `{from, to, amount, memo}` | Überweisung (z. B. Löhne) |
| `idea` | `{account, kind, title, …}` | Idee prüfen lassen: `new_product` `{recipe}`, `investment` `{labor}`, `marketing`/`strategy`/`note` |
| `state` | `{checkpoint, tick, state}` | Antwort auf `checkpoint`: der ganze Zustand des Knotens zum Stichtag |
| `assign` | `{mac, hostname, hardware, beat, node}` | (von einem Rechner, nicht einem Knoten) melden, auf Freigabe warten; mit `beat` Lebenszeichen |
| `wiped` | `{machine, ok, errors}` | (von einem Rechner) alles gelöscht, fährt herunter |

Anmeldung, Stichtag, Savegames und Beenden: siehe [Spiel-Engine](04-spiel-engine.md#lebenszyklus-einer-simulation).

## Lokal ausprobieren (Windows, ohne Redis)

Einmalig eine Python-Umgebung anlegen. Sie liegt **außerhalb von OneDrive**, damit nicht tausende Dateien synchronisiert werden:

```powershell
py -3.12 -m venv C:\dev\vc-venv
```

```powershell
C:\dev\vc-venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Tests:

```powershell
C:\dev\vc-venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

Welt mit Demo-Firma und Demo-Stadt starten, dann <http://127.0.0.1:8080/> öffnen:

```powershell
C:\dev\vc-venv\Scripts\python.exe -m virtualcompany.master --broker memory --demo --autostart --host 127.0.0.1 --db C:\dev\vc-demo.sqlite
```

Kiosk-Ansichten: <http://127.0.0.1:8080/firma/1> und <http://127.0.0.1:8080/stadt/1>. Beenden mit `Strg` + `C`. Für einen Neustart bei Tick 0 die Datei `C:\dev\vc-demo.sqlite` löschen.

## Auf dem Master installieren (Ubuntu)

Das übernimmt Claude Code per SSH, sobald der Master läuft. Zum Nachvollziehen:

```bash
git clone https://github.com/Martin6692/VirtualCompany.git ~/VirtualCompany
```

```bash
sudo bash ~/VirtualCompany/deploy/master/install.sh
```

Das Skript
- installiert Python, Redis (oder Valkey, je nach Ubuntu-Version) und rsync,
- kopiert den Code nach `/opt/virtualcompany` und richtet die Python-Umgebung ein,
- legt `/etc/virtualcompany/welt.toml` an (nur beim ersten Mal; danach dort ändern),
- erzeugt ein zufälliges Redis-Passwort in `/etc/virtualcompany/env`. Redis ist dann aus dem Netz erreichbar, aber nur mit diesem Passwort,
- startet den Dienst `virtualcompany-master` (Dashboard auf Port 8080).

Aktualisieren: `git pull` im Repo, dann dasselbe Skript noch einmal. Konfiguration, Datenbank und Passwort bleiben erhalten.

Nützliche Befehle:

```bash
systemctl status virtualcompany-master
```

```bash
journalctl -u virtualcompany-master -f
```

Mit Demo-Knoten laufen lassen (bis die echten Clients da sind): in `/etc/systemd/system/virtualcompany-master.service` an `ExecStart` die Option `--demo` anhängen, dann `sudo systemctl daemon-reload && sudo systemctl restart virtualcompany-master`.

## Noch offen

- **Sicherheit der Leitstelle:** Die Steuerung (Start, Pause, Ereignisse) hat kein Passwort. Jeder im Netz, der Port 8080 erreicht, kann sie bedienen. Für ein abgeschottetes Bastel-Netz ist das in Ordnung, sonst nachrüsten.
- **Live-Updates:** Die Seiten fragen jede Sekunde neu ab. Push per WebSocket oder Server-Sent Events wäre möglich, ist für ein paar Bildschirme aber nicht nötig.
- **LTSP und NFS** (Netzwerk-Boot der Clients, Modelle verteilen): kommen, sobald klar ist, wie das Netz aufgebaut ist (ein oder zwei Netzwerkanschlüsse am Master).
- **Firmen- und Stadt-Knoten** (KI-Chef mit Ollama, Stadt-Engine): nächster großer Schritt, abhängig von der Hardware.
