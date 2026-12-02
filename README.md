# VirtualCompany – Virtuelle Welt-Simulation

Eine lokale virtuelle Welt auf einem eigenen Rechnernetz: KI-Chef-Agenten leiten Firmen, regelbasierte Bürger leben in Städten, und alles hängt an Wirtschaft und Bedürfnissen. Ein Projekt zum Staunen und Zuschauen, kein Produktivsystem. **Reines Intranet:** zur Laufzeit wird kein Internet gebraucht (im Code erzwungen), Python-Pakete kommen aus einem Offline-Paketlager, KI-Modelle vom Master.

## Überblick

- **Master-PC** (Ubuntu): Router und Leitstelle – Redis als Nachrichtenbus, Markt, Ledger (doppelte Buchführung, Summe immer 0), Welt-Engine, Zentralbank, Savegames, Dashboard (Port 8080). Er verteilt auch die KI-Modelle.
- **Client-PCs** (diskless per LTSP/PXE): alle gleich. Jeder meldet sich mit seiner MAC-Adresse und wartet, bis die Leitstelle ihn freigibt; der Master teilt ihm eine Rolle zu (Firma mit Chef-Agent oder Stadt mit Bürgern) samt Konfiguration, Spielstand und Modell. Das lokale Modell läuft über Ollama auf der CPU, ein Denkbudget hält die Welt flüssig, ohne Modell entscheiden Regeln.
- **Lebenszyklus:** Lobby (Uhr steht) → Freigabe → Start → Stichtage alle 10 Minuten → Beenden (Endstand sichern, Clients löschen alles und fahren herunter).

Aufbau des Codes: `virtualcompany/` (`master/`, `firm/`, `city/`, `common/`, `client.py`, `engine.py`, `simulate.py`), `config/` (Welten), `deploy/` (Installation: `master/`, `client/`, `ltsp/`, `offline/`), `scripts/` (Balance, Gesamtlauf, Vorabprüfungen, Messung), `tests/`.

## Schnellstart ohne Hardware

Voraussetzung: Python >= 3.11.

```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest -q                                  # Tests (ohne Redis, langsame Cluster-Tests nur mit RUN_SLOW=1)
```

**Simulieren** (nur im Speicher, kein Redis, kein Browser; 30 Weltage in etwa 30 Sekunden):

```bash
python -m virtualcompany.simulate --config config/welt-voll.toml --days 30
python scripts/balance.py --config config/welt-voll.toml --days 120 --every 10     # Wirtschaftsbalance, siehe docs/14
```

**Mastertest** (Leitstelle mit Bürgern und Chefs live, ohne Netzwerk):

```bash
python -m virtualcompany.master --broker memory --engine --autostart --host 127.0.0.1 \
    --config config/welt-voll.toml --db data/runtime/test.sqlite
# Browser: http://127.0.0.1:8080/ (Kiosk-Ansichten /stadt/1, /firma/2 ...)
```

**Gesamtlauf mit getrennten Prozessen** (echtes `redis-server` nötig, 7 Clients, Absturz, Neustart, Beenden; Ablauf in [docs/15](docs/15-gesamtlauf.md)):

```bash
PYTHONPATH=. python scripts/e2e_cluster.py --minutes 2
```

## Echte Hardware

Schritt-für-Schritt: [docs/16-installation.md](docs/16-installation.md). Kurzfassung:

```bash
bash deploy/offline/make-wheelhouse.sh                                   # einmalig mit Internet, dann USB-Stick
sudo VC_LAN_CIDRS="192.168.67.0/24" bash deploy/master/install.sh        # Master: Redis, Dienst, Firewall
sudo bash deploy/ltsp/build-client-image.sh KEY.pub && sudo bash deploy/ltsp/setup-netboot.sh dhcp
sudo bash deploy/client/install-into-image.sh --ollama-tarball ollama-linux-amd64.tgz
python scripts/preflight.py            # Master prüfen;  scripts/client_preflight.py  auf einem Client
python scripts/bench.py --model qwen2.5:3b    # Token/s messen, Bürgerzahl und Denkbudget ableiten
```

## Dokumentation

| Nr. | Dokument |
|---|---|
| 01 | [Master-PC installieren](docs/01-master-installation.md) – gewählter Weg: [per VM am Windows-PC (01a)](docs/01a-installation-per-vm.md) |
| 02 | [Master-Software](docs/02-master-software.md) – Aufbau, Nachrichten, lokal testen |
| 03 | [Netzwerk-Boot der Clients](docs/03-netzwerk-boot.md) – LTSP, eigenes Client-Netz, Werkbank-VMs |
| 04 | [Spiel-Engine](docs/04-spiel-engine.md) – Bürger, Firmen, Lebenszyklus, Modelle, Intranet-Prinzip |
| 05 | [Grundidee (Zielzustand)](docs/05-grundidee.md) |
| 06 | [Oberflächen](docs/06-oberflaechen.md) – Leitstelle und Kiosk-Ansichten |
| 07 | [Messen und Denk-Planer](docs/07-denkplaner.md) – Token/s, Denkbudget, Bürgerzahl |
| 08 | [Bürger-Geist](docs/08-buerger-geist.md) |
| 09 | [Haushalte und Lebenslauf](docs/09-lebenslauf.md) |
| 10 | [Zentralbank, Kredite, Sparen](docs/10-bank.md) |
| 11 | [Gespräche untereinander](docs/11-gespraeche.md) |
| 12 | [Zentralfirmen und Ereignis-Engine](docs/12-zentralfirmen.md) |
| 13 | [Materialkatalog, Patente, Wettbewerb, Insolvenz](docs/13-materialien-patente.md) |
| 14 | [Wirtschaftsbalance](docs/14-balance.md) |
| 15 | [Gesamtlauf: Master und Clients als echte Prozesse](docs/15-gesamtlauf.md) |
| 16 | [Installation und Betrieb auf echter Hardware](docs/16-installation.md) – Master, LTSP-Client, Modell, Backup, Fehlerbehebung, Checkliste |
| 17 | reserviert (Welten und Wirtschaft, entsteht auf einem anderen Zweig) |

Übergabe und Hintergrund: [docs/HANDOFF.md](docs/HANDOFF.md).

## Stand

- Master-Software, Spiel-Engine, Lebenszyklus (Lobby, Freigabe per MAC, Stichtage, Absturzfestigkeit, geordnetes Beenden) und Gesamtlauf mit echten Prozessen sind fertig und getestet.
- Netzwerk-Boot der Clients (LTSP) funktioniert, getestet mit einer Client-VM ohne Platte.
- Installationsskripte und Vorabprüfungen (`scripts/preflight.py`, `scripts/client_preflight.py`) stehen; **auf echter Hardware sind sie noch nicht gelaufen**. Token/s-Werte für DDR3-CPUs in docs/16 sind Vermutungen, bis `scripts/bench.py` auf dem echten Client gemessen hat.
- Als Nächstes: Hardware erfassen, echten Master mit zweiter Netzwerkkarte aufbauen, Client-PCs booten, Modell messen, ersten echten Lauf nach der Checkliste in docs/16 fahren.
