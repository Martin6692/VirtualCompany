# VirtualCompany – Virtuelle Welt-Simulation

Eine lokale virtuelle Welt auf einem eigenen Rechnernetz: KI-Chef-Agenten leiten Firmen, regelbasierte Bürger leben in Städten, und alles hängt an Wirtschaft und Bedürfnissen. Ein Projekt zum Staunen und Zuschauen, kein Produktivsystem.

## Aufbau (geplant)

- **Master-PC:** Router und Leitstelle – Message-Broker, Markt, Ledger, Welt-Engine, Dashboard.
- **Client-PCs:** je eine Firma mit Chef- und Mitarbeiter-Agenten (lokales Modell über Ollama).
- **Stadt-PC:** simuliert drei Städte mit regelbasierten Bürgern.

Details stehen in [docs/HANDOFF.md](docs/HANDOFF.md).

## Dokumentation

1. [Master-PC installieren](docs/01-master-installation.md) – gewählter Weg: [per VM am Windows-PC](docs/01a-installation-per-vm.md)
2. [Master-Software](docs/02-master-software.md) – Aufbau, Nachrichten, lokal testen, Installation
3. [Netzwerk-Boot der Clients](docs/03-netzwerk-boot.md) – LTSP, eigenes Client-Netz, Werkbank-VMs
5. [Grundidee (Zielzustand)](docs/05-grundidee.md) – Bewusstsein der Bürger, Zentralbank, Zentralfirmen, Erfindungen
4. [Spiel-Engine](docs/04-spiel-engine.md) – Bürger, Firmen, Chef-Agenten, lokales Sprachmodell, Intranet-Prinzip

## Stand

- Master-Software (Ledger, Markt, Produktion, Ereignisse, Leitstelle) steht und ist getestet.
- **Spiel-Engine fertig:** Bürger mit Bedürfnissen und Chatbox, echter Arbeitsmarkt mit Verträgen und Löhnen, Steuern; Firmen mit Chef, Mitarbeitern, Planer, Gedächtnis und optionalem lokalem Sprachmodell. **Der Master teilt jedem Client-PC automatisch seine Rolle (Firma oder Stadt) zu.** Alles ist ein reines **Intranet** (kein Internet nötig, im Code erzwungen). Beispielwelt mit fünf Firmen: `config/welt-voll.toml`. Ausprobieren ohne Linux: [docs/04-spiel-engine.md](docs/04-spiel-engine.md).
- Der Master (Ubuntu 26.04.1) läuft vorerst als VM auf einer Werkbank (Proxmox-Server oder Laptop), direkt auf der späteren Master-SSD. Dienst `virtualcompany-master` und Redis laufen, Leitstelle auf Port 8080.
- Netzwerk-Boot der Clients (LTSP) funktioniert, getestet mit einer Client-VM ohne Platte: [docs/03-netzwerk-boot.md](docs/03-netzwerk-boot.md).
- Als Nächstes: Hardware erfassen und die Beispielwelt auf die echten Firmen abstimmen, echte Master-Hardware mit zweiter Netzwerkkarte, Client-PCs booten lassen und Hardware erfassen, dann die echten Firmen- und Stadt-Knoten.
