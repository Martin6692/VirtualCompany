# Gesamtlauf: Master und Clients als echte Prozesse

Stand 2026-12-02. Skript `scripts/e2e_cluster.py`, Test `tests/test_e2e_cluster.py` (Marker `slow`).

## Was der Lauf tut

Alles auf einem Rechner, aber wie im Betrieb: eigene Prozesse, eigene Redis-Verbindungen, nur HTTP und Redis dazwischen.

| Prozess | Start |
|---|---|
| `redis-server` | freier Port, ohne Persistenz |
| Master | `python -m virtualcompany.master --broker redis --host 127.0.0.1` mit einer Kopie von `config/welt-voll.toml` (Port, Datenbank, Savegame-Ordner und Sicherung im Arbeitsordner, Stichtag alle Minute, Zufallsereignisse alle 3 Minuten) |
| 7 Clients | `python -m virtualcompany.client --redis … --mac 02:e2:e0:00:00:0N --data-dir …/clientN --shutdown-cmd "touch …/shutdown-N.marker"` (generisch, ohne eigene Weltkonfiguration; `--mac` ersetzt die echte Netzwerkkarte, nur für Tests) |

Die Welt hat 6 Plätze (5 Firmen, ein Stadt-PC). Der siebte Client bleibt ohne Platz in der Warteschlange.

Ablauf mit Prüfungen (38 Stück, alle über HTTP oder an den Prozessen und Dateien gemessen):

1. **Anmeldung:** alle 7 Clients warten mit MAC und Hardware, die Uhr steht in der Lobby. Freigabe per `POST /api/machines/<id>/approve`: 6 Rollen vergeben, der siebte Client bekommt 409 „alle Plätze der Welt sind vergeben“. Alle Rollen werden online.
2. **Start** (`POST /api/sim/start`): Ticks laufen, Ledger-Summe in jeder Stichprobe 0.
3. **Stichtag:** ein automatisches Savegame mit allen 6 Rollen entsteht, keine offenen Knoten.
4. **Client-Absturz:** `kill -9` der Bäckerei. Nach dem Zeitlimit (30 s) erscheint die Warnung „antwortet nicht mehr“, die Rolle ist eingefroren, die Welt läuft weiter (Ticks steigen, Ledger 0). Startet der Client neu (gleiche MAC), bekommt er dieselbe Rolle samt Stand vom Master, die Warnung verschwindet.
5. **Master-Absturz:** `kill -9`, Neustart mit derselben Konfiguration. Der Master startet vom letzten Stichtag (Tick liegt zwischen Stichtag und Absturz-Tick), wartet in der Lobby, alle Clients melden sich mit unveränderten Rollen wieder und laden den Stand des Stichtags („Stand vom Master geladen“). Nach „Start“ läuft die Welt weiter, Ledger 0.
6. **Beenden:** manueller Spielstand per `POST /api/saves`, dann `POST /api/sim/stop`. Phase `ended`, ein „Endstand“ ist gesichert, alle 7 Clients (auch der ohne Rolle) löschen ihren Arbeitsordner, melden „gelöscht“, führen den Shutdown-Befehl aus (hier ein harmloses `touch`) und beenden sich mit Exit-Code 0.
7. **Logs:** in keinem der Prozess-Logs steht ein Traceback.

## Aufruf

```bash
# ca. 10 Echtminuten Normalbetrieb (zuzüglich ca. 3 Minuten Störungen), 2 Ticks pro Sekunde
PYTHONPATH=. python scripts/e2e_cluster.py --minutes 10 --tps 2 [--keep] [--workdir DIR]

# als Test (kurze, beschleunigte Fassung, ca. 2,5 Minuten); sonst wird er übersprungen
RUN_SLOW=1 PYTHONPATH=. python -m pytest -q tests/test_e2e_cluster.py -s
```

Voraussetzung: `redis-server` im Pfad. Mit `--keep` bleiben Arbeitsordner, Logs und Datenbank liegen (Logs in `logs/`). Exit-Code 1 bei einer fehlgeschlagenen Prüfung.

## Messwerte (Lauf mit `--minutes 10 --tps 2`, 38 von 38 Prüfungen bestanden)

| Zeit | Ereignis | Tick | Rollen online | Bürger | Stimmung | Ledger |
|---|---|---|---|---|---|---|
| 19 s | nach Start | 31 | 6 | 160 | 78,0 | 0 |
| 49 s | Normalbetrieb | 91 | 6 | 160 | 77,1 | 0 |
| 100 s | Bäckerei abgestürzt (Warnung steht) | 192 | 5 | 162 | 30,8 | 0 |
| 304 s | Halbzeit, Client zurück | 599 | 6 | 167 | 67,4 | 0 |
| 321 s | nach Master-Neustart | 511 | 6 | 167 | 79,2 | 0 |
| 604 s | Ende des Normalbetriebs | 1077 | 6 | 170 | 74,1 | 0 |

- Der Stichtag (alle Minute) sicherte beim Absturz Tick 480; der neue Master startete bei Tick 480 und alle Clients luden ihren Stand („Stand vom Master geladen (Tick 480)“). Die 119 Ticks zwischen Stichtag und Absturz gingen verloren, wie vorgesehen.
- Der abgestürzte Client wurde nach 30 s als verstummt gemeldet (Warnung, Rolle eingefroren) und war nach dem Neustart des Prozesses innerhalb von etwa einer Sekunde wieder in seiner Rolle.
- Die Stimmung fällt, solange die Bäckerei ausfällt (kein Brot), und erholt sich danach; die Welt läuft in dieser Zeit mit 2 Ticks pro Sekunde weiter.

## Gefunden und behoben

- Der Client konnte nur mit der echten MAC-Adresse seiner Karte starten; mehrere Clients auf einem Rechner (Tests, Entwicklung) waren nicht möglich. Neu: `--mac` / `VC_MAC` (nur für Tests gedacht).
- Der Lauf deckte keinen weiteren Fehler im Lebenszyklus auf (Anmeldung, Stichtag, Absturz, Neustart, Beenden verhielten sich wie in `docs/02-master-software.md` beschrieben).
